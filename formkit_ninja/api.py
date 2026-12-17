import copy
import json
import logging
import re
from functools import cached_property
from http import HTTPStatus
from typing import Any, Literal, Sequence, cast
from uuid import UUID, uuid4

from django.contrib.auth import get_user
from django.db import transaction
from django.db.models import F
from django.db.models.aggregates import Max
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.cache import add_never_cache_headers
from ninja import Field, ModelSchema, Router, Schema, Status
from pydantic import BaseModel, ConfigDict, field_validator

from formkit_ninja import calculations, conditions, form_read, formkit_schema, models, option_sources, structured_schema
from formkit_ninja import text_keys as text_keys_module
from formkit_ninja.date_constraints import DateConstraints
from formkit_ninja.notifications import get_default_notifier
from formkit_ninja.schema_edits import (
    EditClass,
    get_schema_edit_policy,
    holds_answers,
    meaning_keys,
    node_edit_snapshot,
    refusal_message,
    schema_edit_allowed,
)
from formkit_ninja.schema_props import merge_additional_props_under, strip_stale_recognised_props

logger = logging.getLogger(__name__)

notifier = get_default_notifier()


def sentry_message(message: str) -> None:
    notifier.notify(message)


router = Router(tags=["FormKit"])


def formkit_auth(request: HttpRequest):
    """
    Custom authentication function that checks if user is authenticated.
    Permissions are checked in the endpoint itself to return proper 403 status.
    """
    user = get_user(request)
    if not user or not user.is_authenticated:
        return None
    return user


class FormKitSchemaIn(ModelSchema):
    class Meta:
        model = models.FormKitSchema
        fields = "__all__"


class SchemaLabel(ModelSchema):
    class Meta:
        model = models.SchemaLabel
        fields = ("lang", "label")


class SchemaDescription(ModelSchema):
    class Meta:
        # SchemaDescription, not SchemaLabel. The two models declare identical
        # fields, so pointing this at the wrong one produced correct output and a
        # correct OpenAPI document purely by coincidence — until either gained a
        # field.
        model = models.SchemaDescription
        fields = ("lang", "label")


class FormKitSchemaListOut(ModelSchema):
    schemalabel_set: list[SchemaLabel]
    schemadescription_set: list[SchemaDescription]

    class Meta:
        model = models.FormKitSchema
        fields = ("id", "label")


class FormComponentsOut(ModelSchema):
    node_id: UUID
    schema_id: UUID

    class Meta:
        model = models.FormComponents
        fields = ("label",)


class NodeChildrenOut(Schema):
    """
    The children of one node, in order.

    Declared as a plain ``Schema``, not a ``ModelSchema``: django-ninja's
    ``ModelSchema`` names a FK field after the model attribute (``parent``) but
    gives it the attname as an alias (``parent_id``). Pydantic then serialises
    ``parent`` while the generated OpenAPI document (which is built with
    ``by_alias=True``) documents ``parent_id`` — the wire contract and the
    published schema disagree, and any endpoint that sets ``by_alias=True``
    serialises a third way. See partisipa-import#2606.

    ``parent`` is the field name here and in the emitted OpenAPI document, with
    no alias, so all three agree.
    """

    parent: UUID
    #: Required, with no default on purpose. The route serialises with
    #: ``exclude_defaults``, so a default of ``[]`` would drop the key from the
    #: response for exactly the group that has none left — and a client that
    #: replaces the lists it is handed, but never touches a list it hears
    #: nothing about, would keep showing the deleted field (#69).
    children: list[UUID]
    latest_change: int | None = None


class NodeChildrenIn(Schema):
    # UUIDS of the children in the new order
    children: list[UUID] = []
    # latest_change is used to validate that the client is working with the most up to date version of the children
    latest_change: int | None = None
    # The parent_id is used to identify which node's children are being reordered
    parent_id: UUID


class NodeReturnType(BaseModel):
    key: UUID
    last_updated: int
    node: formkit_schema.Node
    protected: bool


class NodeInactiveType(BaseModel):
    key: UUID
    last_updated: int
    is_active: bool = False
    protected: bool


class NodeStringType(NodeReturnType):
    """
    str | formkit_schema.FormKitNode causes openapi generator to fail
    """

    node: str  # type: ignore[assignment]


NodeQSResponse = Sequence[NodeStringType | NodeReturnType | NodeInactiveType]


def node_queryset_response(qs: models.NodeQS) -> NodeQSResponse:
    responses = []
    n: NodeStringType | NodeInactiveType | NodeReturnType
    for key, last_updated, node_val, protected in qs.to_response(ignore_errors=False):
        if last_updated is None:
            last_updated = -1
        if isinstance(node_val, str):
            n = NodeStringType(key=key, last_updated=last_updated, protected=protected, node=node_val)
        elif node_val is None:
            n = NodeInactiveType(key=key, last_updated=last_updated, protected=protected, is_active=False)
        else:
            n = NodeReturnType(key=key, last_updated=last_updated, protected=protected, node=node_val)  # type: ignore[arg-type]
        responses.append(n)
    return responses


class Option(ModelSchema):
    # Annotation of `group__group`. `Option.group` is nullable, so this is too:
    # with `exclude_none=True` the key is simply omitted for a group-less option.
    group_name: str | None = None
    value: str
    # Filled by an annotation driven by ``settings.LANGUAGES``, so a deployment
    # declaring a different set leaves some of these absent entirely. They need
    # defaults to be *optional*: `str | None` alone is a required field whose
    # value may be null, which 500'd the whole endpoint. With the route's
    # ``exclude_none=True`` an undeclared language is simply omitted.
    label_tet: str | None = None
    label_en: str | None = None
    label_pt: str | None = None
    # This is an optional field used to indicate the last update
    # It's linked to a Django pg trigger instance in Partisipa
    change_id: int | None = None

    class Meta:
        model = models.Option
        fields = ("value",)


@router.get("list-schemas", response=list[FormKitSchemaListOut])
def get_list_schemas(request):
    return models.FormKitSchema.objects.all()


@router.get("list-nodes", response=NodeQSResponse, by_alias=True, exclude_none=True)
def get_formkit_nodes(request: HttpRequest, response: HttpResponse, latest_change: int | None = -1):
    """
    Get all of the FormKit nodes in the database
    """
    objects: models.NodeQS = cast(models.NodeQS, models.FormKitSchemaNode.objects)
    nodes = objects.from_change(latest_change or -1)
    lc = nodes.aggregate(_=Max("track_change"))["_"]
    response["latest_change"] = lc if lc is not None else (latest_change or -1)
    add_never_cache_headers(response)
    return node_queryset_response(nodes)


@router.get(
    "list-related-nodes",
    response=list[NodeChildrenOut],
    exclude_defaults=True,
    exclude_none=True,
)
def get_related_nodes(request, response: HttpResponse, latest_change: int | None = -1):
    """
    Get all of the FormKit node relationships in the database
    """
    add_never_cache_headers(response)
    objects: models.NodeChildrenManager = models.NodeChildren.objects
    return objects.aggregate_changes_table(latest_change=latest_change)


@router.get(
    "list-components",
    response=list[FormComponentsOut],
    exclude_defaults=True,
    exclude_none=True,
    by_alias=True,
)
def get_components(request):
    values = models.FormComponents.objects.all()
    return values


def form_or_404(ref: str) -> form_read.Form:
    try:
        return form_read.find_form(ref)
    except form_read.FormNotFound:
        raise Http404(f"No form {ref!r}") from None


def formkit_schema_of(form: form_read.Form) -> formkit_schema.FormKitSchema:
    return formkit_schema.FormKitSchema.parse_obj(form_read.formkit_nodes(form))


@router.get("form/{ref}", response=formkit_schema.FormKitSchema, exclude_none=True, by_alias=True)
def get_form(request, ref: str):
    """
    A whole form as FormKit gets it, named by its schema's id, its top node's id or its schema's label
    """
    return formkit_schema_of(form_or_404(ref))


@router.get("form/{ref}/structured", response=structured_schema.StructuredForm, exclude_none=True)
def get_structured_form(request, ref: str):
    """
    A whole form as structured data, for a renderer other than FormKit (#124), named as for ``form/{ref}``
    """
    return structured_schema.structured_form(form_or_404(ref))


@router.get(
    "schema/by-uuid/{schema_id}",
    response=formkit_schema.FormKitSchema,
    exclude_none=True,
    by_alias=True,
)
def get_schemas(request, schema_id: UUID):
    """
    Get a schema based on its UUID
    """
    schema: models.FormKitSchema = get_object_or_404(models.FormKitSchema.objects, id=schema_id)
    return formkit_schema_of(form_read.schema_form(schema))


@router.get(
    "schema/all",
    response=list[formkit_schema.FormKitSchema],
    exclude_none=True,
    by_alias=True,
)
def get_all_schemas(request):
    """
    Get all schemas
    """
    return [formkit_schema_of(form_read.schema_form(s)) for s in models.FormKitSchema.objects.all()]


@router.get(
    "schema/by-label/{label}",
    response=formkit_schema.FormKitSchema,
    exclude_none=True,
    by_alias=True,
)
def get_schema_by_label(request, label: str):
    """
    Get a schema based on its label
    """
    schema: models.FormKitSchema = get_object_or_404(models.FormKitSchema.objects, label=label)
    return formkit_schema_of(form_read.schema_form(schema))


@router.get(
    "node/{node_id}",
    response=formkit_schema.FormKitNode,
    exclude_none=True,
    by_alias=True,
)
def get_node(request, node_id: UUID):
    """
    Gets a node based on its UUID
    """
    node: models.FormKitSchemaNode = get_object_or_404(models.FormKitSchemaNode.objects, id=node_id)
    instance = node.get_node()
    return instance


@router.get("/options", response=list[Option], exclude_none=True)
def list_options(request: HttpRequest, response: HttpResponse):
    """
    List all available "native" FormKit ninja labels and links
    """
    return models.Option.objects.annotate(group_name=F("group__group"))


class FormKitErrors(BaseModel):
    errors: list[str] = []
    field_errors: dict[str, str] = {}


def is_protect_violation(exc: BaseException) -> bool:
    """Is this exception a ``pgtrigger.Protect`` refusal on a protected node?

    A refusal, not a fault: the caller asked for something the row forbids, so
    it belongs at 403 rather than 500. Matched on two substrings of pgtrigger's
    own message, which together are narrow enough not to catch unrelated
    database errors —
    those must keep surfacing as 500 rather than being reported as permission
    problems.
    """
    return "pgtrigger:" in str(exc).lower() and "cannot" in str(exc).lower()


@router.delete(
    "delete/{node_id}",
    response={
        HTTPStatus.OK: NodeInactiveType,
        HTTPStatus.FORBIDDEN: FormKitErrors,
        HTTPStatus.NOT_FOUND: FormKitErrors,
    },
    exclude_none=True,
    by_alias=True,
    auth=formkit_auth,
)
def delete_node(request, node_id: UUID):
    """
    Delete a node based on its UUID
    """
    # Authentication is checked by formkit_auth
    # Check permissions here to return proper 403 status
    if not request.user.has_perm("formkit_ninja.change_formkitschemanode"):
        error_response = FormKitErrors()
        error_response.errors.append("You do not have permission to delete FormKit schema nodes.")
        return Status(HTTPStatus.FORBIDDEN, error_response)
    try:
        with transaction.atomic():
            node: models.FormKitSchemaNode = get_object_or_404(models.FormKitSchemaNode.objects, id=node_id)
            if get_schema_edit_policy() is not None:
                edit_class: EditClass = "meaning" if holds_answers(node) else "presentational"
                if not schema_edit_allowed(node.get_root(), node, edit_class, request):
                    error_response = FormKitErrors()
                    error_response.errors.append(refusal_message(edit_class, deleted=edit_class == "meaning"))
                    return Status(HTTPStatus.FORBIDDEN, error_response)
            node.delete()
            # node.refresh_from_db()
            objects: models.NodeQS = cast(models.NodeQS, models.FormKitSchemaNode.objects)
            return node_queryset_response(objects.filter(pk=node_id))[0]
    except Exception as e:
        # Handle protected node deletion or other database errors
        error_response = FormKitErrors()
        error_msg = str(e)
        if "protected" in error_msg.lower() or "cannot delete" in error_msg.lower():
            error_response.errors.append("This node is protected and cannot be deleted.")
            return Status(HTTPStatus.FORBIDDEN, error_response)
        # Re-raise other exceptions
        raise


class FormKitNodeIn(Schema):
    """
    Creates a new FormKit text or number node
    We'd like to use `formkit_schema.FormKitSchemaFormKit`
    here but that `discriminated node` stuff makes it hard
    """

    formkit: str = Field(default="text", alias="$formkit")
    label: str | None = None
    key: str | None = None
    name: str | None = None
    placeholder: str | None = None
    help: str | None = None
    value: str | None = None  # Default value for fields (especially hidden fields)

    # Fields from "number"
    max: int | str | None = None
    min: int | str | None = None
    step: str | None = None

    # Field from dropdown/select/autocomplete/radio/checkbox
    options: str | None = None

    # Repeater-specific properties
    addLabel: str | None = None
    itemClass: str | None = None
    itemsClass: str | None = None
    upControl: bool | None = None
    downControl: bool | None = None

    # Conditional logic
    if_condition: str | None = Field(default=None, alias="if")
    # Structured visibility rule (issue #124). Stored in its own column, never in the node
    # JSON; omit to leave it as it is, send null to clear it.
    visible_when: list[conditions.AnyCondition] | None = Field(default=None, min_length=1)
    # Translation keys for the node's words (issue #124). Stored in their own column, never in the
    # node JSON; omit to leave them as they are, send null to clear them.
    text_keys: text_keys_module.NodeTextKeys | None = None
    # Structured date limits (issue #124). Stored in its own column, never in the node JSON;
    # omit to leave it as it is, send null to clear it.
    date_constraints: DateConstraints | None = None
    # Structured option source (issue #124). Same contract as visible_when: its own column,
    # omit to leave it as it is, send null to clear it.
    option_source: option_sources.OptionSource | None = None
    calculation: calculations.Calculation | None = None

    # Validation
    validationRules: str | None = None
    validation: str | list[str] | None = None

    # Field Constraints
    maxLength: int | None = None
    _minDateSource: str | None = None
    _maxDateSource: str | None = None
    disabledDays: str | None = None

    # Used for Creates
    parent_id: UUID | None = None

    # Used for Updates - optional for creates, required for updates
    uuid: UUID | None = None

    # Used for "Add Group"
    # This should include an `icon`, `title` and `id` for the second level group
    #
    # ``Any`` to match ``FormKitSchemaProps.additional_props``: FormKit props are
    # arbitrary JSON and real schemas carry lists and nested objects here. A
    # narrower type here than in the library meant a schema imported from YAML
    # could hold props that could never be edited back through the API.
    additional_props: dict[str, Any] | None = None

    @field_validator("formkit")
    def validate_formkit_type(cls, v):
        """Validate that the formkit type is a valid FormKit type"""
        from typing import get_args

        valid_types = get_args(formkit_schema.FORMKIT_TYPE)
        if v not in valid_types:
            raise ValueError(f"Invalid FormKit type: {v}. Valid types are: {', '.join(valid_types)}")
        return v

    @cached_property
    def parent(self):
        if self.parent_id is None:
            return None, None
        try:
            parent = models.FormKitSchemaNode.objects.get(pk=self.parent_id)
        except models.FormKitSchemaNode.DoesNotExist:
            return None, ["The parent node given does not exist"]
        if parent.node.get("$formkit") not in {"group", "repeater"}:
            return None, ["The parent node given is not a group or repeater"]
        if parent is None:
            return None, ["The parent node given does not exist"]
        return parent, None

    @cached_property
    def parent_names(self) -> set[str]:
        """
        Return the names of parent nodes' child nodes.
        The saved child node must not use any of these names.
        """
        parent, parent_errors = self.parent
        if self.parent[0] and self.child:
            # Ensures that names are not "overwritten"
            return set(parent.children.exclude(pk=self.child.pk).values_list("node__name", flat=True))
        elif self.parent[0]:
            return set(parent.children.values_list("node__name", flat=True))
        else:
            return set()

    @cached_property
    def child(self):
        # The uuid may belong to a node or may be a new value
        if self.uuid is None:
            # Create mode - generate new UUID
            return models.FormKitSchemaNode(pk=uuid4(), node={})
        try:
            # Update mode - fetch existing node
            return models.FormKitSchemaNode.objects.get(pk=self.uuid)
        except models.FormKitSchemaNode.DoesNotExist:
            # UUID provided but node doesn't exist - this is an error for updates
            return None

    @cached_property
    def preferred_name(self):
        """
        Fetch a suitable name for the database to use.
        This name must be unique to the 'parent' group, a valid Python id, valid Django id,
        preferably lowercase.
        """
        # If "name" is not provided use the "label" field
        if self.name is not None:
            return disambiguate_name(make_name_valid_id(self.name), self.parent_names)
        elif self.label is not None:
            return disambiguate_name(make_name_valid_id(self.label), self.parent_names)
        return make_name_valid_id(f"{uuid4().hex[:8]}_unnamed")

    model_config = ConfigDict(validate_by_name=True, ignored_types=(cached_property,))


class SchemaEditRefused(Exception):
    """The configured schema edit policy refused this edit; the message says why."""


def create_or_update_child_node(payload: FormKitNodeIn, raw_payload_dict: dict[str, Any] | None = None, request: HttpRequest | None = None) -> tuple[models.FormKitSchemaNode | None, list[str] | None]:
    """
    Create or update a child node from API payload.

    Args:
        payload: Validated FormKitNodeIn payload (only recognized fields)
        raw_payload_dict: Optional raw payload dict with all fields including unrecognized ones
        request: Passed to the schema edit policy, when one is configured

    Raises:
        SchemaEditRefused: a schema edit policy is configured and refused the edit. Nothing
            is written in that case.
    """
    parent, parent_errors = payload.parent
    child = payload.child

    if parent_errors:
        return None, parent_errors

    # If uuid was provided but node doesn't exist, return error
    if payload.uuid is not None and child is None:
        return None, ["Node with the provided UUID does not exist"]

    # If child is None (shouldn't happen after above check, but safety first)
    if child is None:
        return None, ["Failed to create or retrieve node"]

    if child.is_active is False:
        return None, ["This node has already been deleted and cannot be edited"]

    # With a schema edit policy configured, the edit is applied to a copy first so it can be
    # compared with what is stored; the stored node is only touched once the policy allows it.
    check_policy = get_schema_edit_policy() is not None
    stored = child
    is_create = child._state.adding
    before = None
    if check_policy:
        before = None if is_create else node_edit_snapshot(stored)
        child = copy.deepcopy(stored)

    values = payload.model_dump(
        by_alias=True,
        exclude_none=True,
        exclude={"parent_id", "uuid", "visible_when", "text_keys", "date_constraints", "option_source", "calculation"} | {"parent", "child", "preferred_name", "parent_names"},
    )
    # Ensure the name is unique and suitable
    # Do not replace existing names though
    # Initialize node dict if it doesn't exist
    if child.node is None:
        child.node = {}
    existing_name = child.node.get("name", None) if isinstance(child.node, dict) else None
    if existing_name is None:
        values["name"] = payload.preferred_name
    child.node.update(values)
    if payload.additional_props is not None:
        filtered_props = strip_stale_recognised_props(payload.additional_props, values)
        merge_additional_props_under(child.node, filtered_props)
        if child.additional_props is None:
            child.additional_props = {}
        child.additional_props.update(filtered_props)
        child.additional_props = strip_stale_recognised_props(child.additional_props, values)

    # Extract and preserve unrecognized fields from raw payload
    if raw_payload_dict is not None:
        # Get set of recognized fields from FormKitNodeIn schema
        recognized_fields = set(FormKitNodeIn.model_fields.keys())
        # Also include alias names
        for field_name, field_info in FormKitNodeIn.model_fields.items():
            if hasattr(field_info, "alias") and field_info.alias:
                recognized_fields.add(field_info.alias)

        # Fields that are API-specific and should not go to additional_props
        api_only_fields = {"parent_id", "uuid"}

        # Extract unrecognized fields (not in schema, not API-only)
        unrecognized_fields = {
            k: v
            for k, v in raw_payload_dict.items()
            if k not in recognized_fields | api_only_fields and v is not None  # Exclude None values
        }

        # Store unrecognized fields in additional_props
        if unrecognized_fields:
            if child.additional_props is None:
                child.additional_props = {}
            # Merge with existing additional_props (don't overwrite if already set)
            for key, value in unrecognized_fields.items():
                if key not in child.additional_props:
                    child.additional_props[key] = value

    child.label = payload.label
    if payload.label is None and payload.text_keys is not None and payload.text_keys.label is not None:
        child.label = payload.text_keys.label.key
    if "text_keys" in payload.model_fields_set:
        child.text_keys = None if payload.text_keys is None else payload.text_keys.model_dump(exclude_none=True)
    if "visible_when" in payload.model_fields_set:
        child.visible_when = None if payload.visible_when is None else [c.model_dump(exclude_none=True) for c in payload.visible_when]
    if "date_constraints" in payload.model_fields_set:
        child.date_constraints = None if payload.date_constraints is None else payload.date_constraints.model_dump(exclude_none=True)

    if "calculation" in payload.model_fields_set:
        child.calculation = None if payload.calculation is None else payload.calculation.model_dump(exclude_none=True)
    if "option_source" in payload.model_fields_set:
        child.option_source = None if payload.option_source is None else payload.option_source.model_dump(exclude_none=True)

    if isinstance(payload.additional_props, dict):
        if label := payload.additional_props.get("label"):
            # groups require a label
            child.label = label

    child.node_type = "formkit"

    if check_policy:
        child.sync_promoted_props()
        changed = [] if is_create else meaning_keys(before, node_edit_snapshot(child))
        if parent and not is_create and not models.NodeChildren.objects.filter(parent=parent, child=stored).exists():
            changed.append("parent")
        edit_class: EditClass = "meaning" if is_create or changed else "presentational"
        if parent:
            root = parent.get_root()
        else:
            root = child if is_create else stored.get_root()
        if not schema_edit_allowed(root, None if is_create else stored, edit_class, request):
            raise SchemaEditRefused(refusal_message(edit_class, changed, created=is_create))

    with transaction.atomic():
        child.save()
        if parent:
            # Use get_or_create to avoid duplicate relationships
            models.NodeChildren.objects.get_or_create(
                parent=parent,
                child=child,
                defaults={"order": None},  # Order can be set later if needed
            )

    return child, []


def make_name_valid_id(in_: str) -> str:
    """
    Take a string. Replace any python-invalid characters with '_'
    """
    subbed = re.sub(r"\W|^(?=\d)", "_", in_)
    while subbed[-1] == "_":
        subbed = subbed[:-1]
    return subbed.lower()


def disambiguate_name(name_in: str, used_names: Sequence[str]) -> str:
    suffix = 1
    if name_in not in used_names:
        return name_in
    while f"{name_in}_{suffix}" in used_names:
        suffix = suffix + 1
    return f"{name_in}_{suffix}"


@router.post(
    "create_or_update_node",
    response={
        HTTPStatus.OK: NodeReturnType,
        HTTPStatus.NOT_FOUND: FormKitErrors,
        HTTPStatus.BAD_REQUEST: FormKitErrors,
        HTTPStatus.FORBIDDEN: FormKitErrors,
        HTTPStatus.INTERNAL_SERVER_ERROR: FormKitErrors,
    },
    exclude_none=True,
    by_alias=True,
    auth=formkit_auth,
)
def create_or_update_node(request: HttpRequest, response: HttpResponse, payload: FormKitNodeIn) -> Status[FormKitErrors] | NodeStringType | NodeInactiveType | NodeReturnType:
    """
    Creates or updates a node in the FormKitSchemaNode model.

    This function takes payload of type FormKitNodeIn.
    It fetches the parent node if it exists and checks if it is a group or repeater.
    If the parent node is not valid or is not a group or repeater, it returns an error response.
    Otherwise, it proceeds to create or update the node.

    Args:
        request: The request object.
        response (HttpResponse): The HttpResponse object.
        payload (FormKitNodeIn): The payload containing the data for the node to be created or updated.

    Returns:
        HTTPStatus: The status of the HTTP response.
        FormKitErrors: The errors encountered during the process, if any.
    """
    # Authentication is checked by formkit_auth
    # Check permissions here to return proper 403 status
    if not request.user.has_perm("formkit_ninja.change_formkitschemanode"):
        error_response = FormKitErrors()
        error_response.errors.append("You do not have permission to create or update FormKit schema nodes.")
        return Status(HTTPStatus.FORBIDDEN, error_response)

    error_response = FormKitErrors()
    # Update the payload "name"
    # When label is provided, use the label to generate the name
    # Fetch parent node, if it exists, and check that it is a group or repeater

    # Extract unrecognized fields from raw request body
    raw_payload_dict = None
    try:
        if hasattr(request, "body") and request.body:
            raw_payload_dict = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        # If we can't parse the body, continue without extracting unrecognized fields
        pass

    try:
        try:
            child, errors = create_or_update_child_node(payload, raw_payload_dict, request=request)
        except SchemaEditRefused as refused:
            error_response.errors.append(str(refused))
            return Status(HTTPStatus.FORBIDDEN, error_response)
        if errors:
            # Flatten errors if it's a list
            if isinstance(errors, list):
                error_response.errors.extend(errors)
            else:
                error_response.errors.append(errors)

            # Determine appropriate status code based on error type
            error_text = " ".join(error_response.errors) if error_response.errors else ""
            if "does not exist" in error_text or "UUID" in error_text:
                return Status(HTTPStatus.NOT_FOUND, error_response)
            elif "deleted" in error_text or "cannot be edited" in error_text:
                return Status(HTTPStatus.BAD_REQUEST, error_response)
            else:
                return Status(HTTPStatus.BAD_REQUEST, error_response)
    except Exception as E:
        if is_protect_violation(E):
            error_response.errors.append("This node is protected and cannot be edited.")
            return Status(HTTPStatus.FORBIDDEN, error_response)
        error_response.errors.append(f"{E}")
        return Status(HTTPStatus.INTERNAL_SERVER_ERROR, error_response)

    if error_response.errors or error_response.field_errors:
        return Status(HTTPStatus.INTERNAL_SERVER_ERROR, error_response)

    assert child is not None
    return node_queryset_response(models.FormKitSchemaNode.objects.filter(pk__in=[child.pk]))[0]


ElementTag = Literal["p", "h1", "h2", "span", "div"]


class FormKitElementIn(Schema):
    """
    An element -- a heading, a paragraph, a span or a box -- and the words in it. The words are
    stored as the element's one text child, as imported schemas store them. Omitting ``$el``,
    ``text`` or ``class`` leaves it as it is (a new element is a ``p``); ``""`` clears the words
    or the class.
    """

    el: ElementTag | None = Field(default=None, alias="$el")
    text: str | None = None
    class_name: str | None = Field(default=None, alias="class")

    # Used for creates: a group, a repeater or another element
    parent_id: UUID | None = None
    # Used for updates
    uuid: UUID | None = None

    model_config = ConfigDict(validate_by_name=True)


class ElementRefused(Exception):
    """The element cannot be saved as asked; the message says why, and nothing is written."""


def create_or_update_element(payload: FormKitElementIn, request: HttpRequest | None = None) -> models.FormKitSchemaNode:
    """
    Create or update an element and its words.

    An element holds no answers, so with a schema edit policy configured this is a
    presentational edit: a form that already holds answers can still gain, reword or restyle a
    heading. Changing the tag of an element with an input under it is a meaning change, as a
    ``$el`` change is everywhere else (``schema_edits``), so a box around questions is never
    reshaped as a presentational edit.

    Raises:
        ElementRefused: the parent or element is not one this can save, or the element holds
            more than its words (change that one in the admin).
        SchemaEditRefused: the policy refused the edit.
    """
    parent = None
    if payload.parent_id is not None:
        parent = models.FormKitSchemaNode.objects.filter(pk=payload.parent_id, is_active=True).first()
        if parent is None:
            raise ElementRefused("The parent node given does not exist")
        if parent.node_type != "$el" and (parent.node or {}).get("$formkit") not in {"group", "repeater"}:
            raise ElementRefused("The parent node given is not a group, a repeater or an element")

    if payload.uuid is None:
        element = models.FormKitSchemaNode(node_type="$el", node={})
        words: list[models.FormKitSchemaNode] = []
    else:
        found = models.FormKitSchemaNode.objects.filter(pk=payload.uuid).first()
        if found is None or found.node_type != "$el":
            raise ElementRefused("Element with the provided UUID does not exist")
        if not found.is_active:
            raise ElementRefused("This node has already been deleted and cannot be edited")
        if parent is not None and not models.NodeChildren.objects.filter(parent=parent, child=found).exists():
            raise ElementRefused("An element cannot be moved to another parent here")
        element = found
        words = list(models.FormKitSchemaNode.objects.filter(nodechildren__parent=element, is_active=True))
        if payload.text is not None and (len(words) > 1 or any(w.node_type != "text" for w in words)):
            raise ElementRefused("This element holds more than its words; change it in the admin")

    # A stored element without a tag is served as a span (``get_node``); a new one is a paragraph
    served_tag = (element.node or {}).get("$el") or "span"
    tag = payload.el or ("p" if element._state.adding else served_tag)
    if get_schema_edit_policy() is not None:
        retagged = not element._state.adding and tag != served_tag
        edit_class: EditClass = "meaning" if retagged and holds_answers(element) else "presentational"
        root = parent.get_root() if parent is not None else element.get_root()
        if not schema_edit_allowed(root, None if element._state.adding else element, edit_class, request):
            raise SchemaEditRefused(refusal_message(edit_class, ["$el"] if edit_class == "meaning" else ()))

    node = {**(element.node or {}), "$el": tag}
    if payload.class_name is not None:
        attrs = {k: v for k, v in (node.get("attrs") or {}).items() if k != "class"}
        if payload.class_name:
            attrs["class"] = payload.class_name
        node["attrs"] = attrs
        if not attrs:
            node.pop("attrs")
    element.node = node

    with transaction.atomic():
        element.save()
        if parent is not None:
            models.NodeChildren.objects.get_or_create(parent=parent, child=element, defaults={"order": None})
        if payload.text is not None:
            if words:
                text = words[0]
                text.text_content = payload.text
                text.label = payload.text[:1024]
                text.save()
            elif payload.text:
                text = models.FormKitSchemaNode.objects.create(node_type="text", label=payload.text[:1024], text_content=payload.text)
                models.NodeChildren.objects.create(parent=element, child=text)
    return element


@router.post(
    "create_or_update_element",
    response={
        HTTPStatus.OK: NodeReturnType,
        HTTPStatus.BAD_REQUEST: FormKitErrors,
        HTTPStatus.FORBIDDEN: FormKitErrors,
    },
    exclude_none=True,
    by_alias=True,
    auth=formkit_auth,
)
def create_or_update_element_node(request, response: HttpResponse, payload: FormKitElementIn):
    """
    Create or update an element (a heading, a paragraph, a span or a box) and its words. See
    ``create_or_update_element``.
    """
    error_response = FormKitErrors()
    if not request.user.has_perm("formkit_ninja.change_formkitschemanode"):
        error_response.errors.append("You do not have permission to create or update FormKit schema nodes.")
        return Status(HTTPStatus.FORBIDDEN, error_response)
    try:
        element = create_or_update_element(payload, request=request)
    except ElementRefused as refused:
        error_response.errors.append(str(refused))
        return Status(HTTPStatus.BAD_REQUEST, error_response)
    except SchemaEditRefused as refused:
        error_response.errors.append(str(refused))
        return Status(HTTPStatus.FORBIDDEN, error_response)
    except Exception as E:
        if is_protect_violation(E):
            error_response.errors.append("This node is protected and cannot be edited.")
            return Status(HTTPStatus.FORBIDDEN, error_response)
        raise
    return node_queryset_response(models.FormKitSchemaNode.objects.filter(pk__in=[element.pk]))[0]


@router.post(
    "reorder_node_children",
    response={
        HTTPStatus.OK: NodeChildrenOut,
        HTTPStatus.BAD_REQUEST: FormKitErrors,
        HTTPStatus.FORBIDDEN: FormKitErrors,
        HTTPStatus.CONFLICT: FormKitErrors,
        HTTPStatus.INTERNAL_SERVER_ERROR: FormKitErrors,
    },
    exclude_none=True,
    auth=formkit_auth,
)
def reorder_node_children(request, response: HttpResponse, payload: NodeChildrenIn):
    """
    Reorder the children of a node.

    Args:
        request: The request object.
        response (HttpResponse): The HttpResponse object.
        payload (NodeChildrenIn): The parent id, the latest_change token and the
            child UUIDs in their desired order.

    Returns:
        200: NodeChildrenOut: The children *as actually stored*, read back from
            the database after the reorder (not an echo of the request).
        400: FormKitErrors: The requested children do not match the parent's children.
        403: FormKitErrors: The user lacks permission to change FormKit schema nodes.
        409: FormKitErrors: The latest_change token is stale (a concurrent edit happened).
        500: FormKitErrors: An unexpected error occurred.
    """

    error_response = FormKitErrors()

    # Authentication is enforced by formkit_auth; check the change permission here
    # to mirror delete_node / create_or_update_node (both mutate schema nodes).
    if not request.user.has_perm("formkit_ninja.change_formkitschemanode"):
        error_response.errors.append("You do not have permission to reorder FormKit schema nodes.")
        return Status(HTTPStatus.FORBIDDEN, error_response)

    # Reject a missing token — otherwise None == None silently bypasses the check
    if payload.latest_change is None:
        error_response.errors.append("latest_change is required.")
        return Status(HTTPStatus.BAD_REQUEST, error_response)

    # Reordering siblings is presentational. The policy is still asked, so an application
    # can lock a form against every edit if it wants to.
    if get_schema_edit_policy() is not None:
        parent = models.FormKitSchemaNode.objects.filter(pk=payload.parent_id).first()
        if parent is not None and not schema_edit_allowed(parent.get_root(), parent, "presentational", request):
            error_response.errors.append(refusal_message("presentational"))
            return Status(HTTPStatus.FORBIDDEN, error_response)

    try:
        with transaction.atomic():
            # Lock this parent's child rows so concurrent reorders of the same
            # parent serialize; the second waiter re-reads a fresh token below.
            list(models.NodeChildren.objects.filter(parent=payload.parent_id).select_for_update())

            # Per-parent token, read INSIDE the lock — matches what the client holds
            # (from list-related-nodes), not a global maximum across every parent.
            current = models.NodeChildren.objects.latest_change(payload.parent_id)
            if payload.latest_change != current:
                error_response.errors = ["change conflict"]
                return Status(HTTPStatus.CONFLICT, error_response)

            reorder_children(payload)

            # Build the response from the *database*, not the request payload, so the
            # client sees what was actually persisted (the pg ordering triggers may
            # move rows behind our back).
            payload.children = list(models.NodeChildren.objects.filter(parent=payload.parent_id).order_by("order").values_list("child_id", flat=True))
            payload.latest_change = models.NodeChildren.objects.latest_change(payload.parent_id)
    except ValueError as E:
        # The payload's children don't match the parent's children
        error_response.errors.append(f"{E}")
        return Status(HTTPStatus.BAD_REQUEST, error_response)
    except Exception:
        # Don't leak internal SQL / trigger detail to the client
        logger.exception("reorder_node_children failed for parent_id=%s", payload.parent_id)
        error_response.errors.append("An unexpected error occurred while reordering.")
        return Status(HTTPStatus.INTERNAL_SERVER_ERROR, error_response)

    # Built explicitly rather than returning ``payload``: the request schema names
    # the parent ``parent_id``, the response names it ``parent`` (see NodeChildrenOut).
    return NodeChildrenOut(parent=payload.parent_id, children=payload.children, latest_change=payload.latest_change)


def reorder_children(payload: NodeChildrenIn):
    # Logic to reorder children based on the payload
    existing_children = models.NodeChildren.objects.filter(parent=payload.parent_id)
    # validate the children are the same in number and id
    if existing_children.count() != len(payload.children):
        raise ValueError("Children do not match")
    if set(existing_children.values_list("child_id", flat=True)) != set(payload.children):
        raise ValueError("Children do not match")
    for new_index, child_id in enumerate(payload.children, start=1):
        child = existing_children.get(child_id=child_id)
        if child.order != new_index:
            child.order = new_index
            child.save()
