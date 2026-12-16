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

from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from formkit_ninja import calculations, conditions, models, option_sources
from formkit_ninja import text_keys as text_keys_module
from formkit_ninja.date_constraints import DateConstraints
from formkit_ninja.form_read import Form, load
from formkit_ninja.node_output import Concern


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
    #: Concerns that have a structured field that FormKit does not follow, because a literal in
    #: ``props`` (or, for options, the node's option group) decides that prop instead. Empty when
    #: the fields describe the node fully.
    literals: list[Concern] = Field(default_factory=list)
    children: list[StructuredNode] = Field(default_factory=list)


class StructuredForm(BaseModel):
    key: UUID
    label: str | None
    nodes: list[StructuredNode]


def structured_node(node: models.FormKitSchemaNode, form: Form | None = None) -> StructuredNode:
    """One node and everything under it, from ``form`` if it is already loaded."""
    form = form or load(node.id, node.label, [node])
    # The same decision that builds the FormKit output (node_output) gives the props and literals.
    out = node.output(options_by_group=form.options_by_group)
    children = [structured_node(child, form) for child in form.children.get(node.id, [])]
    if isinstance(out, str):
        # A node with neither props nor text is served as empty props, as before.
        return StructuredNode(key=node.id, text=out, children=children) if out else StructuredNode(key=node.id, children=children)
    return StructuredNode(
        key=node.id,
        props=out.props,
        visible_when=node.visible_when,
        option_source=node.option_source,
        text_keys=node.text_keys,
        date_constraints=node.date_constraints,
        calculation=node.calculation,
        literals=out.literals,
        children=children,
    )


def structured_form(form: Form) -> StructuredForm:
    return StructuredForm(key=form.key, label=form.label, nodes=[structured_node(n, form) for n in form.nodes])
