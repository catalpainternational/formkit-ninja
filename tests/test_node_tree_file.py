"""A form's node tree exported to a file and loaded back (``formkit_ninja.services.node_tree_file``)."""

# ruff: noqa: F401 F811

import json
import uuid

import pytest

from formkit_ninja import models
from formkit_ninja.services.node_tree_file import LEFT_OUT, export_node_tree, load_node_tree, node_tree_json

from .fixtures import tf_611_in_db


def _node(name: str, formkit: str = "text", **fields) -> models.FormKitSchemaNode:
    return models.FormKitSchemaNode.objects.create(node_type="$formkit", node={"$formkit": formkit, "name": name}, **fields)


def _link(parent, child) -> None:
    """Append ``child`` to ``parent``'s children (the database picks the order)."""
    models.NodeChildren.objects.create(parent=parent, child=child)


@pytest.fixture
def tree():
    """root -> (a, inner -> (b, c)), with a label on ``a``."""
    root = _node("root", "group")
    a = _node("a", label="First")
    inner = _node("inner", "group")
    b = _node("b")
    c = _node("c")
    _link(root, a)
    _link(root, inner)
    _link(inner, b)
    _link(inner, c)
    return {"root": root, "a": a, "inner": inner, "b": b, "c": c}


def _children(parent) -> list[str]:
    return [str(i) for i in models.NodeChildren.objects.filter(parent=parent).order_by("order").values_list("child_id", flat=True)]


@pytest.mark.django_db
def test_export_holds_the_whole_tree_and_nothing_else(tree):
    _node("outside")
    data = export_node_tree(tree["root"].pk)
    assert data["root"] == str(tree["root"].pk)
    assert {n["id"] for n in data["nodes"]} == {str(n.pk) for n in tree.values()}
    assert data["children"] == {
        str(tree["root"].pk): [str(tree["a"].pk), str(tree["inner"].pk)],
        str(tree["inner"].pk): [str(tree["b"].pk), str(tree["c"].pk)],
    }


@pytest.mark.django_db
def test_export_is_sorted_and_leaves_out_what_changes_on_every_save(tree):
    data = export_node_tree(tree["root"].pk)
    assert [n["id"] for n in data["nodes"]] == sorted(n["id"] for n in data["nodes"])
    for node in data["nodes"]:
        assert not set(LEFT_OUT) & set(node)
    assert {"label", "node", "is_active", "node_type"} <= set(data["nodes"][0])


@pytest.mark.django_db
def test_saving_a_node_unchanged_does_not_change_the_file(tree):
    before = node_tree_json(tree["root"].pk)
    tree["a"].save()
    assert node_tree_json(tree["root"].pk) == before
    assert before.endswith("}\n")
    first = json.loads(before)["nodes"][0]
    assert list(first) == sorted(first)
    assert json.loads(before) == export_node_tree(tree["root"].pk)


@pytest.mark.django_db
def test_load_puts_back_edits_order_and_links(tree):
    data = export_node_tree(tree["root"].pk)
    models.FormKitSchemaNode.objects.filter(pk=tree["a"].pk).update(label="Edited")
    models.NodeChildren.objects.filter(parent=tree["inner"], child=tree["c"]).update(order=1)
    models.NodeChildren.objects.filter(parent=tree["root"], child=tree["a"]).delete()
    _link(tree["inner"], _node("added"))

    assert load_node_tree(data) == 5
    assert export_node_tree(tree["root"].pk) == data
    assert models.FormKitSchemaNode.objects.get(pk=tree["a"].pk).label == "First"
    assert _children(tree["inner"]) == [str(tree["b"].pk), str(tree["c"].pk)]


@pytest.mark.django_db
def test_load_leaves_everything_outside_the_file_alone(tree):
    data = export_node_tree(tree["root"].pk)
    other = _node("other", "group")
    kept = _node("kept")
    _link(other, kept)
    # A changed child list in the tree, so the load really rewrites links.
    models.NodeChildren.objects.filter(parent=tree["inner"], child=tree["c"]).delete()
    active_before = models.FormKitSchemaNode.objects.filter(is_active=True).count()

    load_node_tree(data)

    assert _children(tree["inner"]) == [str(tree["b"].pk), str(tree["c"].pk)]
    assert models.FormKitSchemaNode.objects.filter(is_active=True).count() == active_before
    assert _children(other) == [str(kept.pk)]


@pytest.mark.django_db
def test_loading_an_unchanged_file_writes_nothing(tree):
    """Devices re-download every node whose change counter moves, so an unchanged node is not written."""
    data = json.loads(node_tree_json(tree["root"].pk))  # through the file text, as a real load is
    counters = dict(models.FormKitSchemaNode.objects.values_list("pk", "track_change"))
    load_node_tree(data)
    assert dict(models.FormKitSchemaNode.objects.values_list("pk", "track_change")) == counters


@pytest.mark.django_db
def test_a_protected_node_can_be_loaded_over_when_unchanged(tree):
    models.FormKitSchemaNode.objects.filter(pk=tree["b"].pk).update(protected=True)
    data = export_node_tree(tree["root"].pk)
    models.FormKitSchemaNode.objects.filter(pk=tree["a"].pk).update(label="Edited")
    load_node_tree(data)
    assert models.FormKitSchemaNode.objects.get(pk=tree["a"].pk).label == "First"


@pytest.mark.django_db
def test_load_creates_a_tree_the_database_does_not_have(tree):
    data = export_node_tree(tree["root"].pk)
    text = json.dumps(data)
    for node in data["nodes"]:
        text = text.replace(node["id"], str(uuid.uuid4()))
    copy = json.loads(text)
    copy["nodes"].sort(key=lambda node: node["id"])

    assert load_node_tree(copy) == 5
    assert export_node_tree(copy["root"]) == copy


@pytest.mark.django_db
def test_load_keeps_the_created_time_of_a_node_it_updates(tree):
    data = export_node_tree(tree["root"].pk)
    created = models.FormKitSchemaNode.objects.get(pk=tree["a"].pk).created
    # Changed, so the load really writes this node.
    models.FormKitSchemaNode.objects.filter(pk=tree["a"].pk).update(label="Edited")
    load_node_tree(data)
    reloaded = models.FormKitSchemaNode.objects.get(pk=tree["a"].pk)
    assert reloaded.label == "First"
    assert reloaded.created == created


@pytest.mark.django_db
def test_a_file_that_turns_a_one_into_true_is_loaded(tree):
    """Python counts ``True == 1``; the loader must not take that edit for no change."""
    models.FormKitSchemaNode.objects.filter(pk=tree["a"].pk).update(node={"$formkit": "text", "name": "a", "x": 1})
    data = export_node_tree(tree["root"].pk)
    next(n for n in data["nodes"] if n["id"] == str(tree["a"].pk))["node"]["x"] = True
    load_node_tree(data)
    assert models.FormKitSchemaNode.objects.get(pk=tree["a"].pk).node["x"] is True


@pytest.mark.django_db
def test_load_writes_rows_as_exported_without_save(tree):
    """``FormKitSchemaNode.save()`` rewrites some columns; a load must not, or the file and the database drift."""
    data = export_node_tree(tree["root"].pk)
    a = next(n for n in data["nodes"] if n["id"] == str(tree["a"].pk))
    a["pydantic_field_type"] = None
    load_node_tree(data)
    assert models.FormKitSchemaNode.objects.get(pk=tree["a"].pk).pydantic_field_type is None


@pytest.mark.django_db
def test_a_real_form_round_trips(tf_611_in_db):
    root = tf_611_in_db.nodes.first()
    text = node_tree_json(root.pk)
    assert len(json.loads(text)["nodes"]) > 10
    load_node_tree(json.loads(text))
    assert node_tree_json(root.pk) == text


@pytest.mark.django_db
def test_export_refuses_a_node_with_an_option_group(tree):
    group = models.OptionGroup.objects.create(group="colours")
    models.FormKitSchemaNode.objects.filter(pk=tree["b"].pk).update(option_group=group)
    with pytest.raises(ValueError, match=str(tree["b"].pk)):
        export_node_tree(tree["root"].pk)


@pytest.mark.django_db
def test_export_of_a_missing_node_says_so():
    missing = uuid.uuid4()
    with pytest.raises(models.FormKitSchemaNode.DoesNotExist, match=str(missing)):
        export_node_tree(missing)


@pytest.mark.django_db
def test_the_commands_write_and_read_the_same_file(tree, tmp_path):
    from django.core.management import call_command

    path = tmp_path / "form.json"
    call_command("export_node_tree", str(tree["root"].pk), "--output", str(path))
    assert path.read_text() == node_tree_json(tree["root"].pk)
    models.FormKitSchemaNode.objects.filter(pk=tree["a"].pk).update(label="Edited")
    call_command("load_node_tree", str(path))
    assert models.FormKitSchemaNode.objects.get(pk=tree["a"].pk).label == "First"
