"""From 8.0 nothing writes the old history (pghistory), and what 7.x left there stays, read-only.

Up to 7.x a trigger copied every ``Submission`` and ``SeparatedSubmission`` row into its event
table on insert, update and delete (``tests/test_delete_events.py`` pinned that until 8.0). These
pin the other side: saves, edits, splits and deletes add nothing; the rows already there can still
be read but not changed; a host that asks for recording is told to stay on 7.3; and tests that need
an old row can still make one.
"""

import datetime
import uuid

import pytest
from django.db import IntegrityError, InternalError, transaction
from django.test import override_settings

from formkit_ninja.form_submission import old_history
from formkit_ninja.form_submission.models import SeparatedSubmission, Submission
from formkit_ninja.form_submission.sinks import NullSink


class RecordsElsewhere(NullSink):
    """A sink built on ``NullSink`` that keeps the events somewhere of its own."""

    def append(self, events, *, prior):
        pass


def _old_rows(model):
    return model.pgh_event_model.objects.all()  # type: ignore[attr-defined]


@pytest.fixture
def submission_with_a_repeater_row():
    row = uuid.uuid4()
    sub = Submission.objects.create(
        fields={"title": "before", "repeater": [{"uuid": str(row), "amount": 1}]},
        form_type="TestForm",
    )
    return sub, row


@pytest.mark.django_db
def test_saving_editing_and_deleting_writes_no_old_history(submission_with_a_repeater_row):
    """The change itself: the life of a submission and its derived rows leaves the old tables empty.

    Mutation (2026-12-12): keep ``submission``'s ``insert_insert`` trigger by deleting its
    ``RemoveTrigger`` from migration 0069 — the create errors, because the left-over trigger's write
    is refused by the read-only guard. (Changing only the model's decorator does nothing: the
    triggers come from the migrations.)
    """
    sub, _ = submission_with_a_repeater_row
    assert SeparatedSubmission.objects.filter(submission=sub).count() >= 2

    sub.fields = {"title": "after", "repeater": []}
    sub.status = Submission.Status.VERIFIED
    sub.save()
    SeparatedSubmission.objects.from_submission(sub)
    sub.delete()

    assert not _old_rows(Submission).exists()
    assert not _old_rows(SeparatedSubmission).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("model", [Submission, SeparatedSubmission])
def test_the_old_tables_refuse_inserts_edits_and_deletes(model, submission_with_a_repeater_row):
    """What a consumer reads in the old tables is what 7.x left: no write gets through.

    Mutation (2026-12-12): drop ``meta=old_history.event_model_meta()`` from ``Submission``'s
    decorator — the ``[Submission]`` case fails.
    """
    sub, _ = submission_with_a_repeater_row
    obj = sub if model is Submission else SeparatedSubmission.objects.filter(submission=sub).first()
    event = old_history.add_old_history_row(obj, "update")

    for write in (
        lambda: _old_rows(model).create(pgh_label="update", pgh_obj=obj, **_snapshot(obj)),
        lambda: _old_rows(model).filter(pk=event.pk).update(pgh_label="delete"),
        lambda: _old_rows(model).filter(pk=event.pk).delete(),
    ):
        with pytest.raises((InternalError, IntegrityError), match="old_history_is_read_only"):
            with transaction.atomic():
                write()

    assert list(_old_rows(model).values_list("pgh_label", flat=True)) == ["update"]


def _snapshot(obj) -> dict:
    tracked = {f.attname for f in obj._meta.fields}
    return {f.attname: getattr(obj, f.attname) for f in obj.pgh_event_model._meta.fields if not f.name.startswith("pgh_") and f.attname in tracked}


@pytest.mark.django_db
def test_an_old_row_reads_as_it_did(submission_with_a_repeater_row):
    """The rows stay readable through the same model and the same reverse name, ``events``, a reader
    used under 7.x, with their labels still registered."""
    sub, _ = submission_with_a_repeater_row
    old_history.add_old_history_row(sub, "insert")

    (row,) = sub.events.all()  # type: ignore[attr-defined]
    assert row.pgh_label == "insert"
    assert row.fields["title"] == "before"
    assert row.form_type == "TestForm"
    assert str(row.pgh_obj_id) == str(sub.pk)


@pytest.mark.django_db
def test_add_old_history_row_snapshots_the_instance_and_can_be_dated(submission_with_a_repeater_row):
    """The helper for tests that read the old history: it writes what the trigger would have, with
    the time it is told, and warns that it goes with the tables.

    Mutation (2026-12-12): skip the ``at`` update in ``add_old_history_row`` — fails, the stored time is
    now, not 2024.
    """
    sub, _ = submission_with_a_repeater_row
    sub.fields = {**sub.fields, "title": "edited"}
    when = datetime.datetime(2024, 3, 1, tzinfo=datetime.timezone.utc)

    with pytest.warns(old_history.OldHistoryPendingDeprecationWarning):
        event = old_history.add_old_history_row(sub, "update", at=when)

    stored = _old_rows(Submission).get(pk=event.pk)
    assert stored.fields["title"] == "edited"
    assert stored.pgh_created_at == when == event.pgh_created_at


def test_asking_for_recording_is_a_configuration_error():
    """Turning recording on is not a lever in 8.0: the check says to stay on 7.3.

    Mutation (2026-12-12): make ``check_recording_setting`` ignore the setting — this fails.
    """
    with override_settings(FORMKIT_NINJA_PGHISTORY_RECORDING=True):
        (error,) = old_history.check_recording_setting()
    assert error.id == "formkit_ninja.E001"
    assert "7.3" in error.hint

    with override_settings(FORMKIT_NINJA_PGHISTORY_RECORDING=False):
        assert old_history.check_recording_setting() == []
    assert old_history.check_recording_setting() == []


def test_the_check_is_registered():
    """Both checks run with ``manage.py check`` and at startup, not only when called.

    Mutation (2026-12-12, review round 1): dropping W001's ``@checks.register()`` fails this.
    """
    from django.core import checks

    registered = checks.registry.registry.get_checks()
    assert old_history.check_recording_setting in registered
    assert old_history.check_some_history_is_recorded in registered


def test_a_host_that_records_no_events_is_warned_it_now_has_no_history():
    """With the old history stopped, a host whose sink is ``NullSink`` records nothing at all.

    Mutation (2026-12-12): make ``check_some_history_is_recorded`` return ``[]`` — this fails.
    Mutation (2026-12-12, review round 1): an ``issubclass`` test in place of ``is NullSink`` fails on the
    subclass; catching ``KeyError`` in place of ``ImportError`` fails on the wrong path.
    """
    with override_settings(FORMKIT_NINJA_SUBMISSION_EVENT_SINK="formkit_ninja.form_submission.sinks.NullSink"):
        (warning,) = old_history.check_some_history_is_recorded()
    assert warning.id == "formkit_ninja.W001"
    assert "7.3" in warning.hint

    with override_settings(FORMKIT_NINJA_SUBMISSION_EVENT_SINK="formkit_ninja.form_submission.sinks.TableSink"):
        assert old_history.check_some_history_is_recorded() == []
    with override_settings(FORMKIT_NINJA_SUBMISSION_EVENT_SINK="tests.test_old_history.RecordsElsewhere"):
        assert old_history.check_some_history_is_recorded() == [], "a subclass that records is not warned"
    with override_settings(FORMKIT_NINJA_SUBMISSION_EVENT_SINK="no.such.Sink"):
        assert old_history.check_some_history_is_recorded() == [], "a wrong path is not this check's to report"
    assert old_history.check_some_history_is_recorded() == []


@pytest.mark.django_db
def test_deleting_rows_that_have_old_history_leaves_it_in_place(submission_with_a_repeater_row):
    """A submission, and a split row the splitter removes, can still be deleted when old rows point at
    them: the old rows do not cascade and hold no database constraint, so the read-only guard is never
    asked to delete anything, and the old rows outlive what they describe.

    Mutation (2026-12-12): give ``pgh_obj`` on the Submission old-history model a real foreign key with
    ``on_delete=CASCADE`` — the delete hits the read-only guard and this fails.
    """
    sub, row = submission_with_a_repeater_row
    repeater_row = SeparatedSubmission.objects.get(submission=sub, pk=row)
    old_history.add_old_history_row(sub, "insert")
    old_history.add_old_history_row(repeater_row, "insert")

    sub.fields = {"title": "before", "repeater": []}
    sub.save()
    SeparatedSubmission.objects.from_submission(sub)
    assert not SeparatedSubmission.objects.filter(pk=row).exists()

    key = sub.pk
    sub.delete()

    assert not Submission.objects.filter(pk=key).exists()
    assert [str(r.pgh_obj_id) for r in _old_rows(Submission)] == [str(key)]
    assert [str(r.pgh_obj_id) for r in _old_rows(SeparatedSubmission)] == [str(row)]
