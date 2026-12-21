"""Bulk writes on submissions can be recorded or refused (north star F6 spike).

By default ``update()``, ``bulk_update()`` and ``bulk_create()`` record nothing, as before; the
history then needs a reset. ``FORMKIT_NINJA_SUBMISSION_BULK_WRITES`` can make them record each row's
events, so the history still folds to the rows, or refuse them.
"""

from __future__ import annotations

import uuid

import pytest
from django.test import override_settings

from formkit_ninja.form_submission.events import SubmissionState, fold
from formkit_ninja.form_submission.models import Submission, SubmissionEventRecord
from formkit_ninja.form_submission.querysets import BULK_WRITES_SETTING, BulkWriteRefused


def _history(key) -> list[dict]:
    return [r.event for r in SubmissionEventRecord.objects.filter(submission=key).order_by("id")]


def _folds_to_the_row(key) -> bool:
    return fold(_history(key)) == SubmissionState.of(Submission.objects.get(pk=key))


@pytest.fixture
def two():
    return [Submission.objects.create(form_type="BulkForm", fields={"title": f"t{i}"}) for i in range(2)]


@pytest.mark.django_db
def test_by_default_an_update_records_nothing(two):
    before = SubmissionEventRecord.objects.count()
    Submission.objects.filter(form_type="BulkForm").update(status=Submission.Status.VERIFIED)
    assert SubmissionEventRecord.objects.count() == before
    assert not _folds_to_the_row(two[0].pk)


@pytest.mark.django_db
@override_settings(**{BULK_WRITES_SETTING: "record"})
def test_a_recorded_update_records_one_edit_per_row_and_the_history_folds_to_the_rows(two):
    counts = {s.pk: len(_history(s.pk)) for s in two}
    assert Submission.objects.filter(form_type="BulkForm").update(status=Submission.Status.VERIFIED) == 2
    for sub in two:
        history = _history(sub.pk)
        assert len(history) == counts[sub.pk] + 1
        assert _folds_to_the_row(sub.pk)
    # One bulk write, one correlation.
    assert len({_history(s.pk)[-1]["context"]["correlation"] for s in two}) == 1


@pytest.mark.django_db
@override_settings(**{BULK_WRITES_SETTING: "record"})
def test_a_recorded_bulk_update_folds_to_the_rows(two):
    for sub in two:
        sub.fields = {"title": "changed"}
    counts = {s.pk: len(_history(s.pk)) for s in two}
    Submission.objects.bulk_update(two, ["fields"])
    for sub in two:
        # Exactly one edit per row: Django's bulk_update writes through update(), which records.
        assert [e["type"] for e in _history(sub.pk)[counts[sub.pk] :]] == ["submission:edit"]
        assert _folds_to_the_row(sub.pk)


@pytest.mark.django_db
@override_settings(**{BULK_WRITES_SETTING: "record"})
def test_a_recorded_bulk_create_starts_each_history_with_a_create():
    made = Submission.objects.bulk_create([Submission(form_type="BulkForm", fields={"title": "new"}) for _ in range(3)])
    for sub in made:
        (create,) = _history(sub.pk)
        assert create["type"] == "submission:create"
        assert _folds_to_the_row(sub.pk)


@pytest.mark.django_db
@override_settings(**{BULK_WRITES_SETTING: "record"})
def test_a_recorded_update_that_matches_nothing_records_nothing(two):
    before = SubmissionEventRecord.objects.count()
    assert Submission.objects.filter(pk=uuid.uuid4()).update(status=Submission.Status.VERIFIED) == 0
    assert SubmissionEventRecord.objects.count() == before


@pytest.mark.django_db
@override_settings(**{BULK_WRITES_SETTING: "refuse"})
def test_refused_bulk_writes_raise_and_write_nothing(two):
    with pytest.raises(BulkWriteRefused, match="update"):
        Submission.objects.filter(form_type="BulkForm").update(status=Submission.Status.VERIFIED)
    assert set(Submission.objects.values_list("status", flat=True)) == {Submission.Status.NEW}
    with pytest.raises(BulkWriteRefused, match="bulk_create"):
        Submission.objects.bulk_create([Submission(form_type="BulkForm", fields={})])
    with pytest.raises(BulkWriteRefused, match="bulk_update"):
        Submission.objects.bulk_update(two, ["status"])
    assert Submission.objects.count() == 2


@pytest.mark.django_db
@override_settings(**{BULK_WRITES_SETTING: "refuse"})
def test_save_and_delete_still_work_when_bulk_writes_are_refused(two):
    two[0].fields = {"title": "saved"}
    two[0].save()
    Submission.objects.filter(pk=two[1].pk).delete()
    assert _folds_to_the_row(two[0].pk)


@pytest.mark.django_db
@override_settings(**{BULK_WRITES_SETTING: "sometimes"})
def test_an_unknown_value_is_refused(two):
    with pytest.raises(ValueError, match="sometimes"):
        Submission.objects.filter(form_type="BulkForm").update(status=Submission.Status.VERIFIED)


@pytest.mark.django_db
@override_settings(**{BULK_WRITES_SETTING: "record"})
def test_an_update_from_inside_a_save_of_the_same_submission_is_left_to_that_save():
    from django.db.models.signals import post_save

    def verify(sender, instance, created, **kwargs):
        if created:
            Submission.objects.filter(pk=instance.pk).update(status=Submission.Status.VERIFIED)

    post_save.connect(verify, sender=Submission, dispatch_uid="test_bulk_writes_verify")
    try:
        sub = Submission.objects.create(form_type="BulkForm", fields={"title": "t"})
    finally:
        post_save.disconnect(sender=Submission, dispatch_uid="test_bulk_writes_verify")
    # The save records once, from nothing to the row as its receiver left it.
    assert [e["type"] for e in _history(sub.pk)] == ["submission:create"]
    assert _folds_to_the_row(sub.pk)


@pytest.mark.django_db
@override_settings(**{BULK_WRITES_SETTING: "record"})
def test_a_recorded_update_keeps_djangos_refusals(two):
    from django.db.utils import NotSupportedError

    with pytest.raises(TypeError, match="slice"):
        Submission.objects.all()[:1].update(status=Submission.Status.VERIFIED)
    qs = Submission.objects.filter(form_type="BulkForm")
    with pytest.raises(NotSupportedError):
        qs.union(qs).update(status=Submission.Status.VERIFIED)
    assert set(Submission.objects.values_list("status", flat=True)) == {Submission.Status.NEW}
