"""One whole form, read by any of its names (#124).

An application may name a form by a ``FormKitSchema`` row (id or label) or only by the top node of
its tree. These tests pin that every name finds the same form, and that the form comes back whole:
children and options included, as FormKit gets it, and as the structured read serves it.
"""

import uuid
from http import HTTPStatus

import pytest
from django.test import Client
from django.urls import reverse

from formkit_ninja import form_read, models
from formkit_ninja.models import FormComponents, NodeChildren
from formkit_ninja.node_output import StructuredFields, node_output
from formkit_ninja.structured_schema import structured_form, structured_node

OPTION_SOURCE = {"kind": "ida", "set": "cycle"}


def _node(**kwargs) -> models.FormKitSchemaNode:
    kwargs.setdefault("node_type", "$formkit")
    return models.FormKitSchemaNode.objects.create(**kwargs)


@pytest.fixture
def tree(db):
    """A form with no schema row: a top group, a section, two fields, one of them with options."""
    colours = models.OptionGroup.objects.create(group="colours")
    models.Option.objects.create(group=colours, value="red")
    top = _node(label="SF_TOP", node={"$formkit": "group", "name": "SF_TOP"})
    section = _node(node={"$formkit": "group", "id": "section"})
    colour = _node(node={"$formkit": "select", "name": "colour"}, option_group=colours)
    note = _node(node={"$formkit": "text", "name": "note"})
    NodeChildren.objects.create(parent=top, child=section, order=1)
    NodeChildren.objects.create(parent=section, child=colour, order=1)
    NodeChildren.objects.create(parent=section, child=note, order=2)
    return top


@pytest.fixture
def schema(tree):
    schema = models.FormKitSchema.objects.create(label="SF_SCHEMA")
    FormComponents.objects.create(schema=schema, node=tree, order=1)
    return schema


def _names(values) -> list[str]:
    """Every name in a FormKit tree, depth first."""
    out = []
    for value in values if isinstance(values, list) else [values]:
        if isinstance(value, dict):
            if "name" in value:
                out.append(value["name"])
            out.extend(_names(value.get("children", [])))
    return out


@pytest.mark.django_db
class TestFindForm:
    def test_a_top_node_names_its_form(self, tree):
        form = form_read.find_form(str(tree.id))
        assert (form.key, form.label, form.nodes) == (tree.id, "SF_TOP", [tree])

    def test_a_schema_is_found_by_id_and_by_label(self, schema, tree):
        assert form_read.find_form(str(schema.id)).nodes == [tree]
        assert form_read.find_form("SF_SCHEMA").key == schema.id

    def test_a_label_that_looks_like_an_id_still_finds_its_schema(self, tree):
        # A schema with no label of its own gets a random one, shaped like an id but not its id.
        schema = models.FormKitSchema.objects.create()
        FormComponents.objects.create(schema=schema, node=tree, order=1)
        assert form_read.find_form(str(schema.label)).key == schema.id

    def test_nothing_else_is_a_form(self, db):
        for ref in ["nope", str(uuid.uuid4())]:
            with pytest.raises(form_read.FormNotFound):
                form_read.find_form(ref)


@pytest.mark.django_db
class TestTheFormkitRead:
    @pytest.mark.parametrize("by", ["node", "schema id", "schema label"])
    def test_every_name_serves_the_whole_form(self, client: Client, schema, tree, by):
        ref = {"node": tree.id, "schema id": schema.id, "schema label": schema.label}[by]
        response = client.get(reverse("api-1.0.0:get_form", args=[ref]))
        assert response.status_code == HTTPStatus.OK
        (top,) = response.json()
        assert _names(top) == ["SF_TOP", "colour", "note"]
        (section,) = top["children"]
        assert [o["value"] for o in section["children"][0]["options"]] == ["red"]

    def test_the_schema_reads_now_serve_children_and_options(self, client: Client, schema):
        by_uuid = client.get(reverse("api-1.0.0:get_schemas", args=[schema.id])).json()
        by_label = client.get(reverse("api-1.0.0:get_schema_by_label", args=[schema.label])).json()
        every = client.get(reverse("api-1.0.0:get_all_schemas")).json()
        assert by_uuid == by_label == every[0]
        assert _names(by_uuid) == ["SF_TOP", "colour", "note"]
        assert by_uuid[0]["children"][0]["children"][0]["options"][0]["value"] == "red"

    def test_an_unknown_form_is_not_found(self, client: Client, db):
        assert client.get(reverse("api-1.0.0:get_form", args=["nope"])).status_code == HTTPStatus.NOT_FOUND


@pytest.mark.django_db
class TestTheStructuredRead:
    def test_a_top_node_serves_the_structured_form(self, client: Client, tree):
        body = client.get(reverse("api-1.0.0:get_structured_form", args=[tree.id])).json()
        assert (body["key"], body["label"]) == (str(tree.id), "SF_TOP")
        (top,) = body["nodes"]
        colour, note = top["children"][0]["children"]
        assert (colour["props"]["name"], note["props"]["name"]) == ("colour", "note")


class TestOneDecision:
    """``node_output`` decides both views from the same values; no database needed."""

    def test_a_compiled_prop_is_in_the_formkit_view_only(self):
        out = node_output({"$formkit": "select", "name": "x"}, fields=StructuredFields(option_source=OPTION_SOURCE))
        assert out.formkit["options"] == "$ida(cycle)"
        assert "options" not in out.props
        assert out.literals == []

    def test_an_options_in_additional_props_does_not_beat_the_option_source(self):
        # FormKit gets the option source; the structured read must not show the other list.
        out = node_output(
            {"$formkit": "select", "name": "x"},
            fields=StructuredFields(option_source=OPTION_SOURCE),
            additional_props={"options": "$getoptions.other()"},
        )
        assert out.formkit["options"] == "$ida(cycle)"
        assert "options" not in out.props

    def test_an_option_group_holds_the_option_source(self):
        rows = [{"value": "red", "label": "red"}]
        out = node_output({"$formkit": "select", "name": "x"}, fields=StructuredFields(option_source=OPTION_SOURCE), group_options=rows)
        assert out.formkit["options"] == out.props["options"] == rows
        assert out.literals == ["option_source"]

    def test_a_literal_options_holds_the_option_source(self):
        out = node_output({"$formkit": "select", "options": "$x()"}, fields=StructuredFields(option_source=OPTION_SOURCE))
        assert out.formkit["options"] == out.props["options"] == "$x()"
        assert out.literals == ["option_source"]

    def test_without_options_neither_the_group_nor_the_source_is_used(self):
        out = node_output({"$formkit": "select"}, fields=StructuredFields(option_source=OPTION_SOURCE), group_options=[{"value": 1}], options=False)
        assert "options" not in out.formkit
        assert out.literals == []

    def test_an_empty_node_gets_its_default_type(self):
        assert node_output({}, fields=StructuredFields(), node_type="$el").formkit == {"$el": "span"}
        assert node_output({}, fields=StructuredFields(), node_type="$formkit").formkit == {"$formkit": "text"}


@pytest.mark.django_db
class TestEdges:
    def test_a_schema_id_wins_over_a_node_with_the_same_id(self, tree):
        schema = models.FormKitSchema.objects.create(label="SAME")
        same = _node(id=schema.id, label="other", node={"$formkit": "text", "name": "other"})
        FormComponents.objects.create(schema=schema, node=tree, order=1)
        assert form_read.find_form(str(same.id)).key == schema.id
        assert form_read.find_form(str(same.id)).nodes == [tree]

    def test_children_keep_their_options_when_the_parent_is_read_without(self, tree):
        # The admin's tree preview reads with options off and has always shown the children's options.
        (section,) = tree.get_node_values(recursive=True, options=False)["children"]
        assert [o["value"] for o in section["children"][0]["options"]] == ["red"]

    def test_a_node_with_nothing_in_it_reads_as_empty(self, db):
        empty = _node(node_type="$el", node={})
        assert empty.get_node_values() == {}
        assert structured_node(empty).props == {} and structured_node(empty).text is None

    def test_a_concern_is_listed_once(self):
        keys = {"label": {"key": "A"}, "placeholder": {"key": "B"}}
        out = node_output({"label": "x", "placeholder": "y"}, fields=StructuredFields(text_keys=keys))
        assert out.literals == ["text_keys"]


def _wide_form(fields: int) -> models.FormKitSchemaNode:
    """A top group, a section, and ``fields`` selects, each with its own option group."""
    top = _node(label=f"WIDE_{fields}", node={"$formkit": "group", "name": f"WIDE_{fields}"})
    section = _node(node={"$formkit": "group", "id": "section"})
    NodeChildren.objects.create(parent=top, child=section, order=1)
    for i in range(fields):
        group = models.OptionGroup.objects.create(group=f"g{fields}_{i}")
        models.Option.objects.create(group=group, value=f"v{i}")
        field_node = _node(node={"$formkit": "select", "name": f"f{i}"}, option_group=group)
        NodeChildren.objects.create(parent=section, child=field_node, order=i)
    NodeChildren.objects.create(parent=section, child=_node(node_type="text", text_content="Thanks"), order=fields)
    return top


def _naive(node: models.FormKitSchemaNode):
    """The form one node at a time, as the read worked before it loaded the tree."""
    values = node.get_node_values(recursive=False)
    children = [_naive(c) for c in node.children.order_by("nodechildren__order")]
    return {**values, "children": children} if children and isinstance(values, dict) else values


@pytest.mark.django_db
class TestLoadingTheTree:
    def _queries(self, top) -> int:
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            form = form_read.find_form(str(top.id))
            form_read.formkit_nodes(form)
            structured_form(form)
        return len(ctx.captured_queries)

    def test_the_query_count_does_not_grow_with_the_form(self, db):
        small, large = self._queries(_wide_form(3)), self._queries(_wide_form(30))
        assert small == large
        assert large <= 8

    def test_the_loaded_read_matches_reading_node_by_node(self, tree):
        nested = _node(node={"$formkit": "group", "name": "inner"})
        NodeChildren.objects.create(parent=tree, child=nested, order=2)
        NodeChildren.objects.create(parent=nested, child=_node(node={"$formkit": "text", "name": "deep"}), order=1)
        for top in (tree, _wide_form(4)):
            assert form_read.formkit_nodes(form_read.find_form(str(top.id))) == [_naive(top)]

    def test_a_tree_read_without_options_leaves_out_the_top_nodes_own(self, tree):
        (section,) = tree.children.all()
        colour = section.children.get(node__name="colour")
        assert "options" not in colour.get_node_values(recursive=True, options=False)
        assert colour.get_node_values(recursive=True)["options"][0]["value"] == "red"

    def test_loading_a_tree_with_a_loop_ends(self, tree):
        # Nothing stops a link that loops back; the load must still stop (the walk then fails, as it always did).
        (section,) = tree.children.all()
        NodeChildren.objects.create(parent=section, child=tree, order=99)
        form = form_read.load(tree.id, tree.label, [tree])
        assert [c.id for c in form.children[section.id]][-1] == tree.id
