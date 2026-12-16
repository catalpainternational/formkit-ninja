"""What FormKit gets for one node, and what the structured read serves, decided once (#124).

A node's behaviour can be stored two ways: as a literal FormKit string in its props (an ``if``,
an ``options``, a ``$gettext`` label), or as a structured field (``visible_when``,
``option_source``, ...). Where both exist, the literal is what FormKit shows ("a literal wins",
``docs/structured_schema.md``). :func:`node_output` applies that rule for all five fields and
returns both views of the node from the same decision, so the FormKit output and the structured
read cannot disagree about it. It reads no database: the model hands it the node's values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from formkit_ninja import calculations, conditions, option_sources
from formkit_ninja import text_keys as text_keys_module
from formkit_ninja.date_constraints import to_props, validate_date_constraints
from formkit_ninja.schema_props import merge_additional_props_under

Concern = Literal["visible_when", "option_source", "text_keys", "date_constraints", "calculation"]
CONCERNS: tuple[Concern, ...] = ("visible_when", "option_source", "text_keys", "date_constraints", "calculation")


@dataclass(frozen=True)
class StructuredFields:
    """A node's five structured fields, as stored."""

    visible_when: list | None = None
    option_source: dict | None = None
    text_keys: dict | None = None
    date_constraints: dict | None = None
    calculation: dict | None = None


@dataclass(frozen=True)
class NodeOutput:
    #: What FormKit gets: the node's props with the structured fields compiled in. Props whose
    #: value is ``""`` are kept; ``get_node_values`` drops them.
    formkit: dict[str, Any]
    #: The same props without anything compiled from a structured field.
    props: dict[str, Any]
    #: Each structured field that FormKit does not follow, because something else decides its prop.
    literals: list[Concern] = field(default_factory=list)


def node_output(
    values: dict[str, Any],
    *,
    fields: StructuredFields,
    additional_props: dict | None = None,
    group_options: list[dict] | None = None,
    node_type: str | None = None,
    options: bool = True,
) -> NodeOutput:
    """
    Both views of one node.

    ``values`` is the node's JSON with the model's own columns added and ``additional_props``
    removed. ``group_options`` is the node's option group as a list, when it has one and its options
    are wanted. ``options=False`` leaves options out of the decision: neither the group's rows nor the
    option source are added.

    The options for a node come from the first of: a literal ``options`` in the node, the option
    group, the option source. ``additional_props`` fill in only props nothing else set, so an
    ``options`` there never beats the option source.
    """
    out = dict(values)
    compiled: set[str] = set()
    held: list[Concern] = []

    if options:
        if out.get("options"):
            if fields.option_source is not None:
                held.append("option_source")
        elif group_options:
            out["options"] = group_options
            if fields.option_source is not None:
                held.append("option_source")
        elif fields.option_source is not None:
            out["options"] = option_sources.to_options_expression(option_sources.validate_option_source(fields.option_source))
            compiled.add("options")

    if additional_props:
        out = merge_additional_props_under(out, additional_props)

    def fill(concern: Concern, prop: str, value: Any) -> None:
        if prop in out:
            held.append(concern)
        else:
            out[prop] = value
            compiled.add(prop)

    if fields.visible_when:
        fill("visible_when", "if", conditions.to_if_expression(conditions.validate_visible_when(fields.visible_when)))

    if fields.text_keys:
        keys = text_keys_module.validate_text_keys(fields.text_keys)
        for prop in ("label", "placeholder", "help"):
            if (key := getattr(keys, prop)) is not None:
                fill("text_keys", prop, text_keys_module.to_gettext_call(key))
        if keys.messages:
            fill("text_keys", "validation-messages", {rule: text_keys_module.to_gettext_call(k) for rule, k in keys.messages.items()})

    if fields.date_constraints:
        for prop, value in to_props(validate_date_constraints(fields.date_constraints)).items():
            fill("date_constraints", prop, value)

    if fields.calculation:
        fill("calculation", "onChange", calculations.to_on_change(calculations.validate_calculation(fields.calculation)))

    if node_type == "$el" and not out.get("$el"):
        out["$el"] = "span"
    elif node_type == "$formkit" and not out.get("$formkit"):
        out["$formkit"] = "text"

    return NodeOutput(
        formkit=out,
        props={k: v for k, v in out.items() if k not in compiled},
        literals=[concern for concern in CONCERNS if concern in held],
    )
