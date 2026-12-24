from __future__ import annotations

import copy
import dataclasses
import json
import logging
import operator
import re
import uuid
from collections.abc import Sequence
from functools import reduce
from typing import Any

import django.core.exceptions
import pghistory.admin
from django import forms
from django.contrib import admin, messages
from django.contrib.admin.utils import quote, unquote
from django.contrib.auth import get_user_model
from django.contrib.auth.base_user import AbstractBaseUser
from django.db.models import Q
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.http import HttpRequest, HttpResponseRedirect
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join

# Import admin modules to register them
from formkit_ninja import (
    calculations,
    conditions,
    formkit_schema,
    models,
    option_sources,
    text_keys,
)
from formkit_ninja.date_constraints import validate_date_constraints
from formkit_ninja.form_submission.events import SUBMISSION_CREATE, SUBMISSION_EDIT, SUBMISSION_REMOVE, SUBMISSION_RESET, SUBMISSION_RESTORE, SubmissionState, answer_changes, event_fits, fold_versions
from formkit_ninja.form_submission.models import (
    Flag,
    SeparatedSubmission,
    SeparatedSubmissionImport,
    Submission,
    SubmissionEventRecord,
    SubmissionFile,
)
from formkit_ninja.schema_edits import (
    COMPONENT_PRESENTATIONAL_KEYS,
    OPTION_PRESENTATIONAL_KEYS,
    EditClass,
    classify_component_edit,
    classify_option_edit,
    component_edit_refusals,
    component_edit_snapshot,
    component_refusal_message,
    get_schema_edit_policy,
    link_edit_snapshot,
    meaning_keys,
    node_edit_snapshot,
    option_edit_snapshot,
    option_group_edit_refusals,
    option_refusal_message,
    refusal_message,
    schema_delete_refusals,
    schema_edit_allowed,
)
from formkit_ninja.schema_props import PROMOTED_NODE_KEYS
from formkit_ninja.utils import short_uuid

logger = logging.getLogger(__name__)


# Define fields in JSON with a tuple of fields
# The key of the dict provided is a JSON field on the model
JsonFieldDefn = dict[str, tuple[str | tuple[str, str], ...]]

# Composable field sets for FormKitSchemaNode admin forms.
# Rule: promoted props (icon, title, readonly, etc.) are model fields only in forms;
# _json_fields is for node-only keys (e.g. name, $formkit, placeholder). The model
# syncs promoted columns to/from node on save and in get_node_values().
COMMON_NODE_FIELDS = (
    "label",
    "description",
    "icon",
    "title",
    "code_scheme",
    "readonly",
    "sections_schema",
    "is_active",
    "protected",
    "visible_when",
    "text_keys",
    "date_constraints",
    "option_source",
    "calculation",
)
CODE_GEN_FIELDS = (
    "django_field_type",
    "django_field_args",
    "django_field_positional_args",
    "pydantic_field_type",
    "extra_imports",
    "validators",
    "list_filter",
)
AUDIT_FIELDS = ("created_by", "updated_by")

# Code generation fieldset shown at bottom of change form; also used to exclude from default fieldset
CODE_GEN_FIELDSET_TITLE = "Code Generation (Source of Truth)"
CODE_GEN_FIELDSET_FIELDS = CODE_GEN_FIELDS + (
    "django_code_preview",
    "pydantic_code_preview",
    "formkit_node_preview",
)
CODE_GEN_GROUPED_FIELDS = frozenset(CODE_GEN_FIELDSET_FIELDS)


class ItemAdmin(admin.ModelAdmin):
    list_display = ("name",)


class JSONMappingMixin:
    """
    Mixin to handle mapping between flat form fields and nested JSON fields.
    """

    _json_fields: JsonFieldDefn = {}

    def get_json_fields(self) -> JsonFieldDefn:
        return self._json_fields

    def _extract_field_value(self, values: dict, json_field: str):
        if "__" in json_field:
            nested_field_name, nested_key = json_field.split("__", 1)
            nested = values.get(nested_field_name)
            if isinstance(nested, dict):
                return nested.get(nested_key)
            return None
        return values.get(json_field)

    def _populate_form_fields(self, instance):
        for field, keys in self.get_json_fields().items():
            values = getattr(instance, field, {}) or {}
            for key in keys:
                form_field, json_field = key if isinstance(key, tuple) else (key, key)
                if f := self.fields.get(form_field):
                    val = self._extract_field_value(values, json_field)
                    if val is None:
                        # Fallback: check if the json_field corresponds to a model attribute
                        # using the same promotion logic as in models.py
                        mapping = {
                            "addLabel": "add_label",
                            "upControl": "up_control",
                            "downControl": "down_control",
                            "sectionsSchema": "sections_schema",
                        }
                        attr_name = mapping.get(json_field, json_field)
                        # Only promoted props live in a column. Other keys can share a name with
                        # an unrelated model attribute (`id` is the primary key, `label` the
                        # admin's name for the node), which must not leak into the schema (#95).
                        if json_field in PROMOTED_NODE_KEYS and hasattr(instance, attr_name):
                            val = getattr(instance, attr_name)
                    f.initial = val

    def _build_json_data(self, keys: tuple, existing_data: dict) -> dict:
        data = existing_data.copy() if isinstance(existing_data, dict) else {}
        for key in keys:
            form_field, json_field = key if isinstance(key, tuple) else (key, key)
            if form_field not in self.cleaned_data:  # type: ignore[attr-defined]
                continue

            val = self.cleaned_data[form_field]  # type: ignore[attr-defined]
            # A key the node never had, sent back empty, stays absent: an unchanged save must
            # not change the stored schema (#95).
            empty = val is None or val == ""
            if "__" in json_field:
                nested_field_name, nested_key = json_field.split("__", 1)
                nested = data.get(nested_field_name)
                if empty and not (isinstance(nested, dict) and nested_key in nested):
                    continue
                if not isinstance(nested, dict):
                    data[nested_field_name] = {}
                data[nested_field_name][nested_key] = val
            else:
                if empty and json_field not in data:
                    continue
                data[json_field] = val
        return data

    def save_json_fields(self, instance):
        for field, keys in self.get_json_fields().items():
            existing = getattr(instance, field, {}) or {}
            new_data = self._build_json_data(keys, existing)

            # Extract unrecognized fields from existing data and preserve in additional_props
            if field == "node" and isinstance(existing, dict):
                # Get all recognized fields (from form fields and their JSON mappings)
                recognized_fields = set()
                for key in keys:
                    if isinstance(key, tuple):
                        # (form_field, json_field) tuple
                        recognized_fields.add(key[1])
                    else:
                        # Just json_field
                        recognized_fields.add(key)

                # Also add special handled keys
                special_keys = {
                    "$formkit",
                    "$el",
                    "if",
                    "for",
                    "then",
                    "else",
                    "children",
                    "node_type",
                    "formkit",
                    "id",
                }
                recognized_fields.update(special_keys)

                # Extract unrecognized fields
                unrecognized_fields = {k: v for k, v in existing.items() if k not in recognized_fields and v is not None}

                # Store unrecognized fields in additional_props
                if unrecognized_fields:
                    if instance.additional_props is None:
                        instance.additional_props = {}
                    # Merge with existing additional_props (don't overwrite if already set)
                    for key, value in unrecognized_fields.items():
                        if key not in instance.additional_props:
                            instance.additional_props[key] = value

            setattr(instance, field, new_data)

    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean()  # type: ignore[misc]
        # Find any field mapped to "name" in JSON and validate it
        for field, keys in self.get_json_fields().items():
            for key in keys:
                form_field, json_field = key if isinstance(key, tuple) else (key, key)
                if json_field == "name" and form_field in cleaned_data:
                    val = cleaned_data[form_field]
                    if val:
                        try:
                            models.check_valid_django_id(val)
                        except django.core.exceptions.ValidationError as e:
                            self.add_error(form_field, e)  # type: ignore[attr-defined]
        return cleaned_data


class FormKitBaseForm(JSONMappingMixin, forms.ModelForm):
    """
    Base form for all FormKit-related nodes.
    """

    class Meta:
        model = models.FormKitSchemaNode
        fields = COMMON_NODE_FIELDS + CODE_GEN_FIELDS + AUDIT_FIELDS

    # Code Generation Overrides
    django_field_type = forms.CharField(required=False)
    django_field_args = forms.JSONField(required=False, widget=forms.Textarea(attrs={"rows": 4}))
    django_field_positional_args = forms.JSONField(required=False, widget=forms.Textarea(attrs={"rows": 4}))
    pydantic_field_type = forms.CharField(required=False)
    extra_imports = forms.JSONField(required=False, widget=forms.Textarea(attrs={"rows": 4}))
    validators = forms.JSONField(required=False, widget=forms.Textarea(attrs={"rows": 4}))
    list_filter = forms.BooleanField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if instance := kwargs.get("instance"):
            self._populate_form_fields(instance)

    def clean_visible_when(self) -> Any:
        value = self.cleaned_data.get("visible_when")
        if value is None:
            return None
        try:
            conditions.validate_visible_when(value)
        except ValueError as e:  # pydantic.ValidationError is a ValueError
            raise forms.ValidationError(str(e)) from e
        return value

    def clean_text_keys(self) -> Any:
        value = self.cleaned_data.get("text_keys")
        if value is None:
            return None
        try:
            text_keys.validate_text_keys(value)
        except ValueError as e:  # pydantic.ValidationError is a ValueError
            raise forms.ValidationError(str(e)) from e
        return value

    def clean_option_source(self) -> Any:
        value = self.cleaned_data.get("option_source")
        if value is None:
            return None
        try:
            option_sources.validate_option_source(value)
        except ValueError as e:  # pydantic.ValidationError is a ValueError
            raise forms.ValidationError(str(e)) from e
        return value

    def clean_calculation(self) -> Any:
        value = self.cleaned_data.get("calculation")
        if value is None:
            return None
        try:
            calculations.validate_calculation(value)
        except ValueError as e:  # pydantic.ValidationError is a ValueError
            raise forms.ValidationError(str(e)) from e
        return value

    def clean_date_constraints(self) -> Any:
        value = self.cleaned_data.get("date_constraints")
        if value is None:
            return None
        try:
            validate_date_constraints(value)
        except ValueError as e:  # pydantic.ValidationError is a ValueError
            raise forms.ValidationError(str(e)) from e
        return value

    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean()
        if cleaned_data.get("option_source") is not None and cleaned_data.get("option_group") is not None:
            self.add_error("option_source", "An option source and an option group cannot both be set.")
        return cleaned_data

    def save(self, commit: bool = True) -> models.FormKitSchemaNode:
        instance = super().save(commit=False)
        self.save_json_fields(instance)  # type: ignore[arg-type]
        if commit:
            instance.save()
        return instance


class NewFormKitForm(forms.ModelForm):
    class Meta:
        model = models.FormKitSchemaNode
        fields = ("label", "node_type", "description")


class OptionForm(forms.ModelForm):
    class Meta:
        model = models.Option
        exclude = ()


class FormComponentsForm(forms.ModelForm):
    class Meta:
        model = models.FormComponents
        exclude = ()


class FormKitNodeGroupForm(FormKitBaseForm):
    class Meta:
        model = models.FormKitSchemaNode
        fields = COMMON_NODE_FIELDS + ("additional_props", "option_group") + CODE_GEN_FIELDS + AUDIT_FIELDS

    _json_fields = {
        "node": ("name", ("formkit", "$formkit"), "if_condition", ("html_id", "id")),
    }
    html_id = forms.CharField(required=False)
    name = forms.CharField(required=True)
    formkit = forms.ChoiceField(required=False, initial="group", choices=models.FormKitSchemaNode.FORMKIT_CHOICES, disabled=True)
    if_condition = forms.CharField(widget=forms.TextInput, required=False)


class FormKitNodeForm(FormKitBaseForm):
    class Meta:
        model = models.FormKitSchemaNode
        fields = COMMON_NODE_FIELDS + ("additional_props", "option_group", "add_label", "up_control", "down_control") + CODE_GEN_FIELDS + AUDIT_FIELDS

    _json_fields = {
        "node": (
            ("formkit", "$formkit"),
            "name",
            "key",
            "if_condition",
            "options",
            ("node_label", "label"),
            "placeholder",
            "help",
            "validation",
            "validationLabel",
            "validationVisibility",
            "validationMessages",
            "prefixIcon",
            "min",
            "max",
            "step",
            ("html_id", "id"),
            ("onchange", "onChange"),
        )
    }
    name = forms.CharField(required=True)
    formkit = forms.ChoiceField(required=False, choices=models.FormKitSchemaNode.FORMKIT_CHOICES)
    if_condition = forms.CharField(widget=forms.TextInput, required=False)
    key = forms.CharField(required=False)
    node_label = forms.CharField(required=False)
    placeholder = forms.CharField(required=False)
    help = forms.CharField(required=False)
    html_id = forms.CharField(required=False)
    onchange = forms.CharField(required=False)
    options = forms.CharField(required=False)
    validation = forms.CharField(required=False)
    validationLabel = forms.CharField(required=False)
    validationVisibility = forms.CharField(required=False)
    validationMessages = forms.JSONField(required=False)
    prefixIcon = forms.CharField(required=False)
    validationRules = forms.CharField(required=False, help_text="A function for validation passed into the schema: a key on `formSchemaData`")
    max = forms.IntegerField(required=False)
    min = forms.IntegerField(required=False)
    step = forms.IntegerField(required=False)

    def get_fields(self, request, obj: models.FormKitSchemaNode):
        """
        Customise the returned fields based on the type
        of formkit node
        """
        return super().get_fields(request, obj)  # type: ignore[misc]


class FormKitNodeRepeaterForm(FormKitNodeForm):
    """Repeater node form. add_label, up_control, down_control are model fields (parent);
    itemsClass/itemClass are node-only and mapped here."""

    def get_json_fields(self) -> JsonFieldDefn:
        return {
            "node": (
                *(super().get_json_fields()["node"]),
                "itemsClass",
                "itemClass",
            )
        }

    itemsClass = forms.CharField(required=False)
    itemClass = forms.CharField(required=False)
    max = forms.IntegerField(required=False)
    min = forms.IntegerField(required=False)


class FormKitTextNode(FormKitBaseForm):
    class Meta(FormKitBaseForm.Meta):
        fields = FormKitBaseForm.Meta.fields + ("text_content",)  # type: ignore[assignment]


class FormKitElementForm(FormKitBaseForm):
    class Meta(FormKitBaseForm.Meta):
        fields = FormKitBaseForm.Meta.fields + ("text_content",)  # type: ignore[assignment]

    _json_fields = {"node": (("el", "$el"), "name", "if_condition", "attrs__class")}

    el = forms.ChoiceField(required=False, choices=models.FormKitSchemaNode.ELEMENT_TYPE_CHOICES)
    name = forms.CharField(required=False)
    attrs__class = forms.CharField(required=False)
    if_condition = forms.CharField(widget=forms.TextInput, required=False)


class FormKitConditionForm(FormKitBaseForm):
    class Meta(FormKitBaseForm.Meta):
        pass

    _json_fields = {"node": ("if_condition", "then_condition", "else_condition")}
    if_condition = forms.CharField(widget=forms.TextInput, required=False)
    then_condition = forms.CharField(max_length=256, required=False)
    else_condition = forms.CharField(max_length=256, required=False)


class FormKitComponentForm(FormKitBaseForm):
    class Meta(FormKitBaseForm.Meta):
        pass

    _json_fields = {"node": ("if_condition", "then_condition", "else_condition")}


class SchemaEditPolicyFormMixin(forms.ModelForm):
    """
    Asks the schema edit policy (``FORMKIT_NINJA_SCHEMA_EDIT_POLICY``) about a node form's
    edit before it is saved, and refuses it as a form error when the policy says no.

    ``FormKitSchemaNodeAdmin.get_form`` mixes this in only when a policy is configured.
    """

    schema_edit_request: HttpRequest | None = None

    def _post_clean(self) -> None:
        super()._post_clean()  # type: ignore[misc]
        if get_schema_edit_policy() is None or self.errors:
            return
        instance = self.instance
        changed: list[str] = []
        edit_class: EditClass
        if instance._state.adding:
            root, node, edit_class = instance, None, "meaning"
        else:
            # self.instance already carries the submitted columns; read the stored node afresh.
            stored = models.FormKitSchemaNode.objects.get(pk=instance.pk)
            preview = copy.deepcopy(instance)
            if isinstance(self, JSONMappingMixin):
                self.save_json_fields(preview)
            preview.sync_promoted_props()
            changed = meaning_keys(node_edit_snapshot(stored), node_edit_snapshot(preview))
            edit_class = "meaning" if changed else "presentational"
            root, node = stored.get_root(), stored
        if not schema_edit_allowed(root, node, edit_class, self.schema_edit_request):
            self.add_error(None, refusal_message(edit_class, changed, created=node is None))


class SchemaEditPolicyFormSet(forms.BaseInlineFormSet):
    """
    Asks the schema edit policy about the parent/child links edited in an inline. Adding or
    removing a link, or pointing one at another node, is a meaning change; changing only the
    order is presentational.
    """

    schema_edit_request: HttpRequest | None = None

    def clean(self) -> None:
        super().clean()
        if get_schema_edit_policy() is None or self.instance is None or self.instance.pk is None:
            return
        changed: set[str] = set()
        touched = False
        for form in self.forms:
            cleaned = getattr(form, "cleaned_data", None)
            if cleaned is None:
                continue
            deleting = bool(self.can_delete and cleaned.get("DELETE"))
            if not deleting and not form.has_changed():
                continue
            touched = True
            initial = form.initial
            before = None if form.instance._state.adding else link_edit_snapshot(initial.get("parent"), initial.get("child"), initial.get("order"))
            after = None
            if not deleting:
                parent = cleaned.get("parent", initial.get("parent"))
                child = cleaned.get("child", initial.get("child"))
                after = link_edit_snapshot(getattr(parent, "pk", parent), getattr(child, "pk", child), cleaned.get("order"))
            if before is None or after is None:
                changed.add("child" if self.fk.name == "parent" else "parent")
            else:
                changed.update(meaning_keys(before, after, allowed={"order"}, nested={}))
        if not touched:
            return
        edit_class: EditClass = "meaning" if changed else "presentational"
        if not schema_edit_allowed(self.instance.get_root(), self.instance, edit_class, self.schema_edit_request):
            raise forms.ValidationError(refusal_message(edit_class, sorted(changed)))


class SchemaEditPolicyInlineMixin:
    """
    Gives an inline's formset the request, for the schema edit policy. The inline sets
    ``formset = SchemaEditPolicyFormSet`` itself.
    """

    def get_formset(self, request, obj=None, **kwargs):
        formset = super().get_formset(request, obj, **kwargs)  # type: ignore[misc]
        formset.schema_edit_request = request
        return formset


class SchemaEditPolicyDeleteMixin:
    """
    For a ModelAdmin: with a schema edit policy configured, a single delete or "delete
    selected" asks ``_delete_refusal`` first. If it returns a reason, nothing is deleted and
    the admin says why. With no policy configured, deleting is exactly as before.
    """

    def _delete_refusal(self, request: HttpRequest, objs) -> tuple[str, list[str]] | None:
        """``(reason, names of the refused objects)``, or ``None`` when the delete is allowed."""
        raise NotImplementedError

    def delete_view(self, request, object_id, extra_context=None):
        """Refuse, with a message and back on the change page, a delete the policy does not allow."""
        if get_schema_edit_policy() is not None:
            obj = self.get_object(request, unquote(object_id))  # type: ignore[attr-defined]
            refusal = self._delete_refusal(request, [obj]) if obj is not None else None
            if refusal is not None:
                self.message_user(request, refusal[0], messages.ERROR)  # type: ignore[attr-defined]
                opts = self.opts  # type: ignore[attr-defined]
                change_url = reverse(f"admin:{opts.app_label}_{opts.model_name}_change", args=(quote(obj.pk),), current_app=self.admin_site.name)  # type: ignore[attr-defined]
                return HttpResponseRedirect(change_url)
        return super().delete_view(request, object_id, extra_context)  # type: ignore[misc]

    def get_actions(self, request, action_location=None):
        """With a policy configured, "delete selected" deletes nothing if the policy refuses any of them."""
        # Django 6.1 passes `action_location` and stores each action as an `Action`;
        # 5.2 and 6.0 take no `action_location` and store a (func, name, description) tuple.
        if action_location is None:
            actions = super().get_actions(request)  # type: ignore[misc]
        else:
            actions = super().get_actions(request, action_location=action_location)  # type: ignore[misc]
        if get_schema_edit_policy() is not None and "delete_selected" in actions:
            action = actions["delete_selected"]
            delete_selected = action.func if hasattr(action, "func") else action[0]

            def delete_selected_if_allowed(modeladmin, request, queryset):
                refusal = modeladmin._delete_refusal(request, queryset)
                if refusal is not None:
                    reason, names = refusal
                    modeladmin.message_user(request, f"{reason}. Nothing was deleted; refused: {', '.join(names)}", messages.ERROR)
                    return None
                return delete_selected(modeladmin, request, queryset)

            if hasattr(action, "func"):
                actions["delete_selected"] = dataclasses.replace(action, func=delete_selected_if_allowed)
            else:
                actions["delete_selected"] = (delete_selected_if_allowed, action[1], action[2])
        return actions


def with_schema_edit_policy(form: type[forms.ModelForm[Any]], mixin: type, request: HttpRequest) -> type[forms.ModelForm[Any]]:
    """``form`` with the policy ``mixin`` in front, when a policy is configured; otherwise ``form`` untouched."""
    if get_schema_edit_policy() is None:
        return form
    return type(form.__name__, (mixin, form), {"schema_edit_request": request, "__module__": form.__module__})


class NodeChildrenInline(SchemaEditPolicyInlineMixin, admin.TabularInline):
    """
    Nested HTML elements
    """

    model = models.NodeChildren
    formset = SchemaEditPolicyFormSet
    fields = ("child", "order", "track_change")
    ordering = ("order",)
    readonly_fields = ("track_change",)
    fk_name = "parent"
    extra = 0


class NodeParentsInline(SchemaEditPolicyInlineMixin, admin.TabularInline):
    """
    Nested HTML elements
    """

    model = models.NodeChildren
    formset = SchemaEditPolicyFormSet
    fields = ("parent", "order", "track_change")
    ordering = ("order",)
    readonly_fields = ("track_change", "parent")
    fk_name = "child"
    extra = 0


class SchemaEditPolicyNodeFormSet(forms.BaseInlineFormSet):
    """
    Asks the schema edit policy about each node edited, added or deleted in a node inline,
    classified the same way as ``FormKitSchemaNodeAdmin``'s form. If the policy refuses any of
    them the formset is invalid, so the admin saves nothing.
    """

    schema_edit_request: HttpRequest | None = None

    def clean(self) -> None:
        super().clean()
        if get_schema_edit_policy() is None:
            return
        refusals: list[str] = []
        for form in self.forms:
            cleaned = getattr(form, "cleaned_data", None)
            if cleaned is None:
                continue
            deleting = bool(self.can_delete and cleaned.get("DELETE"))
            if not deleting and not form.has_changed():
                continue
            instance = form.instance
            changed: list[str] = []
            edit_class: EditClass = "meaning"
            if instance._state.adding:
                if deleting:
                    continue
                root, node = instance, None
            else:
                # form.instance already carries the submitted columns; read the stored node afresh.
                stored = models.FormKitSchemaNode.objects.get(pk=instance.pk)
                if not deleting:
                    preview = copy.deepcopy(instance)
                    preview.sync_promoted_props()
                    changed = meaning_keys(node_edit_snapshot(stored), node_edit_snapshot(preview))
                    edit_class = "meaning" if changed else "presentational"
                root, node = stored.get_root(), stored
            if not schema_edit_allowed(root, node, edit_class, self.schema_edit_request):
                message = refusal_message(edit_class, changed, created=node is None, deleted=deleting)
                refusals.append(f"{node or instance}: {message}")
        if refusals:
            raise forms.ValidationError(refusals)


class NodeInline(SchemaEditPolicyInlineMixin, admin.StackedInline):
    """
    Nodes related to Option Groups
    """

    model = models.FormKitSchemaNode
    formset = SchemaEditPolicyNodeFormSet
    fields = ("label", "node_type", "description")
    extra = 0


def _component_edit(form: forms.ModelForm, deleting: bool = False) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """One ``FormComponents`` form's edit as ``(before, after)`` snapshots; ``None`` for a create or a delete."""
    instance = form.instance
    before = None if instance._state.adding else component_edit_snapshot(models.FormComponents.objects.get(pk=instance.pk))
    after = None if deleting else component_edit_snapshot(instance)
    return before, after


def _component_refusal(before: dict[str, Any] | None, after: dict[str, Any] | None, request: HttpRequest | None) -> str | None:
    """Why the policy refuses this ``FormComponents`` edit, or ``None`` when it is allowed."""
    edit_class = classify_component_edit(before, after)
    refused = component_edit_refusals(before, after, edit_class, request)
    if not refused:
        return None
    keys = [] if before is None or after is None else meaning_keys(before, after, COMPONENT_PRESENTATIONAL_KEYS, nested={})
    return component_refusal_message(edit_class, refused, keys, created=before is None, deleted=after is None)


class ComponentEditPolicyFormMixin(forms.ModelForm):
    """
    Asks the policy about a ``FormComponents`` link before it is saved: of the linked node's
    form and of every form the schema links. Refuses the edit as a form error if any refuses.
    Mixed in by ``with_schema_edit_policy`` only when a policy is configured.
    """

    schema_edit_request: HttpRequest | None = None

    def _post_clean(self) -> None:
        super()._post_clean()  # type: ignore[misc]
        if get_schema_edit_policy() is None or self.errors:
            return
        refusal = _component_refusal(*_component_edit(self), self.schema_edit_request)
        if refusal is not None:
            self.add_error(None, refusal)


class ComponentEditPolicyFormSet(forms.BaseInlineFormSet):
    """
    Asks the policy about each ``FormComponents`` link edited or deleted in the schema page's
    inline. Removing a link is a meaning change; changing its order or label is presentational.
    If the policy refuses any of them the formset is invalid, so the admin saves nothing.
    """

    schema_edit_request: HttpRequest | None = None

    def clean(self) -> None:
        super().clean()
        if get_schema_edit_policy() is None or self.instance is None or self.instance.pk is None:
            return
        refusals: list[str] = []
        for form in self.forms:
            cleaned = getattr(form, "cleaned_data", None)
            if cleaned is None:
                continue
            deleting = bool(self.can_delete and cleaned.get("DELETE"))
            if not deleting and not form.has_changed():
                continue
            if deleting and form.instance._state.adding:
                continue
            refusal = _component_refusal(*_component_edit(form, deleting=deleting), self.schema_edit_request)
            if refusal is not None and refusal not in refusals:
                refusals.append(refusal)
        if refusals:
            raise forms.ValidationError(refusals)


class FormKitSchemaComponentInline(SchemaEditPolicyInlineMixin, admin.TabularInline):
    model = models.FormComponents
    formset = ComponentEditPolicyFormSet
    readonly_fields = (
        "node",
        "created_by",
        "updated_by",
    )
    ordering = ("order",)
    extra = 0


class SchemaLabelInline(admin.TabularInline):
    model = models.SchemaLabel
    extra = 0


class SchemaDescriptionInline(admin.TabularInline):
    model = models.SchemaDescription
    extra = 0


class FormKitSchemaForm(forms.ModelForm):
    class Meta:
        model = models.FormKitSchema
        exclude = ("name",)


# Registry to map pydantic node types to form classes and fieldsets
NODE_CONFIG: dict[type | str, dict[str, Any]] = {
    str: {"form": FormKitTextNode},
    formkit_schema.GroupNode: {"form": FormKitNodeGroupForm},
    formkit_schema.RepeaterNode: {
        "form": FormKitNodeRepeaterForm,
        "fieldsets": [
            (
                "Repeater field properties",
                {"fields": ("add_label", "up_control", "down_control", "itemsClass", "itemClass")},
            )
        ],
    },
    formkit_schema.FormKitSchemaDOMNode: {"form": FormKitElementForm},
    formkit_schema.FormKitSchemaComponent: {"form": FormKitComponentForm},
    formkit_schema.FormKitSchemaCondition: {"form": FormKitConditionForm},
    formkit_schema.FormKitSchemaProps: {
        "form": FormKitNodeForm,
        "fieldsets": [
            (
                "Display & behaviour",
                {"fields": ("icon", "title", "readonly", "sections_schema")},
            ),
        ],
    },
}

# Admin site registration continues below...


@admin.register(models.FormKitSchemaNode)
class FormKitSchemaNodeAdmin(SchemaEditPolicyDeleteMixin, admin.ModelAdmin):
    list_display = (
        "label",
        "title",
        "is_active",
        "short_id",
        "node_type",
        "option_group",
        "formkit_or_el_type",
        "key_is_valid",
        "track_change",
        "protected",
        "created",
    )
    readonly_fields = (
        "django_code_preview",
        "pydantic_code_preview",
        "formkit_node_preview",
        "created",
        "updated",
        "created_by",
        "updated_by",
    )
    search_fields = ["label", "description", "id"]
    list_filter = ("is_active", "node_type", "protected", "code_scheme", "option_group", "created", "updated")
    list_select_related = ("option_group",)
    list_per_page = 50
    date_hierarchy = "created"
    inlines = [NodeChildrenInline, NodeParentsInline]

    def get_readonly_fields(self, request, obj=None):
        ro = super().get_readonly_fields(request, obj)
        return list(ro) + ["django_code_preview", "pydantic_code_preview", "formkit_node_preview"]

    @admin.display(description="ID", ordering="id")
    def short_id(self, obj: models.FormKitSchemaNode | None) -> str:
        return short_uuid(obj.id) if obj else ""

    @admin.display(boolean=True)
    def key_is_valid(self, obj) -> bool:
        if not (obj and obj.node and isinstance(obj.node, dict) and "name" in obj.node):
            return True
        try:
            models.check_valid_django_id(obj.node.get("name"))
        except (TypeError, django.core.exceptions.ValidationError):
            return False
        return True

    def formkit_or_el_type(self, obj):
        if obj and obj.node and obj.node_type in ("$formkit", "$el"):
            return obj.node.get(obj.node_type)

    def get_inlines(self, request, obj: models.FormKitSchemaNode | None):
        return [NodeChildrenInline, NodeParentsInline] if obj else []

    def _delete_refusal(self, request: HttpRequest, objs) -> tuple[str, list[str]] | None:
        """A delete is a meaning change: refuse it if the policy refuses any of the nodes."""
        refused = [node for node in objs if not schema_edit_allowed(node.get_root(), node, "meaning", request)]
        if not refused:
            return None
        return refusal_message("meaning", deleted=True), [str(node) for node in refused]

    def get_fieldsets(self, request: HttpRequest, obj: models.FormKitSchemaNode | None = None):
        if not obj:
            return super().get_fieldsets(request, obj)

        try:
            node = obj.get_node()
        except Exception:
            return super().get_fieldsets(request, obj)

        fieldsets: list[tuple[str | None, dict[str, Any]]] = []
        for pydantic_type, config in NODE_CONFIG.items():
            if isinstance(pydantic_type, type) and isinstance(node, pydantic_type):
                if "fieldsets" in config:
                    fieldsets.extend(config["fieldsets"])
                break

        grouped_fields: set[str] = reduce(operator.or_, (set(opts["fields"]) for _, opts in fieldsets), set())
        grouped_fields.update(CODE_GEN_GROUPED_FIELDS)
        fieldsets.insert(0, (None, {"fields": [f for f in self.get_fields(request, obj) if f not in grouped_fields]}))

        fieldsets.append(
            (
                CODE_GEN_FIELDSET_TITLE,
                {
                    "fields": CODE_GEN_FIELDSET_FIELDS,
                    "description": "These values are the source of truth for code generation. If empty, they are auto-resolved on save from global configs.",
                },
            )
        )
        return fieldsets

    @admin.display(description="Django Model Field Preview")
    def django_code_preview(self, obj):
        """Show what the Django model field code will look like."""
        from django.utils.html import format_html

        if not obj or not obj.pk:
            return "(Save node to see preview)"

        try:
            from formkit_ninja.parser.type_convert import NodePath

            # Ensure defaults are resolved for the preview
            obj.resolve_code_generation_defaults()

            nodes = obj.get_node_path(recursive=True)

            path = NodePath(*nodes)
            code = path.django_model_code

            style = "background: #f8f9fa; padding: 10px; border-radius: 4px; border: 1px solid #dee2e6; color: #333; overflow: auto; max-height: 400px;"
            return format_html(
                '<pre style="{}">{}</pre>',
                style,
                code,
            )
        except Exception as e:
            return format_html('<div style="color: red;">Error generating preview: {}</div>', str(e))

    @admin.display(description="Pydantic Schema Preview")
    def pydantic_code_preview(self, obj):
        """Show what the Pydantic schema code will look like."""
        from django.utils.html import format_html

        if not obj or not obj.pk:
            return "(Save node to see preview)"

        try:
            from formkit_ninja.parser.type_convert import NodePath

            # Ensure defaults are resolved for the preview
            obj.resolve_code_generation_defaults()

            nodes = obj.get_node_path(recursive=True)

            path = NodePath(*nodes)
            code = path.pydantic_model_code

            style = "background: #f8f9fa; padding: 10px; border-radius: 4px; border: 1px solid #dee2e6; color: #333; overflow: auto; max-height: 400px;"
            return format_html(
                '<pre style="{}">{}</pre>',
                style,
                code,
            )
        except Exception as e:
            return format_html('<div style="color: red;">Error generating preview: {}</div>', str(e))

    @admin.display(description="FormKit Node JSON Preview")
    def formkit_node_preview(self, obj):
        """Show the generated FormKit Node JSON."""
        import json

        from django.utils.html import format_html

        if not obj or not obj.pk:
            return "(Save node to see preview)"

        try:
            # Get the node via the Pydantic generator (recursive=True)
            node = obj.get_node(recursive=True)

            # If it's a Pydantic model, convert to dict
            if hasattr(node, "dict"):
                node_values = node.model_dump(exclude_none=True)
            else:
                # Could be a string (TextNode) or other primitive
                node_values = node

            # Format as pretty JSON
            code = json.dumps(node_values, indent=2, ensure_ascii=False)

            style = (
                "background: #f1f3f5; padding: 10px; border-radius: 4px; "
                "border: 1px solid #ced4da; color: #212529; overflow: auto; "
                "max-height: 400px; font-family: monospace; font-size: 11px; "
                "white-space: pre-wrap; word-break: break-all;"
            )
            return format_html(
                '<pre style="{}">{}</pre>',
                style,
                code,
            )
        except Exception as e:
            return format_html('<div style="color: red;">Error generating JSON preview: {}</div>', str(e))

    def get_form(self, request: HttpRequest, obj: Any | None = None, change: bool = False, **kwargs: Any) -> type[forms.ModelForm[Any]]:
        return with_schema_edit_policy(self._get_node_form(request, obj, **kwargs), SchemaEditPolicyFormMixin, request)

    def _get_node_form(self, request: HttpRequest, obj: Any | None = None, **kwargs: Any) -> type[forms.ModelForm[Any]]:
        if not obj:
            return NewFormKitForm
        try:
            node = obj.get_node()
            for pydantic_type, config in NODE_CONFIG.items():
                if isinstance(pydantic_type, type) and isinstance(node, pydantic_type):
                    return config["form"]
        except Exception:
            pass
        return super().get_form(request, obj, **kwargs)


@admin.register(models.FormKitSchema)
class FormKitSchemaAdmin(SchemaEditPolicyDeleteMixin, admin.ModelAdmin):
    form = FormKitSchemaForm

    def _delete_refusal(self, request: HttpRequest, objs) -> tuple[str, list[str]] | None:
        """Deleting a schema removes every node it links: refuse it if the policy of any of their forms refuses."""
        refused_roots: list[Any] = []
        refused_objs: list[str] = []
        for obj in objs:
            refused = schema_delete_refusals(obj.pk, request)
            if refused:
                refused_roots.extend(root for root in refused if root not in refused_roots)
                refused_objs.append(str(obj))
        if not refused_objs:
            return None
        return component_refusal_message("meaning", refused_roots, deleted=True), refused_objs

    def get_inlines(self, request, obj: models.FormKitSchema | None):
        """
        For a "new object" do not show the Form Components
        """
        return (
            [
                SchemaLabelInline,
                SchemaDescriptionInline,
                FormKitSchemaComponentInline,
            ]
            if obj
            else [
                SchemaLabelInline,
                SchemaDescriptionInline,
            ]
        )

    inlines = [
        SchemaLabelInline,
        SchemaDescriptionInline,
        FormKitSchemaComponentInline,
    ]


@admin.register(models.FormComponents)
class FormComponentsAdmin(SchemaEditPolicyDeleteMixin, admin.ModelAdmin):
    list_display = (
        "label",
        "schema",
        "node",
        "order",
    )

    def get_form(self, request: HttpRequest, obj: Any | None = None, change: bool = False, **kwargs: Any) -> type[forms.ModelForm[Any]]:
        return with_schema_edit_policy(super().get_form(request, obj, change=change, **kwargs), ComponentEditPolicyFormMixin, request)

    def _delete_refusal(self, request: HttpRequest, objs) -> tuple[str, list[str]] | None:
        """Removing a link is a meaning change: refuse it if the policy of any form it touches refuses."""
        refused_roots: list[Any] = []
        refused_objs: list[str] = []
        for obj in objs:
            refused = component_edit_refusals(component_edit_snapshot(obj), None, "meaning", request)
            if refused:
                refused_roots.extend(root for root in refused if root not in refused_roots)
                refused_objs.append(str(obj))
        if not refused_objs:
            return None
        return component_refusal_message("meaning", refused_roots, deleted=True), refused_objs


def _option_form_edit(form: forms.ModelForm, deleting: bool = False) -> tuple[EditClass, list[str], Any] | None:
    """
    One option or option-label form's edit as ``(class, meaning keys, group id)``, or ``None``
    for adding an option, which is always allowed. An option's value, source id or group, or
    deleting it, is a meaning change; its order, and any label or translation, presentational.
    ``None`` too for any other model: the option-group page's own form (its name and content
    type) is not an option edit, and the nodes on that page have their own check.
    """
    instance = form.instance
    if not isinstance(instance, (models.Option, models.OptionLabel)):
        return None
    if isinstance(instance, models.OptionLabel):
        return "presentational", [], instance.option.group_id if instance.option_id else None
    before = None if instance._state.adding else option_edit_snapshot(models.Option.objects.get(pk=instance.pk))
    after = None if deleting else option_edit_snapshot(instance)
    edit_class = classify_option_edit(before, after)
    if before is None and edit_class == "presentational":
        return None
    keys = [] if before is None or after is None else meaning_keys(before, after, OPTION_PRESENTATIONAL_KEYS, nested={})
    return edit_class, keys, (before or after or {}).get("group")


class OptionEditPolicyFormMixin(forms.ModelForm):
    """
    Asks the policy of every form using the option's group before an option or option label is
    saved, and refuses the edit as a form error if any refuses. Mixed in by
    ``with_schema_edit_policy`` only when a policy is configured.
    """

    schema_edit_request: HttpRequest | None = None

    def _post_clean(self) -> None:
        super()._post_clean()  # type: ignore[misc]
        if get_schema_edit_policy() is None or self.errors:
            return
        edit = _option_form_edit(self)
        if edit is None:
            return
        edit_class, keys, group_id = edit
        refused = option_group_edit_refusals(group_id, edit_class, self.schema_edit_request)
        if refused:
            self.add_error(None, option_refusal_message(edit_class, refused, keys))


class OptionEditPolicyFormSet(forms.BaseInlineFormSet):
    """
    Asks the policy about the options (or option labels) edited, added or deleted in an inline,
    group by group; if any form using a group refuses, nothing in the inline is saved.
    """

    schema_edit_request: HttpRequest | None = None

    def clean(self) -> None:
        super().clean()
        if get_schema_edit_policy() is None or self.instance is None or self.instance.pk is None:
            return
        by_group: dict[Any, tuple[EditClass, set[str], bool]] = {}
        for form in self.forms:
            cleaned = getattr(form, "cleaned_data", None)
            if cleaned is None:
                continue
            deleting = bool(self.can_delete and cleaned.get("DELETE"))
            if not deleting and not form.has_changed():
                continue
            if deleting and form.instance._state.adding:
                continue
            edit = _option_form_edit(form, deleting=deleting)
            if edit is None:
                continue
            edit_class, keys, group_id = edit
            worst, all_keys, any_delete = by_group.get(group_id, ("presentational", set(), False))
            if edit_class == "meaning":
                worst = "meaning"
            by_group[group_id] = (worst, all_keys | set(keys), any_delete or (deleting and isinstance(form.instance, models.Option)))
        for group, (group_class, group_keys, deleted) in by_group.items():
            refused = option_group_edit_refusals(group, group_class, self.schema_edit_request)
            if refused:
                raise forms.ValidationError(option_refusal_message(group_class, refused, sorted(group_keys), deleted=deleted and not group_keys))


class OptionEditPolicyAdminMixin(SchemaEditPolicyDeleteMixin):
    """The schema edit policy for the option, option-group and option-label admins: saves and deletes."""

    def get_form(self, request, obj=None, change=False, **kwargs):
        return with_schema_edit_policy(super().get_form(request, obj, change=change, **kwargs), OptionEditPolicyFormMixin, request)  # type: ignore[misc]

    def _delete_group_ids(self, obj) -> list[Any]:
        raise NotImplementedError

    _delete_class: EditClass = "meaning"

    def _delete_refusal(self, request: HttpRequest, objs) -> tuple[str, list[str]] | None:
        refused_roots: list[Any] = []
        refused_objs: list[str] = []
        asked: dict[Any, list[Any]] = {}
        for obj in objs:
            for group_id in self._delete_group_ids(obj):
                if group_id not in asked:
                    asked[group_id] = option_group_edit_refusals(group_id, self._delete_class, request)
                if asked[group_id]:
                    refused_roots.extend(root for root in asked[group_id] if root not in refused_roots)
                    if str(obj) not in refused_objs:
                        refused_objs.append(str(obj))
        if not refused_objs:
            return None
        return option_refusal_message(self._delete_class, refused_roots, deleted=self._delete_class == "meaning"), refused_objs


class OptionLabelInline(SchemaEditPolicyInlineMixin, admin.TabularInline):
    model = models.OptionLabel
    formset = OptionEditPolicyFormSet
    extra = 0


class OptionInline(SchemaEditPolicyInlineMixin, admin.TabularInline):
    model = models.Option
    formset = OptionEditPolicyFormSet
    extra = 0
    fields = ("group", "object_id", "value", "order")
    readonly_fields = ("group", "object_id", "value")


@admin.register(models.Option)
class OptionAdmin(OptionEditPolicyAdminMixin, admin.ModelAdmin):
    list_display = (
        "object_id",
        "value",
        "order",
        "group",
        "last_updated",
    )
    inlines = [OptionLabelInline]
    list_select_related = ("group",)
    list_filter = ("group", "last_updated")
    search_fields = ("value", "object_id", "group__group")
    list_per_page = 50
    date_hierarchy = "last_updated"
    readonly_fields = ("group", "object_id", "value", "created_by", "updated_by")

    def _delete_group_ids(self, obj) -> list[Any]:
        """Deleting an option changes what answers mean in every form using its group."""
        return [obj.group_id]


@admin.register(models.OptionGroup)
class OptionGroupAdmin(OptionEditPolicyAdminMixin, admin.ModelAdmin):
    list_display = ("group", "content_type", "option_count")
    search_fields = ("group",)
    list_filter = ("content_type",)
    inlines = [OptionInline, NodeInline]

    @admin.display(description="Options Count")
    def option_count(self, obj):
        """Display the number of options in this group."""
        if obj.pk:
            return obj.option_set.count()
        return 0

    def _delete_group_ids(self, obj) -> list[Any]:
        """
        Deleting a group deletes its options. In practice this never refuses: a group any node
        uses is protected by the node's foreign key, so a group that can be deleted has no forms.
        """
        return [obj.pk]


@admin.register(models.OptionLabel)
class OptionLabelAdmin(OptionEditPolicyAdminMixin, admin.ModelAdmin):
    list_display = (
        "label",
        "lang",
        "option",
    )
    readonly_fields = ("option",)
    search_fields = ("label", "option__value", "option__group__group")
    list_filter = ("lang", "option__group")
    list_select_related = ("option", "option__group")
    list_per_page = 50

    # A label or translation is presentational: deleting one is still asked about, as that.
    _delete_class: EditClass = "presentational"

    def _delete_group_ids(self, obj) -> list[Any]:
        return [obj.option.group_id]


@admin.register(models.SchemaVersion)
class SchemaVersionAdmin(admin.ModelAdmin):
    """Read-only: a version is minted by a migration or a design save, never by hand (Shared ADR-0006)."""

    list_display = ("form_type", "version", "migration", "minted_at")
    list_filter = ("form_type",)
    search_fields = ("form_type", "migration")

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


# NOTE: SeparatedSubmission and Submission are imported at the top of the file


def _answer_text(value: Any) -> str:
    """An answer as text: a string as it is, an absent answer as a dash, anything else as JSON."""
    if value is None:
        return "-"
    if isinstance(value, str):
        return value
    return json.dumps(value, indent=2, ensure_ascii=False)


def _answer_block(value: Any) -> str:
    return format_html('<pre style="white-space: pre-wrap">{}</pre>', _answer_text(value))


def _answer_path_text(path: list[str]) -> str:
    """``["members", <row uuid>, "name"]`` as "members > row 1A2B3C4D > name": every second part is a row."""
    return " > ".join(f"row {short_uuid(part)}" if index % 2 else part for index, part in enumerate(path))


def _html_table(headings: tuple[str, ...], rows: Sequence[tuple[str, ...]]) -> str:
    """A table of plain text. Answers are whatever a person typed, so every cell is escaped."""
    head = format_html_join("", "<th>{}</th>", ((heading,) for heading in headings))
    body = format_html_join(
        "",
        "<tr>{}</tr>",
        ((format_html_join("", '<td style="white-space: pre-wrap; overflow-wrap: anywhere">{}</td>', ((cell,) for cell in row)),) for row in rows),
    )
    return format_html("<table><thead><tr>{}</tr></thead><tbody>{}</tbody></table>", head, body)


def _changed_answers(before: Any, after: Any) -> list[tuple[str, str, str]]:
    """One (answer, before, after) row of text for each answer that differs."""
    # The columns accept any JSON, and only an object has separate answers to compare.
    if not isinstance(before, dict) or not isinstance(after, dict):
        before, after = {"answers": before}, {"answers": after}
    rows = []
    for change in answer_changes(before, after):
        old, new = _answer_text(change["from"]), _answer_text(change["to"])
        if old == new:
            # "5" and 5 read the same as text, and the difference is the change.
            old, new = json.dumps(change["from"], ensure_ascii=False), json.dumps(change["to"], ensure_ascii=False)
        path = _answer_path_text(change["path"])
        rows.append((f"{path} (row order)" if change["what"] == "order" else path, old, new))
    return rows


def _answers_table(heading: str, answers: Any) -> str:
    """Every top-level answer, under ``heading``: for the first or last event of a submission."""
    stored = answers if isinstance(answers, dict) else {"answers": answers}
    return format_html("<div><p>{}</p>{}</div>", heading, _html_table(("Answer", "Value"), [(key, _answer_text(value)) for key, value in stored.items()]))


def _changes_table(changed: Sequence[tuple[str, str, str]], compared: Sequence[str]) -> str:
    """The differences; if there are none, a sentence naming what was compared, as other columns may have changed."""
    if not changed:
        return f"No difference from the event before in the answers, or in: {', '.join(compared).lower()}."
    return _html_table(("Changed", "Before", "After"), changed)


def _status_text(status: Any) -> str:
    return str(dict(Submission.Status.choices).get(status, status))


def _missing_user(user_id: Any) -> str:
    return f"user {user_id} (deleted)"


class EventTimeFilter(admin.DateFieldListFilter):
    """The usual date filter, headed "time" like the column rather than "pgh created at"."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.title = "time"


class EventPageAdmin(admin.ModelAdmin):
    """What the admin pages of every kind of submission event share: a list, newest first, that stays quick on a large table."""

    #: When the event was recorded.
    time_field: str
    #: The column holding the answers, by far the largest: the list never loads it.
    answers_column: str
    #: The indexed columns a UUID typed in the search box is looked up in.
    uuid_search_fields: tuple[str, ...]

    list_per_page = 50
    # These tables grow with every save, so the list never counts all of them a second time.
    show_full_result_count = False
    ordering = ("-pk",)
    # Only makes the search box appear; ``get_search_results`` decides what is searched.
    search_fields = ("form_type",)

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        match = request.resolver_match
        if match is not None and "object_id" in match.kwargs:
            return queryset
        return queryset.defer(self.answers_column)

    def get_search_results(self, request, queryset, search_term):
        """A UUID, or its first 8 or more characters, finds events through an index; other text, form types starting with it."""
        term = search_term.strip()
        digits = term.replace("-", "")
        if not re.fullmatch(r"[0-9a-fA-F]{8,32}", digits):
            return queryset.filter(form_type__istartswith=term), False
        first, last = uuid.UUID(digits.ljust(32, "0")), uuid.UUID(digits.ljust(32, "f"))
        return queryset.filter(reduce(operator.or_, (Q(**{f"{field}__gte": first, f"{field}__lte": last}) for field in self.uuid_search_fields))), False

    def _history_link(self, key: Any, *, short: bool = False) -> str:
        """A link to this list, showing only the events of ``key``. Works after ``key`` is deleted."""
        url = reverse(f"admin:{self.opts.app_label}_{self.opts.model_name}_changelist", current_app=self.admin_site.name)
        return format_html('<a href="{}?q={}" title="{}">{}</a>', url, key, key, short_uuid(key) if short else key)

    @admin.display(description="Time", ordering="pk")
    def time(self, obj) -> str:
        # To the second: one save often records several events within a minute.
        return timezone.localtime(getattr(obj, self.time_field)).strftime("%Y-%m-%d %H:%M:%S")


def _event_title(event) -> str:
    """What an event is called on its page: "update of Household 1A2B3C4D"."""
    return f"{event.pgh_label} of {event.form_type} {short_uuid(event.pgh_obj_id)}"


# The event models are generated by pghistory, so there is no class body to name them in;
# without this each one is "SubmissionEvent object (166639)".
for _event_model in (Submission.pgh_event_model, SeparatedSubmission.pgh_event_model):  # type: ignore[attr-defined]
    _event_model.__str__ = _event_title


class AnswerEventAdmin(EventPageAdmin, pghistory.admin.EventModelAdmin):
    """
    The events the database recorded for a submission or a separated submission: a list saying
    what happened to which one, and a page for each event showing what it changed. Read-only.
    """

    #: The columns, besides the answers, whose changes the event page lists.
    compared_columns: tuple[str, ...] = ("status", "user", "form_type")
    time_field = "pgh_created_at"
    answers_column = "fields"
    uuid_search_fields: tuple[str, ...] = ("pgh_obj_id",)

    # pghistory's own filters stay: its "Events" buttons on other pages link here through them.
    list_filter = [*pghistory.admin.EventModelAdmin.list_filter, "status", "form_type", ("pgh_created_at", EventTimeFilter)]
    list_select_related = ("user",)

    @admin.display(description="Action", ordering="pgh_label")
    def action(self, obj) -> str:
        return obj.pgh_label

    @admin.display(description="Owner", ordering="user")
    def owner(self, obj) -> str:
        """The submission's user, who is not necessarily the person who made this change."""
        if obj.user_id is None:
            return "-"
        try:
            user = obj.user
        except django.core.exceptions.ObjectDoesNotExist:
            user = None
        # Events outlive the users they name.
        return str(user) if user is not None else _missing_user(obj.user_id)

    @admin.display(description="All events")
    def full_history(self, obj) -> str:
        return self._history_link(obj.pgh_obj_id)

    @admin.display(description="Recorded context")
    def recorded_context(self, obj) -> str:
        """What the application attached to the change, such as the user and page, if it does so."""
        context = obj.pgh_context
        if context is None or not context.metadata:
            return "-"
        return _answer_block(context.metadata)

    @admin.display(description="Answers")
    def answers(self, obj) -> str:
        return _answer_block(obj.fields)

    def _column_text(self, obj, column: str) -> str:
        if column == "status":
            return obj.get_status_display()
        if column == "user":
            return self.owner(obj)
        field: Any = self.opts.get_field(column)
        value = getattr(obj, field.attname)
        return "-" if value is None else str(value)

    def _column_heading(self, column: str) -> str:
        field: Any = self.opts.get_field(column)
        return "Owner" if column == "user" else str(field.verbose_name).capitalize()

    def _changed_columns(self, before, after) -> list[tuple[str, str, str]]:
        changed = []
        for column in self.compared_columns:
            field: Any = self.opts.get_field(column)
            if getattr(before, field.attname) != getattr(after, field.attname):
                changed.append((self._column_heading(column), self._column_text(before, column), self._column_text(after, column)))
        return changed

    @admin.display(description="What changed")
    def what_changed(self, obj) -> str:
        """This event compared with the one before it for the same object."""
        if obj.pgh_label in ("insert", "delete"):
            text = "Created with these answers:" if obj.pgh_label == "insert" else "Deleted. Its last answers were:"
            return _answers_table(text, obj.fields)
        previous = self.model._default_manager.filter(pgh_obj_id=obj.pgh_obj_id, pgh_id__lt=obj.pgh_id).order_by("-pgh_id").first()
        if previous is None:
            return "No earlier event was recorded, so there is nothing to compare this one with."
        return _changes_table(self._changed_columns(previous, obj) + _changed_answers(previous.fields, obj.fields), [self._column_heading(column) for column in self.compared_columns])


@admin.register(Submission.pgh_event_model)  # type: ignore[attr-defined]
class SubmissionEventAdmin(AnswerEventAdmin):
    """Admin for Submission events."""

    compared_columns = ("status", "user", "form_type", "is_active")
    list_display = ("time", "action", "submission_key", "form_type", "status", "owner", "is_active")
    search_help_text = "A submission's key (or its first 8 characters), or the start of a form type"
    fieldsets = (
        (None, {"fields": ("time", "action", "full_history", "recorded_context")}),
        ("What changed", {"fields": ("what_changed",)}),
        ("Stored after this event", {"fields": ("form_type", "status", "owner", "is_active", "created", "updated")}),
        ("All answers", {"classes": ("collapse",), "fields": ("answers",)}),
    )
    readonly_fields = ("time", "action", "full_history", "recorded_context", "what_changed", "owner", "answers")

    @admin.display(description="Submission", ordering="pgh_obj")
    def submission_key(self, obj) -> str:
        return self._history_link(obj.pgh_obj_id, short=True)


@admin.register(SeparatedSubmission.pgh_event_model)  # type: ignore[attr-defined]
class SeparatedSubmissionEventAdmin(AnswerEventAdmin):
    """Admin for SeparatedSubmission events."""

    compared_columns = ("status", "user", "form_type", "repeater_key", "repeater_parent", "repeater_rank")
    uuid_search_fields = ("pgh_obj_id", "submission_id")
    list_display = ("time", "action", "row_id", "submission_key", "form_type", "repeater_key", "status", "owner")
    search_help_text = "A row's id or a submission's key (or the first 8 characters), or the start of a form type"
    fieldsets = (
        (None, {"fields": ("time", "action", "full_history", "submission_history", "recorded_context")}),
        ("What changed", {"fields": ("what_changed",)}),
        ("Stored after this event", {"fields": ("form_type", "status", "owner", "repeater_key", "parent_id", "repeater_rank", "created")}),
        ("All answers", {"classes": ("collapse",), "fields": ("answers",)}),
    )
    readonly_fields = ("time", "action", "full_history", "submission_history", "recorded_context", "what_changed", "owner", "parent_id", "answers")

    @admin.display(description="Row", ordering="pgh_obj")
    def row_id(self, obj) -> str:
        return self._history_link(obj.pgh_obj_id, short=True)

    @admin.display(description="Submission", ordering="submission")
    def submission_key(self, obj) -> str:
        return self._history_link(obj.submission_id, short=True)

    @admin.display(description="All events of its submission")
    def submission_history(self, obj) -> str:
        return self._history_link(obj.submission_id)

    @admin.display(description="Repeater parent")
    def parent_id(self, obj) -> str:
        # The id only: the parent row may be gone.
        return str(obj.repeater_parent_id or "-")


@admin.register(SubmissionEventRecord)
class SubmissionEventRecordAdmin(EventPageAdmin):
    """The events the default sink stored. Read-only: the table refuses changes anyway."""

    time_field = "recorded_at"
    answers_column = "event"
    uuid_search_fields = ("submission", "event_id")
    #: The parts of a submission's state, besides its answers, whose changes the event page lists.
    details = {"status": "Status", "owner": "Owner", "form_type": "Form type", "is_active": "Is active"}
    list_display = ("time", "type", "submission_key", "form_type", "actor")
    # Sorting by another column would make the database open every event to read its actor.
    sortable_by = ("time",)
    list_filter = ("type", "form_type", ("recorded_at", EventTimeFilter))
    search_help_text = "A submission's key or an event's id (or the first 8 characters), or the start of a form type"
    fieldsets = (
        (None, {"fields": ("time", "type", "full_history", "form_type", "recorded_context")}),
        (
            "What changed",
            {
                "fields": ("what_changed",),
                "description": "Earlier values are worked out from the events recorded before this one. A write that recorded no event, such as a bulk update, can make them wrong.",
            },
        ),
        ("The event as recorded", {"classes": ("collapse",), "fields": ("event_id", "occurred_at", "recorded_at", "whole_event")}),
    )
    readonly_fields = ("time", "type", "full_history", "form_type", "recorded_context", "what_changed", "event_id", "occurred_at", "recorded_at", "whole_event")

    def get_queryset(self, request):
        # Read by the database, so the list can show it without loading the event.
        return super().get_queryset(request).annotate(recorded_actor=KeyTextTransform("actor", KeyTransform("context", "event")))

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Submission")
    def submission_key(self, obj) -> str:
        return self._history_link(obj.submission, short=True)

    @admin.display(description="By")
    def actor(self, obj) -> str:
        """Who the application said made the change, if it said."""
        return obj.recorded_actor or "-"

    @admin.display(description="All events")
    def full_history(self, obj) -> str:
        return self._history_link(obj.submission)

    @admin.display(description="Recorded context")
    def recorded_context(self, obj) -> str:
        return _answer_block(obj.event.get("context") or None)

    @admin.display(description="Event")
    def whole_event(self, obj) -> str:
        return _answer_block(obj.event)

    @admin.display(description="What changed")
    def what_changed(self, obj) -> str:
        """The submission just before this event compared with just after it, worked out from its events so far."""
        events = SubmissionEventRecord.objects.filter(submission=obj.submission, pk__lte=obj.pk).order_by("pk").values_list("event", flat=True)
        try:
            states = [state for _event, state in fold_versions(events)]
        except ValueError:
            # The history starts part-way through, or a write in it was never recorded in a way the replay trips on.
            return self._own_changes(obj.event)
        after = states[-1]
        before = states[-2] if len(states) > 1 else None
        if isinstance(after, SubmissionState) and before is None:
            return _answers_table("Created with these answers:" if obj.type == SUBMISSION_CREATE else "First recorded with these answers:", after.fields)
        if after is None and isinstance(before, SubmissionState):
            return _answers_table("Deleted. Its last recorded answers were:", before.fields)
        if not isinstance(before, SubmissionState) or not isinstance(after, SubmissionState):
            return self._own_changes(obj.event)
        if obj.type != SUBMISSION_RESET and not event_fits(obj.event, before, after):
            return self._own_changes(obj.event)
        details = [
            (heading, self._detail_text(name, getattr(before, name)), self._detail_text(name, getattr(after, name)))
            for name, heading in self.details.items()
            if getattr(before, name) != getattr(after, name)
        ]
        return _changes_table(details + _changed_answers(before.fields, after.fields), list(self.details.values()))

    @staticmethod
    def _detail_text(name: str, value: Any) -> str:
        if name == "status":
            return _status_text(value)
        if name == "owner" and value is not None:
            return str(get_user_model()._base_manager.filter(pk=value).first() or _missing_user(value))
        return "-" if value is None else str(value)

    def _own_changes(self, event: dict[str, Any]) -> str:
        """What the event says by itself, when the submission before it is not known: new values, but not old ones."""
        rows = [(key, _answer_text(value)) for key, value in event.get("fields", {}).items()]
        changes = event.get("changes", {})
        rows += [(key, _answer_text(value)) for key, value in changes.get("set", {}).items()]
        rows += [(key, "(cleared)") for key in changes.get("unset", [])]
        rows += [(f"{key} (row changes)", _answer_text(value)) for key, value in changes.get("rows", {}).items()]
        if "previous_status" in event:
            rows.append(("Status before", _status_text(event["previous_status"])))
        rows += [(heading, self._detail_text(name, event[name])) for name, heading in self.details.items() if name in event and name != "form_type"]
        if event["type"] in (SUBMISSION_REMOVE, SUBMISSION_RESTORE):
            rows.append((self.details["is_active"], str(event["type"] == SUBMISSION_RESTORE)))
        if event["type"] == SUBMISSION_EDIT and not rows:
            # An edit that carries nothing else was recorded because the form type changed.
            rows.append((self.details["form_type"], event["form_type"]))
        note = "The events before this one are incomplete, so earlier values are not known."
        if not rows:
            return note
        return format_html("<div><p>{} This event itself recorded:</p>{}</div>", note, _html_table(("Changed", "After"), rows))


class SeparatedSubmissionForm(forms.ModelForm):
    class Meta:
        model = SeparatedSubmission
        fields = "__all__"
        widgets = {
            "id": forms.HiddenInput(),
        }


def _apply_flag_bookkeeping(flag: Flag, user: AbstractBaseUser, *, assignment_changed: bool) -> None:
    """
    Populate the audit fields the flag forms leave readonly.

    Shared by FlagAdmin.save_model and the FlagInline path through
    SeparatedSubmissionAdmin.save_formset, so both write paths record the
    same created_by/resolved_by/assigned_at bookkeeping.

    The user FKs are written by ``_id`` so the annotation can stay at
    ``AbstractBaseUser`` rather than the concrete swappable user model.
    """
    if flag.pk is None and flag.created_by_id is None:
        flag.created_by_id = user.pk
    if flag.resolved_at is None:
        # Re-opened (or never resolved): a stale resolved_by would attribute
        # any later resolution to the wrong user.
        flag.resolved_by_id = None
    elif flag.resolved_by_id is None:
        flag.resolved_by_id = user.pk
    if assignment_changed:
        flag.assigned_at = timezone.now() if flag.assigned_to_id else None


class FlagInline(admin.TabularInline):
    """Inline for managing quality flags from a SeparatedSubmission change page."""

    model = Flag
    fk_name = "separated_submission"
    extra = 0
    fields = ("flag_type", "severity", "message", "assigned_to", "assigned_at", "resolved_at", "resolved_by", "created")
    readonly_fields = ("created", "resolved_by", "assigned_at")
    raw_id_fields = ("assigned_to",)


class SeparatedSubmissionInline(admin.TabularInline):
    """Inline for showing separated submissions within a Submission."""

    model = SeparatedSubmission
    form = SeparatedSubmissionForm
    extra = 0
    show_change_link = True
    can_delete = False
    readonly_fields = [f.name for f in SeparatedSubmission._meta.fields if f.name != "id"]


@admin.register(Submission)
class SubmissionAdmin(admin.ModelAdmin):
    """Admin for Submission model."""

    list_display = ("short_key", "user", "created", "status", "form_type", "is_verified", "flagged", "is_active")
    list_filter = ("is_active", "user", "status", "form_type", "created")
    search_fields = ("key", "form_type", "user__username", "user__email")
    list_select_related = ("user",)
    list_per_page = 50
    readonly_fields = ("key", "created", "updated")
    inlines = [SeparatedSubmissionInline]
    date_hierarchy = "created"

    def get_queryset(self, request):
        # Only the boolean is rendered (see ``flagged`` below); the full
        # ``with_unresolved_flags`` also builds a per-row JSONBAgg this page
        # never displays.
        return super().get_queryset(request).with_has_unresolved_flags()

    @admin.display(description="Key", ordering="key")
    def short_key(self, obj: Submission | None) -> str:
        return short_uuid(obj.key) if obj else ""

    @admin.display(boolean=True)
    def is_verified(self, obj: Submission) -> bool:
        """Returns whether this submission is verified."""
        return obj.status == Submission.Status.VERIFIED

    @admin.display(boolean=True, description="Flagged", ordering="has_unresolved_flags")
    def flagged(self, obj: Submission) -> bool:
        """Whether this submission has unresolved quality flags."""
        return bool(getattr(obj, "has_unresolved_flags", False))


@admin.register(SeparatedSubmission)
class SeparatedSubmissionAdmin(admin.ModelAdmin):
    """Admin for SeparatedSubmission model."""

    # `repeater_order` is no longer a column (#74) and the admin changelist cannot sort
    # on a per-row descriptor, so the position is not shown here. `repeater_key` groups
    # the rows; the order within a group is `repeater_rank`.
    list_display = ("short_id", "user", "created", "status", "form_type", "is_verified", "flagged", "repeater_key", "repeater_rank")
    list_filter = ("user", "status", "form_type", "repeater_key", "created")
    search_fields = ("id", "form_type", "user__username", "user__email", "repeater_key")
    readonly_fields = [f.name for f in SeparatedSubmission._meta.fields]
    list_select_related = ("submission", "user", "repeater_parent")
    list_per_page = 50
    date_hierarchy = "created"
    inlines = [FlagInline]

    def get_queryset(self, request):
        # Only the boolean is rendered (see ``flagged`` below); the full
        # ``with_unresolved_flags`` also builds a per-row JSONBAgg this page
        # never displays.
        return super().get_queryset(request).with_has_unresolved_flags()

    def save_formset(self, request, form, formset, change):
        """Apply the same flag bookkeeping as FlagAdmin.save_model to inline saves."""
        if formset.model is not Flag:
            return super().save_formset(request, form, formset, change)
        instances = formset.save(commit=False)
        for obj in formset.deleted_objects:
            obj.delete()
        for inline_form in formset.forms:
            obj = inline_form.instance
            if not any(obj is instance for instance in instances):
                continue
            _apply_flag_bookkeeping(obj, request.user, assignment_changed="assigned_to" in inline_form.changed_data)
            obj.save()
        formset.save_m2m()

    @admin.display(description="ID", ordering="id")
    def short_id(self, obj: SeparatedSubmission | None) -> str:
        return short_uuid(obj.id) if obj else ""

    @admin.display(boolean=True)
    def is_verified(self, obj: SeparatedSubmission) -> bool:
        """Returns whether the parent submission is verified."""
        return obj.submission.status == Submission.Status.VERIFIED

    @admin.display(boolean=True, description="Flagged", ordering="has_unresolved_flags")
    def flagged(self, obj: SeparatedSubmission) -> bool:
        """Whether this separated submission has unresolved quality flags."""
        return bool(getattr(obj, "has_unresolved_flags", False))


@admin.register(SubmissionFile)
class SubmissionFileAdmin(admin.ModelAdmin):
    list_display = ["submission", "file", "user", "date_uploaded", "deleted"]
    list_filter = ("deleted", "date_uploaded", "user")
    search_fields = ("submission", "file", "user__username", "user__email", "comment")
    list_select_related = ("user",)
    list_per_page = 50
    date_hierarchy = "date_uploaded"
    readonly_fields = ("submission", "file", "user", "date_uploaded", "comment", "deleted")


@admin.register(SeparatedSubmissionImport)
class SeparatedSubmissionImportAdmin(admin.ModelAdmin):
    """Admin for SeparatedSubmissionImport model."""

    list_display = ("id", "submission", "created", "success", "message_preview")
    list_filter = ("success", "created")
    readonly_fields = ("submission", "created", "success", "message")
    list_select_related = ("submission", "submission__user")
    list_per_page = 50
    date_hierarchy = "created"
    search_fields = ("message", "submission__form_type", "submission__id")

    @admin.display(description="Message")
    def message_preview(self, obj):
        """Show truncated message preview."""
        if obj.message:
            max_length = 100
            if len(obj.message) > max_length:
                return f"{obj.message[:max_length]}..."
            return obj.message
        return "-"


class ResolvedFlagFilter(admin.SimpleListFilter):
    """Filter flags by whether they have been resolved."""

    title = "resolution status"
    parameter_name = "resolved"

    def lookups(self, request, model_admin):
        return (("unresolved", "Unresolved"), ("resolved", "Resolved"))

    def queryset(self, request, queryset):
        if self.value() == "unresolved":
            return queryset.filter(resolved_at__isnull=True)
        if self.value() == "resolved":
            return queryset.filter(resolved_at__isnull=False)
        return queryset


class AssignedToMeFilter(admin.SimpleListFilter):
    """Filter flags assigned to the current user."""

    title = "assignment"
    parameter_name = "mine"

    def lookups(self, request, model_admin):
        return (("me", "Assigned to me"), ("unassigned", "Unassigned"))

    def queryset(self, request, queryset):
        if self.value() == "me":
            return queryset.filter(assigned_to=request.user)
        if self.value() == "unassigned":
            return queryset.filter(assigned_to__isnull=True)
        return queryset


@admin.register(Flag)
class FlagAdmin(admin.ModelAdmin):
    list_display = (
        "separated_submission",
        "request_key",
        "flag_type",
        "severity",
        "is_resolved",
        "assigned_to",
        "created_by",
        "created",
        "message_preview",
    )
    # ``assigned_to`` uses RelatedOnlyFieldListFilter: the default
    # RelatedFieldListFilter renders every row of the user table, which on a
    # real deployment is a multi-thousand-option <select> on every page load.
    list_filter = (
        "severity",
        "flag_type",
        ResolvedFlagFilter,
        AssignedToMeFilter,
        ("assigned_to", admin.RelatedOnlyFieldListFilter),
    )
    search_fields = ("flag_type", "message", "separated_submission__id", "request_key")
    readonly_fields = ("created", "resolved_by", "created_by", "assigned_at", "params")
    date_hierarchy = "created"
    raw_id_fields = ("separated_submission", "assigned_to")
    list_select_related = ("separated_submission", "assigned_to", "created_by")
    actions = ("assign_to_me", "mark_resolved")

    @admin.display(boolean=True, description="Resolved", ordering="resolved_at")
    def is_resolved(self, obj: Flag) -> bool:
        # The method exists for boolean=True/ordering; the rule itself lives on
        # the model.
        return obj.is_resolved

    @admin.display(description="Message")
    def message_preview(self, obj: Flag) -> str:
        if obj.message:
            max_length = 80
            if len(obj.message) > max_length:
                return f"{obj.message[:max_length]}..."
            return obj.message
        return "-"

    def save_model(self, request, obj, form, change):
        """Auto-populate audit/assignment fields from the admin context."""
        _apply_flag_bookkeeping(obj, request.user, assignment_changed="assigned_to" in form.changed_data)
        super().save_model(request, obj, form, change)

    # ``permissions`` is required, not optional: Django's
    # ``_filter_actions_by_permissions`` offers any action *without* an
    # ``allowed_permissions`` attribute unconditionally, and the changelist
    # itself only requires view-or-change. Without this a staff user holding
    # only ``view_flag`` could claim and mass-resolve the whole triage queue.
    @admin.action(description="Assign selected flags to me", permissions=["change"])
    def assign_to_me(self, request, queryset):
        updated = queryset.filter(assigned_to__isnull=True).update(assigned_to=request.user, assigned_at=timezone.now())
        skipped = queryset.count() - updated
        message = f"{updated} flag(s) assigned to you."
        if skipped:
            message += f" {skipped} already-assigned flag(s) were left unchanged."
        self.message_user(request, message)

    @admin.action(description="Mark selected flags resolved", permissions=["change"])
    def mark_resolved(self, request, queryset):
        updated = queryset.filter(resolved_at__isnull=True).update(resolved_at=timezone.now(), resolved_by=request.user)
        self.message_user(request, f"{updated} flag(s) marked resolved.")
