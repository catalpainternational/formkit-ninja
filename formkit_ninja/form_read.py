"""Read one whole form, whichever way the caller names it (#124).

An application may name a form by a ``FormKitSchema`` row (its id or its label), or only by the
top node of its tree, with no ``FormKitSchema`` row at all. :func:`find_form` accepts any of the
three, and the form is then served whole, children and options included, either as FormKit gets it
(:func:`formkit_nodes`) or as structured data for another renderer
(``structured_schema.structured_form``).

A form is loaded once: its nodes one query per level of the tree, and the options of every option
group it uses in two more, so a read costs one query per level of nesting, not several per node.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from uuid import UUID

from django.utils import translation

from formkit_ninja import models


class FormNotFound(LookupError):
    pass


@dataclass(frozen=True)
class Form:
    #: The schema's id, or the top node's id for a form named by its top node.
    key: UUID
    label: str | None
    #: The form's top nodes, in order.
    nodes: list[models.FormKitSchemaNode]
    #: Each node's children, in order, by node id.
    children: dict[UUID, list[models.FormKitSchemaNode]] = field(default_factory=dict)
    #: The options of every option group the form uses, by group id, labelled in the current language.
    options_by_group: dict[str, list[dict]] = field(default_factory=dict)


def load(key: UUID, label: str | None, nodes: list[models.FormKitSchemaNode]) -> Form:
    """The form with these top nodes, with its whole tree and its option groups loaded."""
    children: dict[UUID, list[models.FormKitSchemaNode]] = {}
    group_ids = {n.option_group_id for n in nodes if n.option_group_id is not None}
    level = [n.id for n in nodes]
    seen = set(level)
    while level:
        links = models.NodeChildren.objects.filter(parent_id__in=level).select_related("child").order_by("parent_id", "order")
        next_level = []
        for link in links:
            children.setdefault(link.parent_id, []).append(link.child)
            if link.child.option_group_id is not None:
                group_ids.add(link.child.option_group_id)
            if link.child_id not in seen:  # a node linked twice is walked once
                seen.add(link.child_id)
                next_level.append(link.child_id)
        level = next_level

    lang = translation.get_language()
    options_by_group: dict[str, list[dict]] = defaultdict(list)
    for option in models.Option.objects.filter(group_id__in=group_ids).prefetch_related("optionlabel_set"):
        if option.group_id is not None:  # filtered on group_id, so never None here
            options_by_group[option.group_id].append({"value": option.value, "label": models.pick_label(option.optionlabel_set.all(), lang)})
    return Form(key=key, label=label, nodes=nodes, children=children, options_by_group=dict(options_by_group))


def schema_form(schema: models.FormKitSchema) -> Form:
    return load(schema.id, schema.label, list(schema.nodes.order_by("formcomponents__order")))


def find_form(ref: str | UUID) -> Form:
    """
    The form named by ``ref``: a schema's id, a node's id (the node and everything under it), or a
    schema's label, tried in that order. Raises ``FormNotFound``.
    """
    try:
        key: UUID | None = ref if isinstance(ref, UUID) else UUID(ref)
    except ValueError:
        key = None
    if key is not None:
        if schema := models.FormKitSchema.objects.filter(id=key).first():
            return schema_form(schema)
        if node := models.FormKitSchemaNode.objects.filter(id=key).first():
            return load(node.id, node.label, [node])
    if schema := models.FormKitSchema.objects.filter(label=str(ref)).first():
        return schema_form(schema)
    raise FormNotFound(str(ref))


def formkit_node(form: Form, node: models.FormKitSchemaNode, options: bool = True) -> str | dict:
    """
    One node of a loaded form with its children, as FormKit gets it, props whose value is ``""``
    left out. ``options=False`` leaves out this node's options from its option group or option
    source; its children always get theirs (the admin's tree preview has always shown them).
    """
    if not node.node:
        return node.text_content or {}
    out = node.output(options=options, options_by_group=form.options_by_group)
    assert not isinstance(out, str)
    values = dict(out.formkit)
    if kids := [formkit_node(form, child) for child in form.children.get(node.id, [])]:
        values = {**values, "children": kids}
    return {k: v for k, v in values.items() if v != ""}


def formkit_nodes(form: Form) -> list[str | dict]:
    """The form as FormKit gets it: each top node with its children and options."""
    return [formkit_node(form, node) for node in form.nodes]
