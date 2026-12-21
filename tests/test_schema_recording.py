"""Design changes reach a schema event sink when one is set (north star F1 spike)."""

from __future__ import annotations

from collections import defaultdict

import pytest
from django.test import override_settings

from formkit_ninja import models
from formkit_ninja.schema_emit import SchemaChange, SchemaSnapshot, SchemaVersionMinted, apply_schema_events
from formkit_ninja.schema_recording import SCHEMA_EVENT_SINK_SETTING, recording_schema_changes
from formkit_ninja.schema_version import mint_schema_version

SINK = "tests.test_schema_recording.MemorySink"


class MemorySink:
    """A log kept in memory: every append is one entry, so a test can count them."""

    appends: dict[str, list[list]] = defaultdict(list)
    fail = False

    def recorded(self, form_type):
        return [e for batch in self.appends[form_type] for e in batch]

    def append(self, form_type, events):
        if MemorySink.fail:
            raise RuntimeError("log unavailable")
        self.appends[form_type].append(list(events))


@pytest.fixture
def sink():
    MemorySink.appends = defaultdict(list)
    MemorySink.fail = False
    with override_settings(**{SCHEMA_EVENT_SINK_SETTING: SINK}):
        yield MemorySink


def _form(name="FORM_A"):
    root = models.FormKitSchemaNode.objects.create(node_type="formkit", node={"$formkit": "group", "name": name})
    q1 = models.FormKitSchemaNode.objects.create(node_type="formkit", node={"$formkit": "text", "name": "q1", "label": "One"})
    models.NodeChildren.objects.create(parent=root, child=q1, order=0)
    return root, q1


def _keys(events):
    return [(type(e).__name__, getattr(e, "change", None), getattr(e, "key", None)) for e in events]


@pytest.mark.django_db
def test_no_sink_records_nothing(monkeypatch):
    from formkit_ninja import schema_recording

    def boom(*args, **kwargs):
        raise AssertionError("recorded with no sink set")

    monkeypatch.setattr(schema_recording, "record_schema_changes", boom)
    root, q1 = _form()
    q1.node = {**q1.node, "label": "Changed"}
    q1.save()
    models.NodeChildren.objects.filter(parent=root).delete()
    mint_schema_version("FORM_A", by="tester", reason="design save")


@pytest.mark.django_db
def test_each_write_outside_a_block_records_its_own_changes(sink):
    root, q1 = _form()
    # The top node alone is no form yet; linking its first question records the whole form.
    assert [_keys(batch) for batch in sink.appends["FORM_A"]] == [[("SchemaSnapshot", None, None)]]

    q1.node = {**q1.node, "label": "Changed"}
    q1.save()

    last = sink.appends["FORM_A"][-1]
    assert _keys(last) == [("SchemaChange", "changed", ("FORM_A", "q1"))]
    assert last[0].after.props["label"] == "Changed"


@pytest.mark.django_db
def test_a_block_records_each_form_once(sink):
    with recording_schema_changes():
        root, q1 = _form()
        for label in ("a", "b", "c"):
            q1.node = {**q1.node, "label": label}
            q1.save()
    assert len(sink.appends["FORM_A"]) == 1
    (snapshot,) = sink.appends["FORM_A"][0]
    assert isinstance(snapshot, SchemaSnapshot)
    assert {n.key: n.props.get("label") for n in snapshot.nodes}[("FORM_A", "q1")] == "c"


@pytest.mark.django_db
def test_a_sink_that_fails_undoes_the_whole_block(sink):
    root, q1 = _form()
    sink.fail = True
    with pytest.raises(RuntimeError, match="log unavailable"):
        with recording_schema_changes():
            q1.node = {**q1.node, "label": "Lost"}
            q1.save()
    q1.refresh_from_db()
    assert q1.node["label"] == "One"


@pytest.mark.django_db
def test_removing_a_child_records_it_removed(sink):
    root, q1 = _form()
    with recording_schema_changes():
        models.NodeChildren.objects.filter(parent=root, child=q1).delete()
    assert _keys(sink.appends["FORM_A"][-1]) == [("SchemaChange", "removed", ("FORM_A", "q1"))]


@pytest.mark.django_db
def test_an_option_label_change_reaches_the_form_that_uses_the_group(sink):
    root, q1 = _form()
    group = models.OptionGroup.objects.create(group="yesno_spike")
    yes = models.Option.objects.create(group=group, object_id=1, value="1")
    models.OptionLabel.objects.create(option=yes, lang="en", label="Yes")
    q2 = models.FormKitSchemaNode.objects.create(node_type="formkit", node={"$formkit": "select", "name": "q2"}, option_group=group)
    models.NodeChildren.objects.create(parent=root, child=q2, order=1)

    label = models.OptionLabel.objects.get(option=yes, lang="en")
    label.label = "Yes indeed"
    label.save()

    last = sink.appends["FORM_A"][-1]
    assert _keys(last) == [("SchemaChange", "changed", ("FORM_A", "q2"))]
    assert "Yes indeed" in str(last[0].after.props["options"])


@pytest.mark.django_db
def test_a_mint_is_appended_after_the_change_saved_with_it(sink):
    root, q1 = _form()
    with recording_schema_changes():
        q1.node = {**q1.node, "$formkit": "number"}
        q1.save()
        mint_schema_version("FORM_A", by="tester", reason="design save")
    last = sink.appends["FORM_A"][-1]
    assert [type(e) for e in last] == [SchemaChange, SchemaVersionMinted]
    assert last[1].version == 2


@pytest.mark.django_db
def test_a_mint_on_its_own_is_recorded(sink):
    _form()
    mint_schema_version("FORM_A", by="tester", reason="design save")
    assert [type(e) for e in sink.appends["FORM_A"][-1]] == [SchemaVersionMinted]


@pytest.mark.django_db
def test_a_mint_the_sink_refuses_is_undone(sink):
    _form()
    sink.fail = True
    with pytest.raises(RuntimeError):
        mint_schema_version("FORM_A", by="tester", reason="design save")
    assert not models.SchemaVersion.objects.filter(form_type="FORM_A").exists()


@pytest.mark.django_db
def test_a_change_made_with_no_sink_is_caught_up_by_the_next_one(sink):
    root, q1 = _form()
    with override_settings(**{SCHEMA_EVENT_SINK_SETTING: None}):
        q2 = models.FormKitSchemaNode.objects.create(node_type="formkit", node={"$formkit": "text", "name": "q2"})
        models.NodeChildren.objects.create(parent=root, child=q2, order=1)
    q1.node = {**q1.node, "label": "Later"}
    q1.save()
    # The next recorded write carries the missed change as well as its own, and nothing more.
    assert sorted(_keys(sink.appends["FORM_A"][-1])) == [
        ("SchemaChange", "added", ("FORM_A", "q2")),
        ("SchemaChange", "changed", ("FORM_A", "q1")),
    ]
    folded = {n.key for n in apply_schema_events(sink().recorded("FORM_A"), form_type="FORM_A")}
    assert ("FORM_A", "q2") in folded


@pytest.mark.django_db
def test_a_question_not_yet_in_a_form_makes_no_stream(sink):
    for _ in range(2):  # two leftover questions sharing a name are no trouble either
        models.FormKitSchemaNode.objects.create(node_type="formkit", node={"$formkit": "text", "name": "loose"})
    assert dict(sink.appends) == {}


@pytest.mark.django_db
def test_two_forms_with_one_name_are_skipped_with_a_warning(sink):
    from formkit_ninja.schema_recording import SchemaRecordingWarning

    root, q1 = _form()
    before = len(sink.appends["FORM_A"])
    with pytest.warns(SchemaRecordingWarning, match="more than one top node"):
        _form()
    assert len(sink.appends["FORM_A"]) == before


@pytest.mark.django_db
def test_a_group_inside_the_form_named_like_the_form_is_not_taken_for_it(sink):
    root, q1 = _form()
    inner = models.FormKitSchemaNode.objects.create(node_type="formkit", node={"$formkit": "group", "name": "FORM_A"})
    models.NodeChildren.objects.create(parent=root, child=inner, order=1)
    leaf = models.FormKitSchemaNode.objects.create(node_type="formkit", node={"$formkit": "text", "name": "deep"})
    models.NodeChildren.objects.create(parent=inner, child=leaf, order=0)
    folded = {n.key for n in apply_schema_events(sink().recorded("FORM_A"), form_type="FORM_A")}
    assert ("FORM_A", "FORM_A", "deep") in folded


@pytest.mark.django_db
def test_deleting_the_form_records_every_node_removed(sink):
    root, q1 = _form()
    before = len(sink.appends["FORM_A"])
    root.delete()  # its links go first, each recorded, then the node itself
    made = [e for batch in sink.appends["FORM_A"][before:] for e in batch]
    assert {(e.change, e.key) for e in made} == {("removed", ("FORM_A",)), ("removed", ("FORM_A", "q1"))}
    assert apply_schema_events(sink().recorded("FORM_A"), form_type="FORM_A") == []


@pytest.mark.django_db
def test_removing_the_last_question_is_recorded(sink):
    root, q1 = _form()
    models.NodeChildren.objects.filter(parent=root, child=q1).delete()
    assert _keys(sink.appends["FORM_A"][-1]) == [("SchemaChange", "removed", ("FORM_A", "q1"))]


@pytest.mark.django_db
def test_an_option_change_reaches_the_form_that_uses_the_group(sink):
    root, q1 = _form()
    group = models.OptionGroup.objects.create(group="colours_spike")
    models.Option.objects.create(group=group, object_id=1, value="red")
    q2 = models.FormKitSchemaNode.objects.create(node_type="formkit", node={"$formkit": "select", "name": "q2"}, option_group=group)
    models.NodeChildren.objects.create(parent=root, child=q2, order=1)

    models.Option.objects.create(group=group, object_id=2, value="blue")

    last = sink.appends["FORM_A"][-1]
    assert _keys(last) == [("SchemaChange", "changed", ("FORM_A", "q2"))]
    assert "blue" in str(last[0].after.props["options"])


@pytest.mark.django_db
def test_a_block_inside_a_block_records_once_at_the_outer_end(sink):
    root, q1 = _form()
    before = len(sink.appends["FORM_A"])
    with recording_schema_changes():
        with recording_schema_changes():
            q1.node = {**q1.node, "label": "inner"}
            q1.save()
        assert len(sink.appends["FORM_A"]) == before
        q1.node = {**q1.node, "label": "outer"}
        q1.save()
    assert len(sink.appends["FORM_A"]) == before + 1


@pytest.mark.django_db
def test_events_for_another_form_on_the_same_stream_are_ignored(sink):
    other = SchemaSnapshot(stream_path="schema/forma", form_type="FormA", nodes=())
    sink.appends["FORM_A"].append([other])
    _form()
    assert isinstance(sink.appends["FORM_A"][-1][0], SchemaSnapshot)
    assert sink.appends["FORM_A"][-1][0].form_type == "FORM_A"


@pytest.mark.django_db
def test_an_empty_leftover_named_like_the_form_does_not_stop_its_recording(sink):
    root, q1 = _form()
    models.FormKitSchemaNode.objects.create(node_type="formkit", node={"$formkit": "group", "name": "FORM_A"})
    q1.node = {**q1.node, "label": "Still recorded"}
    q1.save()
    assert _keys(sink.appends["FORM_A"][-1]) == [("SchemaChange", "changed", ("FORM_A", "q1"))]


@pytest.mark.django_db
def test_without_a_sink_deleting_links_stays_one_query(django_assert_num_queries):
    from django.db.models.signals import post_delete, pre_delete

    root, q1 = _form()
    # A delete receiver would make Django load and signal every row; none is connected without a sink.
    assert not pre_delete.has_listeners(models.NodeChildren)
    assert not post_delete.has_listeners(models.OptionLabel)
    with django_assert_num_queries(1):
        models.NodeChildren.objects.filter(parent=root).delete()


def test_setting_a_sink_connects_the_receivers_and_unsetting_it_disconnects_them():
    from django.db.models.signals import post_save

    assert not post_save.has_listeners(models.FormKitSchemaNode)
    with override_settings(**{SCHEMA_EVENT_SINK_SETTING: SINK}):
        assert post_save.has_listeners(models.FormKitSchemaNode)
    assert not post_save.has_listeners(models.FormKitSchemaNode)


def test_connecting_the_receivers_does_not_import_the_sink():
    # The sink is imported when a write is recorded, never while the receivers are connected, which
    # can happen while the application's own models are still loading.
    from django.db.models.signals import post_save

    with override_settings(**{SCHEMA_EVENT_SINK_SETTING: "no_such_module.Sink"}):
        assert post_save.has_listeners(models.FormKitSchemaNode)
