"""A form as structured data, for a renderer other than FormKit (#124).

The other read endpoints serve the compiled FormKit output: each structured
field has already become an ``if``, ``options``, ``$gettext`` call, datepicker
prop or ``onChange`` string, and the field itself is gone. A renderer that is
not FormKit needs the fields, so this module serves each node's own props
*without* that compiled output, and the five fields beside them.

A node may still hold a literal FormKit string for a concern, and FormKit shows
the literal ("a literal wins", ``docs/structured_schema.md``). ``literals``
names every concern where that is so, so a renderer can tell which nodes its
structured fields do not fully describe yet.
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from formkit_ninja import calculations, conditions, models, option_sources
from formkit_ninja import text_keys as text_keys_module
from formkit_ninja.date_constraints import DateConstraints

Concern = Literal["visible_when", "option_source", "text_keys", "date_constraints", "calculation"]


class StructuredNode(BaseModel):
    key: UUID
    #: The node's text, for a text node; ``props`` is then empty.
    text: str | None = None
    #: The node's own props, literals included (an empty-string literal too),
    #: with no output compiled from the structured fields below, and without ``children``.
    props: dict[str, Any] = Field(default_factory=dict)
    visible_when: list[conditions.AnyCondition] | None = None
    option_source: option_sources.OptionSource | None = None
    text_keys: text_keys_module.NodeTextKeys | None = None
    date_constraints: DateConstraints | None = None
    calculation: calculations.Calculation | None = None
    #: Concerns that have a structured field *and* a literal in ``props`` that
    #: FormKit shows instead of it. Empty when the fields describe the node fully.
    literals: list[Concern] = Field(default_factory=list)
    children: list[StructuredNode] = Field(default_factory=list)


class StructuredForm(BaseModel):
    key: UUID
    label: str | None
    nodes: list[StructuredNode]


CONCERNS: tuple[Concern, ...] = ("visible_when", "option_source", "text_keys", "date_constraints", "calculation")


def structured_node(node: models.FormKitSchemaNode) -> StructuredNode:
    held: list[str] = []
    # The same pass that builds the FormKit output decides what a literal holds, so the two cannot drift.
    values = node.get_node_values(recursive=False, compile_structured=False, drop_empty=False, held_by_literal=held)
    children = [structured_node(child) for child in node.children.order_by("nodechildren__order")]
    if isinstance(values, str):
        return StructuredNode(key=node.id, text=values, children=children)
    return StructuredNode(
        key=node.id,
        props=values,
        visible_when=node.visible_when,
        option_source=node.option_source,
        text_keys=node.text_keys,
        date_constraints=node.date_constraints,
        calculation=node.calculation,
        literals=[concern for concern in CONCERNS if concern in held],
        children=children,
    )


def structured_form(schema: models.FormKitSchema) -> StructuredForm:
    nodes = schema.nodes.order_by("formcomponents__order")
    return StructuredForm(key=schema.id, label=schema.label, nodes=[structured_node(n) for n in nodes])
