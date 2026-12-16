"""Read one whole form, whichever way the caller names it (#124).

An application may name a form by a ``FormKitSchema`` row (its id or its label), or only by the
top node of its tree, with no ``FormKitSchema`` row at all. :func:`find_form` accepts any of the
three, and the form is then served whole, children and options included, either as FormKit gets it
(:func:`formkit_nodes`) or as structured data for another renderer
(``structured_schema.structured_form``).
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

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


def schema_form(schema: models.FormKitSchema) -> Form:
    return Form(key=schema.id, label=schema.label, nodes=list(schema.nodes.order_by("formcomponents__order")))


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
            return Form(key=node.id, label=node.label, nodes=[node])
    if schema := models.FormKitSchema.objects.filter(label=str(ref)).first():
        return schema_form(schema)
    raise FormNotFound(str(ref))


def formkit_nodes(form: Form) -> list[str | dict]:
    """The form as FormKit gets it: each top node with its children and options."""
    return [node.get_node_values(recursive=True, options=True) for node in form.nodes]
