from __future__ import annotations

import logging
import uuid
import warnings
from keyword import iskeyword, issoftkeyword
from typing import Any, Iterable, TypedDict, get_args

import pghistory
import pgtrigger
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.contrib.postgres.expressions import ArraySubquery
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, OuterRef, Q, Subquery
from django.db.models.aggregates import Max
from django.db.models.functions import Greatest
from django.utils import timezone, translation
from rich.console import Console

from formkit_ninja import calculations, conditions, formkit_schema, option_sources, triggers
from formkit_ninja import text_keys as text_keys_module

# Re export "form_submission" models
from formkit_ninja.code_generation_config import CodeGenerationConfig  # noqa: F401
from formkit_ninja.date_constraints import to_props, validate_date_constraints
from formkit_ninja.form_submission.models import (
    SeparatedSubmission,  # noqa: F401
    Submission,  # noqa: F401
    SubmissionEventRecord,  # noqa: F401
    SubmissionField,  # noqa: F401
    SubmissionFile,  # noqa: F401
)
from formkit_ninja.schema_props import merge_additional_props_under, strip_stale_recognised_props
from formkit_ninja.utils import short_uuid

console = Console()
log = console.log

logger = logging.getLogger()


def check_valid_django_id(key: str):
    if not key:
        raise ValidationError("Name cannot be empty")
    if key[0].isdigit():
        raise ValidationError(f"{key} is not valid, it cannot start with a digit")
    if not key.isidentifier() or iskeyword(key) or issoftkeyword(key):
        raise ValidationError(f"{key} cannot be used as a keyword. Should be a valid python identifier")
    if key[-1] == "_":
        raise ValidationError(f"{key} is not valid, it cannot end with an underscore")


class UuidIdModel(models.Model):
    """
    Consistently use fields which will
    help with syncing data:
     - UUID field is the ID
     - Created field
     - Last Modified field
     - updated_by (optional)
     - created_by (optional)
    """

    class Meta:
        abstract = True

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, unique=True)
    created = models.DateTimeField(default=timezone.now, blank=True, null=True)
    updated = models.DateTimeField(auto_now=True, blank=True, null=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", blank=True, null=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", blank=True, null=True)


class OptionDict(TypedDict):
    value: str
    label: str


class OptionGroup(models.Model):
    """
    This intended to be a "collection" of choices
    For instance all the values in a single PNDS zTable
    Also intended to allow users to add / modify their __own__ 'Options'
    for idb and formkit to recognize
    """

    group = models.CharField(max_length=1024, primary_key=True, help_text="The label to use for these options")
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        help_text=("This is an optional reference to the original source object for this set of options (typically a table from which we copy options)"),
    )

    # If the object is a "Content Type" we expect it to have a similar layout to this

    def save(self, *args, **kwargs):
        # Prior to save ensure that content_type, if present, fits suitable schema
        if self.content_type:
            klass = self.content_type.model_class()
            try:
                if klass._meta.get_field("value") is None or not hasattr(klass, "label_set"):
                    raise ValueError(f"Expected {klass} to have a 'value' field and a 'label_set' attribute")
            except Exception as E:
                raise ValueError(f"Expected {klass} to have a 'value' field and a 'label_set' attribute") from E
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.group}"

    @classmethod
    def copy_table(cls, model: type[models.Model], field: str, language: str | None = "en", group_name: str | None = None):
        """
        Copy an existing table of options into this OptionGroup
        """

        with transaction.atomic():
            group_obj, group_created = cls.objects.get_or_create(group=group_name, content_type=ContentType.objects.get_for_model(model))
            log(group_obj)

            from typing import Any, cast

            for obj in cast(Any, model).objects.values("pk", field):
                option, option_created = Option.objects.get_or_create(
                    object_id=obj["pk"],
                    group=group_obj,
                    value=obj["pk"],
                )
                OptionLabel.objects.get_or_create(option=option, label=obj[field] or "", lang=language)


class OptionQuerySet(models.Manager):
    """
    Prefetched "labels" for performance
    """

    def get_queryset(self):
        """
        Added a prefetch_related to the queryset
        """
        lang_codes = (n[0] for n in settings.LANGUAGES)

        label_model = OptionLabel
        annotated_fields = {f"label_{lang}": label_model.objects.filter(lang=lang, option=models.OuterRef("pk")) for lang in lang_codes}
        annotated_fields_subquery = {field: models.Subquery(query.values("label")[:1], output_field=models.CharField()) for field, query in annotated_fields.items()}
        return super().get_queryset().annotate(**annotated_fields_subquery)


class Option(UuidIdModel):
    """
    This is a key/value field representing one "option" for a FormKit property
    The translated values for this option are in the `Translatable` table
    """

    object_id = models.IntegerField(
        null=True,
        blank=True,
        help_text=("This is a reference to the primary key of the original source object (typically a PNDS ztable ID) or a user-specified ID for a new group"),
    )
    last_updated = models.DateTimeField(auto_now=True)
    group = models.ForeignKey(OptionGroup, on_delete=models.CASCADE, null=True, blank=True)
    # is_active = models.BooleanField(default=True)
    order = models.IntegerField(null=True, blank=True)

    class Meta:
        triggers = triggers.update_or_insert_group_trigger("group_id")
        constraints = [models.UniqueConstraint(fields=["group", "object_id"], name="unique_option_id")]
        ordering = (
            "group",
            "order",
        )

    value = models.CharField(max_length=1024)
    order_with_respect_to = "group"

    objects = OptionQuerySet()

    @classmethod
    def from_pydantic(
        cls,
        options: list[str | OptionDict],
        group: OptionGroup | None = None,
    ) -> Iterable["Option"]:
        """
        Yields "Options" in the database based on the input given
        """
        from formkit_ninja.services.schema_import import SchemaImportService

        yield from SchemaImportService.import_options(options, group=group)

    def __str__(self) -> str:
        # Use group_id (stored on row; OptionGroup.pk is the group name) to avoid N+1.
        if self.group_id:
            return f"{self.group_id}::{self.value}"
        return f"No group: {self.value}"


class OptionLabel(models.Model):
    option = models.ForeignKey("Option", on_delete=models.CASCADE)
    label = models.CharField(max_length=1024)
    lang = models.CharField(max_length=4, default="en", choices=(("en", "English"), ("tet", "Tetum"), ("pt", "Portugese")))

    def save(self, *args, **kwargs):
        """
        When saved, save also my "option" so that its last_updated is set
        """
        if self.option is not None:
            self.option.save()
        return super().save(*args, **kwargs)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["option", "lang"], name="unique_option_label")]

    def __str__(self) -> str:
        # Use only local fields to avoid N+1 when listing (e.g. in admin).
        return f"{self.label} ({self.lang})" if self.label else f"option={self.option_id} lang={self.lang}"


def pick_label(labels: Iterable[OptionLabel], lang: str | None) -> str:
    """
    The label in the active language ("en-us" counts as "en"), else the English one,
    else whichever comes first; empty when there are none.
    """
    labels = list(labels)
    wanted = (lang or "").split("-")[0].lower()
    for candidate in (wanted, "en"):
        for label in labels:
            if label.lang == candidate:
                return label.label
    return labels[0].label if labels else ""


class FormComponents(UuidIdModel):
    """
    A model relating "nodes" of a schema to a schema with model ordering
    """

    schema = models.ForeignKey("FormKitSchema", on_delete=models.CASCADE)
    # This is null=True so that a new FormComponent can be added from the admin inline
    node = models.ForeignKey("FormKitSchemaNode", on_delete=models.CASCADE, null=True, blank=True)
    label = models.CharField(max_length=1024, help_text="Used as a human-readable label", null=True, blank=True)
    order = models.IntegerField(null=True, blank=True)
    order_with_respect_to = "schema"

    class Meta:
        triggers = triggers.update_or_insert_group_trigger("schema_id")
        ordering = ("schema", "order")

    def __str__(self) -> str:
        # Use node_id/schema_id (stored on row) to avoid N+1 when listing FormComponents.
        return f"node={self.node_id}[{self.order}]: schema={self.schema_id}"


class NodeChildrenManager(models.Manager):
    """
    Adds aggregation and filtering for client side data
    of NodeChildren relations
    """

    def _changes_qs(self, parent_id=None):
        """
        Per-parent change rows, annotated with the one ``latest_change`` expression.

        Single source of truth on purpose. ``list-related-nodes`` published one
        expression and ``reorder_node_children`` validated its token against a
        different one, so the token a client was handed could never satisfy the
        endpoint it was for — every well-behaved reorder got a 409 (issue #68).

        ``latest_change`` is the greatest of three: the parent node's version,
        the greatest child node's version, and the version of the child list
        itself. That last one is what makes a *reorder* — which changes no node
        row, only ``NodeChildren.order`` — visible to an incremental client, and
        it is also what makes a *removal* visible, which the link rows cannot
        say for themselves (#69). All three are stamped from
        ``formkitschemanode_change_id``, so they are comparable.

        Driven by ``NodeChildrenChange`` rather than by the link rows, because a
        group whose last child is removed has no link rows left. Grouping over
        those would drop it from the response entirely, and a client that
        replaces a list it is told about — but never deletes a parent it is not
        told about — would keep the old children forever. The row outlives the
        last link and carries the group out as an empty list.

        Deleting the *group* is a different case and not one this fixes: the row
        goes with the links, so the group stops being published rather than
        being published empty. That is what happens today as well.
        """
        qs = NodeChildrenChange.objects.all()
        if parent_id is not None:
            qs = qs.filter(parent_id=parent_id)
        links = NodeChildren.objects.filter(parent=OuterRef("parent_id"))
        # ``parent`` needs no annotation here: it is this model's own primary
        # key, and it is the name the API serialises and documents (see
        # ``NodeChildrenOut``).
        return qs.annotate(
            children=ArraySubquery(links.order_by("order").values("child_id")),
            latest_change=Greatest(
                F("track_change"),
                F("parent__track_change"),
                Subquery(links.values("parent").annotate(m=Max("child__track_change")).values("m")),
            ),
        )

    def aggregate_changes_table(self, latest_change: int | None = None):
        values = self._changes_qs()
        if latest_change:
            # One term only: ``latest_change`` is a ``Greatest`` that already
            # includes the parent node's own version, so a second test against
            # that version can never match a row the first one missed.
            values = values.filter(latest_change__gt=latest_change)
        return values.order_by("latest_change").values_list("parent", "latest_change", "children", named=True)

    def latest_change(self, parent_id=None):
        """
        The optimistic-concurrency token for a parent's child list.

        This is *exactly* the ``latest_change`` that ``list-related-nodes``
        publishes for the same parent — it has to be, because that endpoint is
        the client's only source for the token it must send back. Scoped by
        ``parent_id`` so a reorder of one node does not conflict with a reorder
        of another.

        Without ``parent_id``, the greatest token across all parents. Note this
        is the published value now, not the bare ``Max(NodeChildren.track_change)``
        it used to be; the old value was on a sequence no endpoint exposed.
        """
        # ``max`` rather than ``.first()``: unscoped, this returns a row per
        # parent in no particular order, so the first is not the greatest.
        # Scoped by ``parent_id`` it yields at most one row, so the two agree.
        tokens = self._changes_qs(parent_id).values_list("latest_change", flat=True)
        return max(tokens, default=None)


class NodeChildren(models.Model):
    """
    This is an ordered m2m model representing
    the "children" of an HTML element
    """

    parent = models.ForeignKey(
        "FormKitSchemaNode",
        on_delete=models.CASCADE,
        related_name="parent",
    )
    child = models.ForeignKey("FormKitSchemaNode", on_delete=models.CASCADE)
    order = models.IntegerField(null=True, blank=True)
    track_change = models.BigIntegerField(null=True, blank=True)
    order_with_respect_to = "parent"

    class Meta:
        triggers = [
            *triggers.update_or_insert_group_trigger("parent_id"),
            # Deliberately the *node* sequence, shared with FormKitSchemaNode.
            # A link row and the nodes it joins are one change stream — a client
            # syncing "the schema" must order them against each other — and
            # values from two different sequences cannot be compared. See #68
            # and ``NodeChildrenManager._changes_qs``.
            triggers.bump_sequence_value(sequence_name=triggers.NODE_CHANGE_ID),
            # Removing a link must *raise* the parent's published version, and a
            # deleted row cannot carry one — see ``NodeChildrenChange``.
            triggers.bump_child_list_version(),
        ]
        ordering = (
            "parent_id",
            "order",
        )

    objects = NodeChildrenManager()

    def __str__(self) -> str:
        # Use parent_id/child_id (stored on row) to avoid N+1.
        return f"parent={self.parent_id} → child={self.child_id} order={self.order}"


class NodeChildrenChange(models.Model):
    """When a node's child list last changed — one row per parent that ever had one.

    The published version of a child list has to move forward when a child is
    *removed*, and the link rows cannot say so: the row that would carry the
    version is the one that has gone (#69). Inferring the version from the rows
    that survived meant deleting the newest link lowered it, so a device asking
    "what has changed since I last looked?" was never told about the removal.
    Nothing after it was lost — every version comes from one ever-increasing
    sequence, so the next change of any kind exceeds the number the device
    holds and reaches it, carrying the corrected list. The form that stays
    wrong is the one never touched again.

    Keeping the removed rows instead was tried and rejected. It made a link row
    mean something new — "a link, or the memory of one" — and every reader
    written against the old meaning had to be found and changed, including
    ``FormKitSchemaNode.children``, which joins the link table directly and
    belongs to consumers. Recording the version beside the list leaves the link
    table meaning exactly what it always meant.

    Written only by ``version_child_list`` on ``NodeChildren``; nothing in
    Python inserts or updates it. One row per parent, upserted, so it never
    grows past the number of groups and there is nothing to sweep. The value is
    drawn from the same sequence as the node and link versions, so all three are
    comparable — a client syncing "the schema" orders them against each other.
    """

    parent = models.OneToOneField(
        "FormKitSchemaNode",
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="child_list_change",
    )
    track_change = models.BigIntegerField()

    def __str__(self) -> str:
        return f"parent={self.parent_id} track_change={self.track_change}"


class NodeQS(models.QuerySet):
    def from_change(self, track_change: int = -1):
        # Ordered so a client (or a diff) always sees changes in the order they happened.
        return self.filter(track_change__gt=track_change).order_by("track_change")

    def to_response(self, ignore_errors: bool = True, options: bool = True) -> Iterable[tuple[uuid.UUID, int | None, formkit_schema.Node | str | None, bool]]:
        """
        Return a set of FormKit nodes
        """
        node: FormKitSchemaNode
        for node in self.all():
            try:
                if node.is_active:
                    yield node.id, node.track_change, node.get_node(recursive=False, options=options), node.protected
                else:
                    yield node.id, node.track_change, None, node.protected
            except Exception as E:
                if not ignore_errors:
                    raise
                warnings.warn(f"An unparseable FormKit node was hit at {node.pk}")
                warnings.warn(f"{E}")


def _coerce_node_numeric(attr: str, val):
    """Coerce a promoted CharField value (min/max/step) to the numeric form the
    node JSON should carry, matching get_node_values(). min/max -> int when
    integer-valued; step -> int when integer-valued, else the original string.
    Non-numeric attrs and unparseable values are returned unchanged."""
    if attr in ("min", "max"):
        try:
            return int(val)
        except (TypeError, ValueError):
            return val
    if attr == "step":
        try:
            f = float(val)
            return int(f) if f.is_integer() else val
        except (TypeError, ValueError):
            return val
    return val


# Identifier schemes a geographic input's values may speak. `pnds` is what
# current submissions actually contain (PNDS zTable IDs, e.g. a zSuco PK).
# `estrada` is the timor-locations pre-INTL pcode space, used mainly as the
# crosswalk pivot. `intl2024` is the new timor-gis string-pcode scheme.
CODE_SCHEME_CHOICES = (
    ("pnds", "PNDS (zTable IDs — current)"),
    ("estrada", "Estrada (timor-locations pre-INTL pcodes)"),
    ("intl2024", "intl2024 (INTL string pcodes)"),
)


@pghistory.track()
@pgtrigger.register(
    pgtrigger.Protect(
        # If the node is protected, delete is not allowed
        name="protect_node_deletes_and_updates",
        operation=pgtrigger.Delete,
        condition=pgtrigger.Q(old__protected=True),
    ),
    pgtrigger.Protect(
        # If both new and old values are "protected", updates are not allowed
        name="protect_node_updates",
        operation=pgtrigger.Update,
        condition=pgtrigger.Q(old__protected=True) & pgtrigger.Q(new__protected=True),
    ),
    pgtrigger.SoftDelete(name="soft_delete", field="is_active"),
    triggers.bump_sequence_value("track_change", triggers.NODE_CHANGE_ID),
)
class FormKitSchemaNode(UuidIdModel):
    """
    This represents a single "Node" in a FormKit schema.
    There are several different types of node which may be defined:
    FormKitSchemaDOMNode
    | FormKitSchemaComponent
    | FormKitSchemaTextNode
    | FormKitSchemaCondition
    | FormKitSchemaFormKit
    """

    objects = NodeQS.as_manager()

    NODE_TYPE_CHOICES = (
        ("$cmp", "Component"),  # Not yet implemented
        ("text", "Text"),
        ("condition", "Condition"),  # Not yet implemented
        ("$formkit", "FormKit"),
        ("$el", "Element"),
        ("raw", "Raw JSON"),  # Not yet implemented
    )
    FORMKIT_CHOICES = [(t, t) for t in get_args(formkit_schema.FORMKIT_TYPE)]

    ELEMENT_TYPE_CHOICES = [("p", "p"), ("h1", "h1"), ("h2", "h2"), ("span", "span")]
    node_type = models.CharField(max_length=256, choices=NODE_TYPE_CHOICES, blank=True, help_text="")
    description = models.CharField(
        max_length=4000,
        null=True,
        blank=True,
        help_text="Decribe the type of data / reason for this component",
    )
    label = models.CharField(max_length=1024, help_text="Used as a human-readable label", null=True, blank=True)
    option_group = models.ForeignKey(OptionGroup, null=True, blank=True, on_delete=models.PROTECT)
    code_scheme = models.CharField(
        max_length=32,
        null=True,
        blank=True,
        choices=CODE_SCHEME_CHOICES,
        help_text=(
            "Metadata tag for the geographic pcode scheme this input emits "
            "(e.g. Suco/Postu/Munisipiu values). Read by downstream consumers "
            "such as partisipa-import; formkit-ninja does not validate or "
            "translate the values themselves."
        ),
    )
    children = models.ManyToManyField("self", through=NodeChildren, symmetrical=False, blank=True)
    is_active = models.BooleanField(default=True)
    protected = models.BooleanField(default=False)

    node = models.JSONField(
        null=True,
        blank=True,
        help_text="A JSON representation of select parts of the FormKit schema",
    )

    additional_props = models.JSONField(
        null=True,
        blank=True,
        help_text="User space for additional, less used props",
    )
    icon = models.CharField(max_length=256, null=True, blank=True)
    title = models.CharField(max_length=1024, null=True, blank=True)
    readonly = models.BooleanField(default=False)
    sections_schema = models.JSONField(null=True, blank=True, help_text="Schema for the sections")
    min = models.CharField(max_length=256, null=True, blank=True)
    max = models.CharField(max_length=256, null=True, blank=True)
    step = models.CharField(max_length=256, null=True, blank=True)
    add_label = models.CharField(max_length=1024, null=True, blank=True)
    up_control = models.BooleanField(default=True)
    down_control = models.BooleanField(default=True)

    # Code Generation Source of Truth
    django_field_type = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text="The Django Model Field class to use (e.g., 'CharField', 'IntegerField', 'ForeignKey'). Providing this makes this field the primary source of truth for code generation.",
    )
    django_field_args = models.JSONField(
        default=dict,
        blank=True,
        help_text="Arguments passed to the Django field as a JSON dictionary. "
        "Example: {'null': true, 'blank': true, 'max_length': 255}. "
        "For ForeignKeys, include the model name: {'to': 'auth.User', 'on_delete': 'models.CASCADE'}.",
    )
    django_field_positional_args = models.JSONField(
        default=list,
        blank=True,
        help_text="Positional arguments passed to the Django field as a JSON list. Example: ['auth.User'].",
    )
    pydantic_field_type = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text="The Python/Pydantic type for this field (e.g., 'str', 'int', 'Decimal', 'UUID', 'date').",
    )
    extra_imports = models.JSONField(
        default=list,
        blank=True,
        help_text="A list of additional Python import statements required by this field. Example: ['from decimal import Decimal', 'from django.core.validators import MinValueValidator'].",
    )
    validators = models.JSONField(
        default=list,
        blank=True,
        help_text="A list of Django/Pydantic validator strings to be applied to this field. Example: ['MinValueValidator(0)', 'validate_v_date'].",
    )
    list_filter = models.BooleanField(
        default=False,
        help_text="Include this field in generated ModelAdmin.list_filter.",
    )

    text_content = models.TextField(null=True, blank=True, help_text="Content for a text element, for children of an $el type component")
    track_change = models.BigIntegerField(null=True, blank=True)

    visible_when = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "Show this node only while every condition holds: a list of "
            '{"field", "operator", "value"} objects, where operator is '
            '"answered", "equals" or "not_equals". Compiled to the FormKit '
            '"if" expression on output; a literal "if" in the node JSON wins.'
        ),
    )
    text_keys = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "Translation keys for this node's words, as data: "
            '{"label": {"key", "context"?}, "placeholder", "help", "messages": {"<rule>": {...}}}. '
            "Compiled to $gettext / $pgettext strings on output and resolved by the client's catalogs; "
            "a literal value already in the node JSON wins per prop."
        ),
    )

    date_constraints = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "Limit a datepicker to the dates between two other date fields: "
            '{"min_field", "max_field"}, each the name of a field or null. Compiled to the FormKit '
            '"_minDateSource", "_maxDateSource" and "disabledDays" props on output; a literal prop in the node JSON wins.'
        ),
    )

    calculation = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "The client-side formula that recomputes other fields when this one changes, as data: "
            '{"formula": "<name>"}. Compiled to the FormKit "onChange" string "$formula.<name>" on output; '
            'a literal "onChange" in the node JSON wins.'
        ),
    )

    option_source = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "Where this node's options come from at render time, as data: an "
            '{"kind": "ida" | "locations" | "named", ...} object. Compiled to the '
            'FormKit "options" expression on output; a literal "options" in the node '
            "JSON wins. Mutually exclusive with option_group."
        ),
    )

    @property
    def formkit(self):
        return self.node.get("$formkit") if isinstance(self.node, dict) else None

    @property
    def name(self):
        return self.node.get("name") if isinstance(self.node, dict) else None

    def __str__(self):
        return f"Node: {self.label}" if self.label else f"{self.node_type} {self.id}"

    def save(self, *args, **kwargs):
        """
        On save validate the 'node' field matches the 'FormKitNode'
        """
        # rename `formkit` to `$formkit`
        if isinstance(self.node, dict) and "formkit" in self.node:
            self.node.update({"$formkit": self.node.pop("formkit")})
        # We're also going to verify that the 'key' is a valid identifier
        # Keep in mind that the `key` may be used as part of a model so
        # should be valid Django fieldname too
        if isinstance(self.node, dict) and self.node_type in ("$formkit", "$el"):
            if key := self.node.get("name"):
                check_valid_django_id(key)

        if self.visible_when is not None:
            conditions.validate_visible_when(self.visible_when)
        if self.text_keys is not None:
            text_keys_module.validate_text_keys(self.text_keys)
        if self.date_constraints is not None:
            validate_date_constraints(self.date_constraints)

        if self.calculation is not None:
            calculations.validate_calculation(self.calculation)

        if self.option_source is not None:
            option_sources.validate_option_source(self.option_source)
            if self.option_group_id is not None:
                raise ValueError("option_source and option_group are mutually exclusive")

        self.sync_promoted_props()

        # Resolve code generation defaults if not set
        self.resolve_code_generation_defaults()

        return super().save(*args, **kwargs)

    def sync_promoted_props(self) -> None:
        """
        Reconcile the promoted columns (icon, min, addLabel, ...) with the node JSON
        and ``additional_props``, as ``save()`` does just before writing.

        Split out of ``save()`` so an edit can be previewed on an unsaved copy and
        compared with what is stored (see ``formkit_ninja.schema_edits``).
        """
        # rename `formkit` to `$formkit`
        if isinstance(self.node, dict) and "formkit" in self.node:
            self.node.update({"$formkit": self.node.pop("formkit")})

        # Auto-promote common props from both 'additional_props' and 'node'
        for source in (self.additional_props, self.node):
            if not isinstance(source, dict):
                continue
            for field in (
                "icon",
                "title",
                "code_scheme",
                "readonly",
                "sectionsSchema",
                "min",
                "max",
                "step",
                "addLabel",
                "upControl",
                "downControl",
            ):
                if field in source:
                    if field == "sectionsSchema":
                        target_field = "sections_schema"
                    elif field == "addLabel":
                        target_field = "add_label"
                    elif field == "upControl":
                        target_field = "up_control"
                    elif field == "downControl":
                        target_field = "down_control"
                    else:
                        target_field = field

                    val = source.get(field)
                    if field in ("min", "max", "step") and val is not None:
                        val = str(val)
                    setattr(self, target_field, val)

        # Sync promoted columns back into node so stored JSON stays in sync when
        # admin edits model fields (e.g. add_label, up_control) rather than node.
        # Only write non-default values (or when key already in node) to avoid
        # adding keys that weren't in the original schema (round-trip fidelity).
        if isinstance(self.node, dict):
            _promoted_to_node = (
                ("icon", "icon", None),
                ("title", "title", None),
                ("readonly", "readonly", False),
                ("sections_schema", "sectionsSchema", None),
                ("min", "min", None),
                ("max", "max", None),
                ("step", "step", None),
                ("add_label", "addLabel", None),
                ("up_control", "upControl", True),
                ("down_control", "downControl", True),
            )
            for attr, key, default in _promoted_to_node:
                val = getattr(self, attr, None)
                already_in_node = key in self.node
                if isinstance(val, bool):
                    if already_in_node or val != default:
                        self.node[key] = val
                    elif key in self.node:
                        self.node.pop(key, None)
                elif val not in (None, ""):
                    self.node[key] = _coerce_node_numeric(attr, val)
                elif already_in_node:
                    self.node.pop(key, None)

        if isinstance(self.additional_props, dict) and isinstance(self.node, dict):
            self.additional_props = strip_stale_recognised_props(self.additional_props, self.node)

    def resolve_code_generation_defaults(self, force=False):
        """
        Populate code generation fields from CodeGenerationConfig and settings
        if they are not already set.
        """
        # We need a node structure to match against
        node = self.get_node(recursive=False)
        if isinstance(node, str):
            # Text nodes don't typically generate fields themselves
            return

        from formkit_ninja.parser.database_node_path import DatabaseNodePath

        # Create a transient DatabaseNodePath to leverage its resolution logic
        path = DatabaseNodePath(node)

        if force or not self.django_field_type:
            self.django_field_type = path.to_django_type()

        if force or not self.django_field_args or not self.django_field_positional_args:
            # We want the dict/list, not the string
            # DatabaseNodePath uses _get_config and _get_from_settings
            config = path._get_config()
            if config:
                if force or not self.django_field_args:
                    self.django_field_args = config.django_args
                if force or not self.django_field_positional_args:
                    self.django_field_positional_args = config.django_positional_args
            else:
                if force or not self.django_field_args:
                    settings_args = path._get_from_settings("django_args")
                    if isinstance(settings_args, dict):
                        self.django_field_args = settings_args
                if force or not self.django_field_positional_args:
                    settings_pos_args = path._get_from_settings("django_positional_args")
                    if isinstance(settings_pos_args, list):
                        self.django_field_positional_args = settings_pos_args

        if force or not self.pydantic_field_type:
            self.pydantic_field_type = path.to_pydantic_type()

        if force or not self.extra_imports:
            self.extra_imports = path.get_extra_imports()

        if force or not self.validators:
            self.validators = path.get_validators()

    @property
    def node_options(self) -> str | list[dict] | None:
        """
        Because "options" are translated and
        separately stored, this step is necessary to
        reinstate them
        """
        if self.node and (opts := self.node.get("options")):
            return opts

        if not self.option_group:
            return None
        options = self.option_group.option_set.all().prefetch_related("optionlabel_set")
        # TODO: This is horribly slow
        lang = translation.get_language()
        return [
            {
                "value": option.value,
                "label": pick_label(option.optionlabel_set.all(), lang),
            }
            for option in options
        ]

    def get_node_values(
        self,
        recursive: bool = True,
        options: bool = True,
        compile_structured: bool = True,
        drop_empty: bool = True,
        held_by_literal: list[str] | None = None,
    ) -> str | dict:
        """
        Reify a 'dict' instance suitable for creating
        a FormKit Schema node from

        With ``compile_structured=False`` the five structured fields (#124) are
        left out of the result, so it holds only the node's own props, literals
        included. ``formkit_ninja.structured_schema`` serves that alongside the
        fields themselves. ``drop_empty=False`` keeps props whose value is ``""``.

        ``held_by_literal``, if given, is filled with the name of each structured
        field whose output a literal prop decides instead, as FormKit would get it.
        """
        # Text element
        if not self.node:
            if self.text_content:
                return self.text_content
            return {}
        values = {**self.node}

        # Options may come from a string in the node, or
        # may come from an m2m
        # A truthy literal "options" is what node_options returns first, so it holds an option_source.
        if held_by_literal is not None and options and self.option_source is not None and self.node.get("options"):
            held_by_literal.append("option_source")
        if options and self.node_options:
            values["options"] = self.node_options
        elif options and self.option_source is not None:
            if compile_structured:
                values["options"] = option_sources.to_options_expression(option_sources.validate_option_source(self.option_source))
        if recursive:
            children = [c.get_node_values(compile_structured=compile_structured) for c in self.children.order_by("nodechildren__order")]
            if children:
                values["children"] = children
        if self.icon:
            values["icon"] = self.icon
        if self.title:
            values["title"] = self.title
        if self.code_scheme:
            values["code_scheme"] = self.code_scheme
        if self.readonly:
            values["readonly"] = self.readonly
        if self.sections_schema:
            values["sectionsSchema"] = self.sections_schema
        if self.min:
            try:
                values["min"] = int(self.min)
            except ValueError:
                values["min"] = self.min
        if self.max:
            try:
                values["max"] = int(self.max)
            except ValueError:
                values["max"] = self.max
        if self.step:
            try:
                val = float(self.step)
                if val.is_integer():
                    values["step"] = int(val)
                else:
                    values["step"] = str(val)  # Keep as string if float to avoid precision issues
                    values["step"] = self.step
            except ValueError:
                values["step"] = self.step
        if self.add_label:
            values["addLabel"] = self.add_label
        if not self.up_control:  # Only write if false? Or always? Defaults are True.
            values["upControl"] = self.up_control
        if not self.down_control:
            values["downControl"] = self.down_control

        # Code Generation fields
        if self.django_field_type:
            values["django_field_type"] = self.django_field_type
        if self.django_field_args:
            values["django_field_args"] = self.django_field_args
        if self.django_field_positional_args:
            values["django_field_positional_args"] = self.django_field_positional_args
        if self.pydantic_field_type:
            values["pydantic_field_type"] = self.pydantic_field_type
        if self.extra_imports:
            values["extra_imports"] = self.extra_imports
        if self.validators:
            values["validators"] = self.validators
        if self.list_filter:
            values["list_filter"] = self.list_filter

        # Merge additional_props under recognised node keys (do not override node/columns)
        values.pop("additional_props", None)
        if self.additional_props and len(self.additional_props) > 0:
            values = merge_additional_props_under(values, self.additional_props)

        if compile_structured or held_by_literal is not None:
            compiled = self._compile_structured(dict(values), held_by_literal)
            if compile_structured:
                values = compiled

        if self.node_type == "$el" and not values.get("$el"):
            values["$el"] = "span"
        elif self.node_type == "$formkit" and not values.get("$formkit"):
            values["$formkit"] = "text"

        if not drop_empty:
            return values
        return {k: v for k, v in values.items() if v != ""}

    def _compile_structured(self, values: dict, held_by_literal: list[str] | None = None) -> dict:
        """
        Add the FormKit output of each structured field (#124), unless a literal already holds that prop.

        Each field a literal holds, for at least one of its props, is added to ``held_by_literal``.
        """
        held: list[str] = []
        if self.visible_when:
            if "if" in values:
                held.append("visible_when")
            else:
                values["if"] = conditions.to_if_expression(conditions.validate_visible_when(self.visible_when))

        if self.text_keys:
            keys = text_keys_module.validate_text_keys(self.text_keys)
            for prop in ("label", "placeholder", "help"):
                if (key := getattr(keys, prop)) is not None:
                    if prop in values:
                        held.append("text_keys")
                    else:
                        values[prop] = text_keys_module.to_gettext_call(key)
            if keys.messages:
                if "validation-messages" in values:
                    held.append("text_keys")
                else:
                    values["validation-messages"] = {rule: text_keys_module.to_gettext_call(k) for rule, k in keys.messages.items()}
        if self.date_constraints:
            for key, prop in to_props(validate_date_constraints(self.date_constraints)).items():
                if key in values:
                    held.append("date_constraints")
                else:
                    values[key] = prop

        if self.calculation:
            if "onChange" in values:
                held.append("calculation")
            else:
                values["onChange"] = calculations.to_on_change(calculations.validate_calculation(self.calculation))
        if held_by_literal is not None:
            held_by_literal.extend(dict.fromkeys(held))
        return values

    def get_ancestors(self) -> list["FormKitSchemaNode"]:
        """
        Return a list of ancestor nodes by following the nodechildren_set relationship upwards.
        Follows the first parent found for each node.
        """
        ancestors: list[FormKitSchemaNode] = []
        current = self
        while True:
            # nodechildren_set contains objects where current is the child
            nc = current.nodechildren_set.first()
            if not nc:
                break
            current = nc.parent
            if current in ancestors:  # Avoid infinite cycles
                break
            ancestors.insert(0, current)
            if len(ancestors) > 20:  # Safety limit
                break
        return ancestors

    def get_root(self) -> "FormKitSchemaNode":
        """
        Return the top of this node's tree: the first ancestor from ``get_ancestors``,
        or this node itself when it has no parent.
        """
        ancestors = self.get_ancestors()
        return ancestors[0] if ancestors else self

    def get_node_path(self, recursive=True) -> list[formkit_schema.Node | str]:
        """
        Return a list of Pydantic nodes representing the path from the root to this node.
        """
        ancestors = self.get_ancestors()
        return [a.get_node(recursive=False) for a in ancestors] + [self.get_node(recursive=recursive)]  # type: ignore[return-value]

    def get_node(self, recursive=False, options=False, **kwargs) -> formkit_schema.Node | str:
        """
        Return a "decorated" node instance
        with restored options and translated fields
        """
        if self.text_content or self.node_type == "text":
            return self.text_content or ""
        if self.node == {} or self.node is None:
            if self.node_type == "$el":
                node_content_dict: dict[str, Any] = {"$el": "span"}
            elif self.node_type == "$formkit":
                node_content_dict = {"$formkit": "text"}
            else:
                node_content_dict = {}
        else:
            node_content_dict = self.get_node_values(**kwargs, recursive=recursive, options=options)  # type: ignore[assignment]

        formkit_node = formkit_schema.FormKitNode.parse_obj(node_content_dict, recursive=recursive)
        return formkit_node.root

    @classmethod
    def from_pydantic(  # noqa: C901
        cls, input_models: formkit_schema.FormKitSchemaProps | Iterable[formkit_schema.FormKitSchemaProps]
    ) -> Iterable["FormKitSchemaNode"]:
        if isinstance(input_models, str):
            yield cls.objects.create(node_type="text", label=input_models, text_content=input_models)

        elif isinstance(input_models, Iterable) and not isinstance(input_models, formkit_schema.FormKitSchemaProps):
            for n in input_models:
                yield from cls.from_pydantic(n)

        elif isinstance(input_models, formkit_schema.FormKitSchemaProps):
            input_model = input_models
            instance = cls()
            log(f"[green]Creating {instance}")
            for label_field in ("name", "id", "key", "label"):
                if label := getattr(input_model, label_field, None):
                    instance.label = label
                    break

            # Node types
            if props := getattr(input_model, "additional_props", None):
                instance.additional_props = props

            if (icon := getattr(input_model, "icon", None)) is not None:
                instance.icon = icon
            if (title := getattr(input_model, "title", None)) is not None:
                instance.title = title
            if (code_scheme := getattr(input_model, "code_scheme", None)) is not None:
                instance.code_scheme = code_scheme
            if (readonly := getattr(input_model, "readonly", None)) is not None:
                instance.readonly = readonly
            if (sections_schema := getattr(input_model, "sectionsSchema", None)) is not None:
                instance.sections_schema = sections_schema
            if (min_val := getattr(input_model, "min", None)) is not None:
                instance.min = str(min_val)
            if (max_val := getattr(input_model, "max", None)) is not None:
                instance.max = str(max_val)
            if (step := getattr(input_model, "step", None)) is not None:
                instance.step = str(step)
            if (add_label := getattr(input_model, "addLabel", None)) is not None:
                instance.add_label = add_label
            if (up_control := getattr(input_model, "upControl", None)) is not None:
                instance.up_control = up_control
            if (down_control := getattr(input_model, "downControl", None)) is not None:
                instance.down_control = down_control

            # Code Generation Fields
            if (django_field_type := getattr(input_model, "django_field_type", None)) is not None:
                instance.django_field_type = django_field_type
            if (django_field_args := getattr(input_model, "django_field_args", None)) is not None:
                instance.django_field_args = django_field_args
            if (django_field_positional_args := getattr(input_model, "django_field_positional_args", None)) is not None:
                instance.django_field_positional_args = django_field_positional_args
            if (pydantic_field_type := getattr(input_model, "pydantic_field_type", None)) is not None:
                instance.pydantic_field_type = pydantic_field_type
            if (extra_imports := getattr(input_model, "extra_imports", None)) is not None:
                instance.extra_imports = extra_imports
            if (validators := getattr(input_model, "validators", None)) is not None:
                instance.validators = validators
            if (list_filter := getattr(input_model, "list_filter", None)) is not None:
                instance.list_filter = list_filter

            # Fields that are valid Pydantic fields but not promoted to columns must be saved in additional_props
            # otherwise they are lost.
            extra_fields = [
                "max",
                "rows",
                "cols",
                "prefixIcon",
                "classes",
                "value",
                "suffixIcon",
                "validationRules",
                "maxLength",
                "itemClass",
                "itemsClass",
                "_minDateSource",
                "_maxDateSource",
                "disabledDays",
            ]
            # Ensure additional_props is a dict
            if instance.additional_props is None:
                instance.additional_props = {}
            elif not isinstance(instance.additional_props, dict):
                # Should not happen but safety first
                instance.additional_props = {}

            for field in extra_fields:
                if (val := getattr(input_model, field, None)) is not None:
                    # 'max' is now a model field, so don't put it in additional_props
                    if field == "max":
                        continue
                    instance.additional_props[field] = val

            try:
                node_type = getattr(input_model, "node_type")
            except Exception as E:
                raise E
            if node_type == "condition":
                instance.node_type = "condition"
            elif node_type == "formkit":
                instance.node_type = "$formkit"
            elif node_type == "element":
                instance.node_type = "$el"
            elif node_type == "component":
                instance.node_type = "$cmp"

            log(f"[green]Yielding: {instance}")

            # Must save the instance before  adding "options" or "children"
            instance.node = input_model.model_dump(
                exclude={
                    "options",
                    "children",
                    "additional_props",
                    "node_type",
                    "list_filter",
                },
                exclude_none=True,
                exclude_unset=True,
            )
            # Where an alias is used ("el", ) restore it to the expected value
            # of a FormKit schema node
            for pydantic_key, db_key in (("el", "$el"), ("formkit", "$formkit")):
                if db_value := instance.node.pop(pydantic_key, None):
                    instance.node[db_key] = db_value

            instance.save()
            # Add the "options" if it is a 'text' type getter
            options: formkit_schema.OptionsType = getattr(input_model, "options", None)

            if isinstance(options, str):
                # Maintain this as it is probably a `$get...` options call
                # to a Javascript function
                instance.node["options"] = options
                instance.save()

            elif isinstance(options, Iterable):
                # Create a new "group" to assign these options to
                # Here we use a random UUID as the group name
                instance.option_group = OptionGroup.objects.create(group=f"Auto generated group for {str(instance)} {uuid.uuid4().hex[0:8]}")
                for option in Option.from_pydantic(options, group=instance.option_group):  # type: ignore[arg-type]
                    pass
                instance.save()

            for c_n in getattr(input_model, "children", []) or []:
                child_node = next(iter(cls.from_pydantic(c_n)))
                console.log(f"    {child_node}")
                instance.children.add(child_node)

            yield instance

        else:
            raise TypeError(f"Expected FormKitNode or Iterable[FormKitNode], got {type(input_models)}")

    def to_pydantic(self, recursive=False, options=False, **kwargs):
        if self.text_content:
            return self.text_content
        return formkit_schema.FormKitNode.parse_obj(self.get_node_values(recursive=recursive, options=options, **kwargs))


class SchemaManager(models.Manager):
    """
    Provides prefetching which we'll almost always want to have
    """

    def get_queryset(self):
        return super().get_queryset().prefetch_related("nodes", "nodes__children")


class FormKitSchema(UuidIdModel):
    """
    This represents a "FormKitSchema" which is an heterogenous
    collection of items.
    """

    label = models.CharField(
        max_length=1024,
        null=True,
        blank=True,
        help_text="Used as a human-readable label",
        unique=True,
        default=uuid.uuid4,
    )
    nodes = models.ManyToManyField(FormKitSchemaNode, through=FormComponents)
    objects = SchemaManager()

    def get_schema_values(self, recursive=False, options=False, **kwargs):
        """
        Return a list of "node" dicts
        """
        nodes: Iterable[FormKitSchemaNode] = self.nodes.order_by("formcomponents__order")
        for node in nodes:
            yield node.get_node_values(recursive=recursive, options=options, **kwargs)

    def to_pydantic(self):
        values = list(self.get_schema_values())
        return formkit_schema.FormKitSchema.parse_obj(values)

    def __str__(self) -> str:
        return self.label or short_uuid(self.id)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)

    @classmethod
    def from_pydantic(cls, input_model: formkit_schema.FormKitSchema, label: str | None = None) -> "FormKitSchema":
        """
        Converts a given Pydantic representation of a Schema
        to Django database fields
        """
        from formkit_ninja.services.schema_import import SchemaImportService

        return SchemaImportService.import_schema(input_model, label=label)

    @classmethod
    def from_json(cls, input_file: dict):
        """
        Converts a given JSON string to a suitable
        Django representation
        """
        schema_instance = formkit_schema.FormKitSchema.parse_obj(input_file)
        return cls.from_pydantic(schema_instance)


class SchemaLabel(models.Model):
    """
    This intended to hold translations of Partisipa schema definitions.
    The title.
    """

    schema = models.ForeignKey("FormKitSchema", on_delete=models.CASCADE)
    label = models.CharField(max_length=1024)
    lang = models.CharField(max_length=4, default="en", choices=(("en", "English"), ("tet", "Tetum"), ("pt", "Portugese")))

    def __str__(self) -> str:
        return f"{self.label} ({self.lang})" if self.label else f"schema={self.schema_id} lang={self.lang}"


class SchemaDescription(models.Model):
    """
    This intended to hold translations of Partisipa schema definitions.
    The description.
    """

    schema = models.ForeignKey("FormKitSchema", on_delete=models.CASCADE)
    label = models.CharField(max_length=1024)
    lang = models.CharField(max_length=4, default="en", choices=(("en", "English"), ("tet", "Tetum"), ("pt", "Portugese")))

    def __str__(self) -> str:
        return f"{self.label} ({self.lang})" if self.label else f"schema={self.schema_id} lang={self.lang}"


class SchemaVersion(models.Model):
    """
    One version of one form, minted by a migration or a design save (#108, Shared ADR-0006).

    A form's version counts 1, 2, 3 and says which reading of the form an
    answer was given against. A form with no row here is at version 1; each
    row is the next number, written by :class:`~formkit_ninja.schema_version.MintSchemaVersion`
    in a migration or by :func:`~formkit_ninja.schema_version.mint_schema_version` when an
    application saves a form's design. ``migration`` says which: a migration's name, or
    ``"<reason> (by <who>)"``. Nothing else writes here: the admin is read-only and there is no API.

    ``form_type`` is the exact string on ``Submission.form_type`` and on
    content events, not the stream slug: two forms can share a schema stream
    and still count separately.
    """

    form_type = models.CharField(max_length=128, help_text="The form this version belongs to, spelled as on Submission.form_type")
    version = models.PositiveIntegerField(help_text="2 for the first mint; a form never minted is at 1")
    migration = models.CharField(max_length=255, help_text="The migration that minted this version")
    minted_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["form_type", "version"]
        constraints = [
            models.UniqueConstraint(fields=["form_type", "version"], name="schemaversion_one_row_per_version"),
            # Version 1 is implicit — "never minted" — so no row may claim it.
            models.CheckConstraint(condition=Q(version__gte=2), name="schemaversion_minted_from_2"),
        ]

    def __str__(self) -> str:
        return f"{self.form_type} v{self.version}"


# Import submission models to register them with the app
