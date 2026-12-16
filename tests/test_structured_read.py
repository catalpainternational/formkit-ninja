"""A form can be read back as structured data, for a renderer other than FormKit (#124).

The other read endpoints serve the compiled FormKit output, in which the
structured fields have already become FormKit strings. These tests pin the
structured read: the fields themselves, the node's own props with nothing
compiled into them, and which concerns a literal still decides.
"""

from http import HTTPStatus

import pytest
from django.test import Client
from django.urls import reverse

from formkit_ninja import models
from formkit_ninja.models import FormComponents, NodeChildren
from formkit_ninja.structured_schema import structured_form, structured_node

VISIBLE_WHEN = [{"field": "has_budget", "operator": "equals", "value": "yes"}]
OPTION_SOURCE = {"kind": "named", "getter": "getoptions.tf1321.outputs", "args": [{"field": "district", "per_index": False}]}
TEXT_KEYS = {"label": {"key": "Budget"}, "messages": {"required": {"key": "Budget is required"}}}
DATE_CONSTRAINTS = {"min_field": "date_start"}
CALCULATION = {"formula": "totals.budget"}

# One literal per concern, as a live node would carry it alongside its field.
LITERAL_FOR = {
    "visible_when": ("if", "$get(has_budget).value"),
    "option_source": ("options", "$getoptions.other()"),
    "text_keys": ("label", "Budget (literal)"),
    "date_constraints": ("_minDateSource", "date_floor"),
    "calculation": ("onChange", "$formula.other"),
}
FIELD_VALUE = {
    "visible_when": VISIBLE_WHEN,
    "option_source": OPTION_SOURCE,
    "text_keys": TEXT_KEYS,
    "date_constraints": DATE_CONSTRAINTS,
    "calculation": CALCULATION,
}


def _node(**kwargs) -> models.FormKitSchemaNode:
    kwargs.setdefault("node", {"$formkit": "datepicker", "name": "budget"})
    return models.FormKitSchemaNode.objects.create(node_type="$formkit", **kwargs)


@pytest.mark.django_db
class TestOneNode:
    def test_the_fields_are_served_and_nothing_is_compiled_into_the_props(self):
        node = _node(**FIELD_VALUE)
        read = structured_node(node)

        compiled = {"if", "options", "label", "validation-messages", "_minDateSource", "_maxDateSource", "disabledDays", "onChange"}
        assert read.props["name"] == "budget"
        assert compiled.isdisjoint(read.props)
        assert read.literals == []
        dumped = read.model_dump(exclude_none=True)
        for field, value in FIELD_VALUE.items():
            assert dumped[field] == value

    def test_the_formkit_output_still_compiles_the_fields(self):
        values = _node(**FIELD_VALUE).get_node_values()
        assert {"if", "options", "label", "validation-messages", "_minDateSource", "onChange"} <= set(values)

    @pytest.mark.parametrize("concern", list(LITERAL_FOR))
    def test_a_literal_that_formkit_shows_instead_is_named(self, concern):
        prop, literal = LITERAL_FOR[concern]
        node = _node(node={"$formkit": "datepicker", "name": "budget", prop: literal}, **{concern: FIELD_VALUE[concern]})
        read = structured_node(node)

        assert read.literals == [concern]
        assert read.props[prop] == literal

    def test_a_literal_message_block_holds_the_message_keys(self):
        node = _node(
            node={"$formkit": "datepicker", "name": "budget", "validation-messages": {"required": "Needed"}},
            text_keys={"messages": {"required": {"key": "Budget is required"}}},
        )
        assert structured_node(node).literals == ["text_keys"]

    @pytest.mark.parametrize("prop,concern,field", [("label", "text_keys", TEXT_KEYS), ("if", "visible_when", VISIBLE_WHEN)])
    def test_an_empty_literal_holds_its_concern_as_formkit_does(self, prop, concern, field):
        node = _node(node={"$formkit": "datepicker", "name": "budget", prop: ""}, **{concern: field})
        assert prop not in node.get_node_values()  # FormKit shows neither the literal nor the field
        read = structured_node(node)
        assert read.literals == [concern]
        assert read.props[prop] == ""

    @pytest.mark.parametrize("empty", [[], None, {}])
    def test_an_empty_options_literal_does_not_hold_the_option_source(self, empty):
        node = _node(node={"$formkit": "select", "name": "output", "options": empty}, option_source=OPTION_SOURCE)
        assert node.get_node_values()["options"] == "$getoptions.tf1321.outputs($get(district).value)"
        assert structured_node(node).literals == []

    def test_a_literal_with_no_field_is_not_named(self):
        node = _node(node={"$formkit": "datepicker", "name": "budget", "if": "$get(x).value"})
        assert structured_node(node).literals == []

    def test_a_literal_in_additional_props_is_named(self):
        node = _node(additional_props={"_minDateSource": "date_floor"}, date_constraints=DATE_CONSTRAINTS)
        assert structured_node(node).literals == ["date_constraints"]

    def test_an_option_group_is_served_as_its_option_rows(self):
        group = models.OptionGroup.objects.create(group="colours")
        models.Option.objects.create(group=group, value="red")
        node = _node(node={"$formkit": "select", "name": "colour"}, option_group=group)
        assert [o["value"] for o in structured_node(node).props["options"]] == ["red"]


@pytest.fixture
def form(db) -> models.FormKitSchema:
    schema = models.FormKitSchema.objects.create(label="SF_TEST")
    group = models.FormKitSchemaNode.objects.create(node_type="$formkit", node={"$formkit": "group", "name": "form"})
    second = _node(node={"$formkit": "text", "name": "second"}, visible_when=VISIBLE_WHEN)
    first = _node(node={"$formkit": "text", "name": "first"})
    note = models.FormKitSchemaNode.objects.create(node_type="text", text_content="A note")
    for order, child in enumerate([first, second, note], start=1):
        NodeChildren.objects.create(parent=group, child=child, order=order)
    closing = models.FormKitSchemaNode.objects.create(node_type="text", text_content="Thank you")
    FormComponents.objects.create(schema=schema, node=group, order=1)
    FormComponents.objects.create(schema=schema, node=closing, order=2)
    return schema


@pytest.mark.django_db
class TestTheForm:
    def test_children_are_served_in_order_with_their_fields(self, form):
        group, closing = structured_form(form).nodes
        assert closing.text == "Thank you"
        first, second, note = group.children
        assert (first.props["name"], second.props["name"]) == ("first", "second")
        assert second.model_dump()["visible_when"] == VISIBLE_WHEN
        assert note.text == "A note"

    @pytest.mark.parametrize("by", ["uuid", "label"])
    def test_the_endpoint_serves_the_form(self, client: Client, form, by):
        url = reverse("api-1.0.0:get_structured_form", args=[form.id]) if by == "uuid" else reverse("api-1.0.0:get_structured_form_by_label", args=[form.label])
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        body = response.json()
        assert body["label"] == "SF_TEST"
        second = body["nodes"][0]["children"][1]
        assert second["visible_when"] == VISIBLE_WHEN
        assert "if" not in second["props"]
        assert "calculation" not in second  # unset fields are left out, not sent as null

    def test_children_skip_the_compile_too(self, form):
        (group,) = [n for n in form.nodes.all() if n.node]
        second = group.get_node_values(compile_structured=False)["children"][1]
        assert second["name"] == "second"
        assert "if" not in second

    def test_an_unknown_form_is_not_found(self, client: Client, db):
        assert client.get(reverse("api-1.0.0:get_structured_form_by_label", args=["nope"])).status_code == HTTPStatus.NOT_FOUND
