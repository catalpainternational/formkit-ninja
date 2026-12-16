"""
#95: saving a node through the admin, unchanged, must not write the node's own database id
into its schema as the HTML id.
"""

from django.contrib import admin
from django.test import RequestFactory, override_settings

from formkit_ninja import models
from formkit_ninja.admin import FormKitElementForm, FormKitSchemaNodeAdmin
from tests.test_schema_edit_policy import POLICY, _form_data


def _admin_form(node, admin_user):
    request = RequestFactory().post("/")
    request.user = admin_user
    return FormKitSchemaNodeAdmin(models.FormKitSchemaNode, admin.site).get_form(request, node, change=True)


def test_an_unchanged_admin_save_leaves_a_missing_id_missing(db, admin_user):
    node = models.FormKitSchemaNode.objects.create(node_type="$formkit", label="Age", node={"$formkit": "text", "name": "age"})
    form_class = _admin_form(node, admin_user)

    assert form_class(instance=node)["html_id"].value() in (None, "")

    bound = form_class(data=_form_data(form_class(instance=node)), instance=models.FormKitSchemaNode.objects.get(pk=node.pk))
    assert bound.is_valid(), bound.errors
    bound.save()
    node.refresh_from_db()
    assert "id" not in node.node


def test_an_id_typed_in_the_admin_is_saved(db, admin_user):
    node = models.FormKitSchemaNode.objects.create(node_type="$formkit", label="Age", node={"$formkit": "text", "name": "age"})
    form_class = _admin_form(node, admin_user)

    data = _form_data(form_class(instance=node))
    data["html_id"] = "age-input"
    bound = form_class(data=data, instance=models.FormKitSchemaNode.objects.get(pk=node.pk))
    assert bound.is_valid(), bound.errors
    bound.save()
    node.refresh_from_db()
    assert node.node["id"] == "age-input"


@override_settings(FORMKIT_NINJA_SCHEMA_EDIT_POLICY=POLICY)
def test_an_unchanged_admin_save_is_presentational_under_a_policy(db, admin_user):
    node = models.FormKitSchemaNode.objects.create(node_type="$formkit", label="Age", node={"$formkit": "text", "name": "age", "validation": "required"})
    form_class = _admin_form(node, admin_user)

    bound = form_class(data=_form_data(form_class(instance=node)), instance=models.FormKitSchemaNode.objects.get(pk=node.pk))
    assert bound.is_valid(), bound.non_field_errors()


def test_an_unchanged_admin_save_adds_no_empty_keys(db, admin_user):
    stored = {"$formkit": "text", "name": "age", "label": "Age"}
    node = models.FormKitSchemaNode.objects.create(node_type="$formkit", label="Age", node=dict(stored))
    form_class = _admin_form(node, admin_user)

    bound = form_class(data=_form_data(form_class(instance=node)), instance=models.FormKitSchemaNode.objects.get(pk=node.pk))
    assert bound.is_valid(), bound.errors
    bound.save()
    node.refresh_from_db()
    assert {k: v for k, v in node.node.items() if v not in ("", None)} == stored
    assert sorted(node.node) == sorted(stored)


def test_clearing_a_key_the_node_has_still_saves_it_cleared(db, admin_user):
    node = models.FormKitSchemaNode.objects.create(node_type="$formkit", label="Age", node={"$formkit": "text", "name": "age", "help": "In years"})
    form_class = _admin_form(node, admin_user)

    data = _form_data(form_class(instance=node))
    data["help"] = ""
    bound = form_class(data=data, instance=models.FormKitSchemaNode.objects.get(pk=node.pk))
    assert bound.is_valid(), bound.errors
    bound.save()
    node.refresh_from_db()
    assert node.node["help"] == ""


def test_an_element_without_attrs_gets_no_attrs_from_an_unchanged_save():
    node = models.FormKitSchemaNode(node_type="$el", node={"$el": "span"}, label="el")
    data = {"label": node.label, "description": "", "text_content": "", "is_active": True, "protected": False, "attrs__class": "", "name": "", "el": "span"}
    form = FormKitElementForm(data=data, instance=node)
    assert form.is_valid(), form.errors
    saved = form.save(commit=False)
    assert "attrs" not in saved.node


def test_clearing_an_elements_class_still_saves_it_cleared():
    node = models.FormKitSchemaNode(node_type="$el", node={"$el": "span", "attrs": {"class": "c0", "style": "s1"}}, label="el")
    data = {"label": node.label, "description": "", "text_content": "", "is_active": True, "protected": False, "attrs__class": "", "name": "", "el": "span"}
    form = FormKitElementForm(data=data, instance=node)
    assert form.is_valid(), form.errors
    saved = form.save(commit=False)
    assert saved.node["attrs"] == {"class": "", "style": "s1"}


def test_an_unchanged_admin_save_keeps_a_translated_label_translated(db, admin_user):
    node = models.FormKitSchemaNode.objects.create(
        node_type="$formkit",
        label="form.age.label",
        node={"$formkit": "text", "name": "age"},
        text_keys={"label": {"key": "form.age.label"}},
    )
    before = node.get_node_values()["label"]
    form_class = _admin_form(node, admin_user)

    bound = form_class(data=_form_data(form_class(instance=node)), instance=models.FormKitSchemaNode.objects.get(pk=node.pk))
    assert bound.is_valid(), bound.errors
    bound.save()
    node.refresh_from_db()
    assert "label" not in node.node
    assert node.get_node_values()["label"] == before


def test_a_promoted_prop_kept_only_in_its_column_still_shows_in_the_admin_form(db, admin_user):
    node = models.FormKitSchemaNode.objects.create(node_type="$formkit", label="Age", node={"$formkit": "number", "name": "age"})
    models.FormKitSchemaNode.objects.filter(pk=node.pk).update(min=3)
    node.refresh_from_db()
    assert "min" not in node.node
    assert _admin_form(node, admin_user)(instance=node)["min"].value() == "3"
