"""
Custom querysets for Submission annotations.

Provides efficient annotations for:
- Import failure detection (latest SeparatedSubmissionImport per SeparatedSubmission)
- Unresolved flag detection and JSON aggregation

Requires PostgreSQL: uses JSONBAgg and JSONObject (django.contrib.postgres).
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import TypeVar

from django.contrib.postgres.aggregates import JSONBAgg
from django.db import models, transaction
from django.db.models import Case, Exists, OuterRef, Subquery, Value, When
from django.db.models.deletion import Collector
from django.db.models.functions import JSONObject

_QS = TypeVar("_QS", bound=models.QuerySet)


def _unresolved_flags(outer_ref_path: str) -> Exists:
    """
    ``Exists`` over the unresolved flags of the row being annotated.

    ``outer_ref_path`` is the lookup from Flag to that row —
    ``separated_submission__submission`` from a Submission,
    ``separated_submission`` from a SeparatedSubmission.
    """
    from formkit_ninja.form_submission.models import Flag

    return Exists(Flag.objects.filter(**{outer_ref_path: OuterRef("pk")}, resolved_at__isnull=True))


def _latest_import_success() -> Subquery:
    """Whether the most recent import attempt on a ``SeparatedSubmission`` succeeded.

    Written once because it was written twice, in two spellings, with nothing asserting the
    two agreed. Issue #86 is the argument: when they drift, the banner telling someone their
    form failed and the tool that repairs failed forms disagree about which submissions are
    broken.

    ``OuterRef("pk")`` is the ``SeparatedSubmission`` in both callers — directly for
    :class:`SeparatedSubmissionQuerySet`, and inside the correlated subquery over sibling
    rows for :class:`SubmissionQuerySet` — so one expression serves both.

    **The tiebreak matters, and not for the reason it first appears to.** Ordering by
    ``created`` alone leaves the answer to the plan whenever two records share an instant,
    and "did this import fail?" can then differ between queries over unchanged data. Both
    earlier copies ordered that way.

    The tie does **not** come from the field default, which was the first explanation here
    and is wrong. Measured on this machine: 20,000 instances constructed back to back gave
    zero adjacent ties, because building a model costs more than the clock's tick — while
    bare ``timezone.now()`` in a loop ties about a third of the time. So the default is
    safe on a clock this fine, and the tie arrives when a **caller supplies** ``created``:
    a sweep reusing one ``timezone.now()`` across a batch, a data migration, a fixture load.
    A coarser platform clock would reopen the default path too.

    Measured on Postgres with ``sepsubimport_latest_idx`` in place: removing ``-pk`` changes
    nothing, because that index is itself ordered ``(submission, created DESC, id DESC)`` and
    the planner reads the tie out of it. Removing **both** turns the tests below red. So the
    clause is redundant here and is kept anyway: it is what makes the ordering total without
    depending on an index existing, being chosen, or being the same shape on another
    backend. The index is for speed; this is for the answer.
    """
    from formkit_ninja.form_submission.models import SeparatedSubmissionImport

    return Subquery(SeparatedSubmissionImport.objects.filter(submission=OuterRef("pk")).order_by("-created", "-pk").values("success")[:1])


#: What ``update()``, ``bulk_update()`` and ``bulk_create()`` on submissions do about their events.
#: ``"allow"`` (the default): write and record nothing, as up to now; the history then needs a
#: ``record_reset`` (see ``docs/submission_architecture.md``). ``"record"``: record each row's events,
#: as a ``save()`` would, in the same transaction. ``"refuse"``: raise :class:`BulkWriteRefused`.
BULK_WRITES_SETTING = "FORMKIT_NINJA_SUBMISSION_BULK_WRITES"
ALLOW, RECORD, REFUSE = "allow", "record", "refuse"


class BulkWriteRefused(RuntimeError):
    """A write that would skip a submission's events, refused because the settings say so."""


def bulk_writes() -> str:
    from django.conf import settings

    value = getattr(settings, BULK_WRITES_SETTING, ALLOW)
    if value not in (ALLOW, RECORD, REFUSE):
        raise ValueError(f"{BULK_WRITES_SETTING} is {value!r}; it must be {ALLOW!r}, {RECORD!r} or {REFUSE!r}")
    return value


def refuse_if_asked(write: str) -> None:
    if bulk_writes() == REFUSE:
        raise BulkWriteRefused(f"Submission {write} records no events, and {BULK_WRITES_SETTING} is {REFUSE!r}: save each submission, or set it to {RECORD!r}")


@contextmanager
def _recording(using):
    """One transaction and one ``correlation`` for a bulk write's events, as for ``delete``."""
    from formkit_ninja.form_submission.events import context, current_context

    with transaction.atomic(using=using), context(correlation=current_context().get("correlation") or str(uuid.uuid4())):
        yield


def _record_rows(model, using, pks, write):
    """Run ``write`` and record, for each of ``pks``, the events between its row before and after it."""
    from formkit_ninja.form_submission.events import SubmissionState
    from formkit_ninja.form_submission.models import _writes_in_progress
    from formkit_ninja.form_submission.sinks import record_events

    rows = model._base_manager.using(using)
    before = {str(row.pk): SubmissionState.of(row) for row in rows.select_for_update().filter(pk__in=pks)}
    result = write()
    after = {str(row.pk): SubmissionState.of(row) for row in rows.filter(pk__in=pks)}
    in_progress = _writes_in_progress.get()
    for key in sorted({str(pk) for pk in pks}):
        if key not in in_progress:
            record_events(before.get(key), after.get(key))
    return result


class SubmissionQuerySet(models.QuerySet):
    """
    Custom queryset for Submission with annotation helpers.

    Usage:
        Submission.objects.with_import_failure()
        Submission.objects.with_unresolved_flags()
        Submission.objects.with_import_failure().with_unresolved_flags()
    """

    def delete(self):
        """Delete the rows and record one ``submission:delete`` per row, in the same transaction.

        Django's ``QuerySet.delete()`` never calls ``Submission.delete()``, and the admin's "delete
        selected" uses it, so without this a bulk delete would record nothing.
        The rows are read and locked first, then deleted, then each delete goes to the sink with the
        current context, so it says who deleted them only where the application has set an actor;
        all of them share one ``correlation`` unless the context already sets one.
        A row whose own ``save()`` or ``delete()`` is recording it right now (this is a receiver of
        that write) is left to that write to record. ``update()``, ``bulk_create`` and
        ``bulk_update`` are recorded only when :data:`BULK_WRITES_SETTING` says so.
        """
        from formkit_ninja.form_submission.events import SubmissionState, context, current_context
        from formkit_ninja.form_submission.models import _writes_in_progress
        from formkit_ninja.form_submission.sinks import record_events

        # Django's own refusals, kept because the rows below are deleted through a new queryset.
        self._not_support_combined_queries("delete")
        if self.query.is_sliced:
            raise TypeError("Cannot use 'limit' or 'offset' with delete().")
        if self.query.distinct_fields:
            raise TypeError("Cannot call delete() after .distinct(*fields).")
        if self._fields is not None:
            raise TypeError("Cannot call delete() after .values() or .values_list()")

        writing = self._chain()
        writing._for_write = True
        using = writing.db
        in_progress = _writes_in_progress.get()
        with transaction.atomic(using=using), context(correlation=current_context().get("correlation") or str(uuid.uuid4())):
            rows = self.model._base_manager.using(using)
            stored = list(rows.select_for_update().filter(pk__in=self.values("pk")).order_by("pk"))
            # Delete exactly the rows locked and recorded. Filtering ``self`` again would see
            # whatever another connection committed since, and delete a row with no event or
            # record a delete for a row that stays.
            collector = Collector(using=using, origin=self)
            collector.collect(rows.filter(pk__in=[row.pk for row in stored]))
            result = collector.delete()
            self._result_cache = None
            for row in stored:
                if str(row.pk) not in in_progress:
                    record_events(SubmissionState.of(row), None)
        return result

    delete.alters_data = True  # type: ignore[attr-defined]
    delete.queryset_only = True  # type: ignore[attr-defined]

    def _write_db(self) -> str:
        """The database a write through this queryset goes to, as Django's own ``update()`` picks it."""
        writing = self._chain()  # type: ignore[attr-defined]
        writing._for_write = True
        return writing.db

    def update(self, **kwargs):
        """``QuerySet.update()``, which by default records nothing; see :data:`BULK_WRITES_SETTING`."""
        if bulk_writes() == ALLOW:
            return super().update(**kwargs)
        refuse_if_asked("update()")
        self._not_support_combined_queries("update")
        if self.query.is_sliced:
            raise TypeError("Cannot update a query once a slice has been taken.")
        using = self._write_db()
        rows = self.model._base_manager.using(using)
        with _recording(using):
            # Update exactly the rows locked and recorded, as ``delete`` does.
            pks = list(rows.select_for_update().filter(pk__in=self.values("pk")).order_by("pk").values_list("pk", flat=True))
            return _record_rows(self.model, using, pks, lambda: rows.filter(pk__in=pks).update(**kwargs))

    update.alters_data = True  # type: ignore[attr-defined]

    def bulk_update(self, objs, fields, batch_size=None):
        """``QuerySet.bulk_update()``, which by default records nothing; see :data:`BULK_WRITES_SETTING`."""
        if bulk_writes() == ALLOW:
            return super().bulk_update(objs, fields, batch_size=batch_size)
        refuse_if_asked("bulk_update()")
        # Django's ``bulk_update`` writes through ``self.filter(...).update()``, which is ``update()`` above
        # and records each batch's rows; recording here as well would record every change twice.
        with _recording(self._write_db()):
            return super().bulk_update(objs, fields, batch_size=batch_size)

    bulk_update.alters_data = True  # type: ignore[attr-defined]

    def bulk_create(self, objs, *args, **kwargs):
        """``QuerySet.bulk_create()``, which by default records nothing; see :data:`BULK_WRITES_SETTING`."""
        if bulk_writes() == ALLOW:
            return super().bulk_create(objs, *args, **kwargs)
        refuse_if_asked("bulk_create()")
        objs = list(objs)
        using = self._write_db()
        with _recording(using):
            pks = [obj.pk for obj in objs]
            return _record_rows(self.model, using, pks, lambda: super(SubmissionQuerySet, self).bulk_create(objs, *args, **kwargs))

    bulk_create.alters_data = True  # type: ignore[attr-defined]

    def with_import_failure(self: _QS) -> _QS:
        """
        Annotate each Submission with ``has_import_failure`` (bool).

        ``True`` when **any** related SeparatedSubmission has a latest
        SeparatedSubmissionImport where ``success=False``.
        """
        from formkit_ninja.form_submission.models import SeparatedSubmission

        # SeparatedSubmissions whose latest import failed
        failed_subs = SeparatedSubmission.objects.filter(submission=OuterRef("pk")).annotate(latest_success=_latest_import_success()).filter(latest_success=False)

        return self.annotate(has_import_failure=Exists(failed_subs))

    def with_has_unresolved_flags(self: _QS) -> _QS:
        """
        Annotate each Submission with ``has_unresolved_flags`` (bool) only.

        The cheap half of :meth:`with_unresolved_flags`. Callers that just need
        the boolean — a list column, a filter, an ordering — should use this:
        the JSON aggregate is a correlated per-row subquery, and paying for it
        to render a yes/no tick is pure waste.
        """
        return self.annotate(has_unresolved_flags=_unresolved_flags("separated_submission__submission"))

    def with_unresolved_flags(self: _QS) -> _QS:
        """
        Annotate each Submission with:

        - ``has_unresolved_flags`` (bool) — True if any unresolved Flag exists
        - ``unresolved_flags_json`` (JSON array) — ``[{"flag_type", "message", "severity", "params"}, ...]``
          Ordered by flag ``created`` descending (newest first). When there are no
          unresolved flags, ``unresolved_flags_json`` is ``None`` (not ``[]``).

        Need only the boolean? Use :meth:`with_has_unresolved_flags`.
        """
        from formkit_ninja.form_submission.models import Flag

        flags_json = (
            Flag.objects.filter(
                separated_submission__submission=OuterRef("pk"),
                resolved_at__isnull=True,
            )
            .order_by()  # clear default ordering
            .values("separated_submission__submission")  # grouping key
            .annotate(
                flags=JSONBAgg(
                    JSONObject(
                        flag_type="flag_type",
                        message="message",
                        severity="severity",
                        params="params",
                    ),
                    order_by="-created",
                )
            )
            .values("flags")[:1]
        )

        return self.annotate(
            has_unresolved_flags=_unresolved_flags("separated_submission__submission"),
            unresolved_flags_json=Subquery(flags_json),
        )


class SeparatedSubmissionQuerySet(models.QuerySet):
    """
    Custom queryset for SeparatedSubmission with annotation helpers.

    Usage:
        SeparatedSubmission.objects.with_import_failure()
        SeparatedSubmission.objects.with_unresolved_flags()
        SeparatedSubmission.objects.with_import_failure().with_unresolved_flags()
        SeparatedSubmission.objects.filter(repeater_parent=row).in_document_order()
    """

    def in_document_order(self: _QS) -> _QS:
        """
        Order sibling rows the way the document had them.

        The rule — rank, then the legacy array index, then pk to make the sort total
        — is defined once in :mod:`formkit_ninja.form_submission.ordering`; this is
        its SQL form, and ``document_order_key`` is its Python form for callers
        holding rows rather than a queryset.

        Note this orders rows *within* each ``(repeater_parent, repeater_key)`` group.
        Filter to one parent, or group the results yourself: ranks are only comparable
        between siblings, and two rows under different parents may hold the same key.
        """
        from formkit_ninja.form_submission.ordering import DOCUMENT_ORDER_SQL

        return self.order_by(*(models.F(field).asc(nulls_last=True) for field in DOCUMENT_ORDER_SQL))

    def with_repeater_order(self: _QS) -> _QS:
        """
        Annotate each row with ``repeater_order`` — the array index computed from
        ``repeater_rank`` rather than stored.

        The column of that name was removed in #74. The annotation deliberately keeps
        it, so a queryset that reads the old index needs one added call and no other
        change::

            SeparatedSubmission.objects.with_repeater_order().order_by("repeater_order")
            SeparatedSubmission.objects.with_repeater_order().filter(repeater_order=0)

        Not applied to every queryset by default, which was the obvious design and is
        wrong: a window function on ``get_queryset()`` reaches ``.update()``,
        ``.delete()`` and ``bulk_update()``, none of which Django will run against a
        windowed queryset. Without this call those references raise ``FieldError``,
        which is the loud half of the migration and names the row it failed on.

        It costs a subquery per row. If all you want is the rows in order,
        :meth:`in_document_order` is cheaper and says more.

        Annotated under **both** ``repeater_order`` and ``derived_repeater_order``; the
        latter is the name 3.4.x had to use and is kept so readers migrated during that
        window keep working.
        """
        from formkit_ninja.form_submission.ordering import repeater_order_expression

        expression = repeater_order_expression()
        # Both names, deliberately. 3.4.x had to call this annotation
        # ``derived_repeater_order``, because the column of the other name still existed and
        # Django refuses an annotation that collides with a field. 3.4.x is also the release
        # in which consumers were told to migrate their readers — so every reader written in
        # the transition window says ``derived_repeater_order``, and dropping that name here
        # would break exactly the people who did the work early. The old name is an alias,
        # not a second mechanism: one expression, annotated twice.
        return self.annotate(repeater_order=expression, derived_repeater_order=expression)

    def with_import_failure(self: _QS) -> _QS:
        """
        Annotate each SeparatedSubmission with ``has_import_failure`` (bool).

        ``True`` when its latest ``SeparatedSubmissionImport`` has ``success=False``.
        Also annotates ``latest_import_success`` (bool | None) for the latest
        import; ``None`` when there are no imports.
        """
        from django.db.models import BooleanField

        return self.annotate(
            latest_import_success=_latest_import_success(),
        ).annotate(
            has_import_failure=Case(
                When(latest_import_success=False, then=Value(True)),
                default=Value(False),
                output_field=BooleanField(),
            ),
        )

    def with_has_unresolved_flags(self: _QS) -> _QS:
        """
        Annotate each SeparatedSubmission with ``has_unresolved_flags`` (bool) only.

        The cheap half of :meth:`with_unresolved_flags`. Callers that just need
        the boolean — a list column, a filter, an ordering — should use this:
        the JSON aggregate is a correlated per-row subquery, and paying for it
        to render a yes/no tick is pure waste.
        """
        return self.annotate(has_unresolved_flags=_unresolved_flags("separated_submission"))

    def with_unresolved_flags(self: _QS) -> _QS:
        """
        Annotate each SeparatedSubmission with:

        - ``has_unresolved_flags`` (bool) — True if any unresolved Flag exists
        - ``unresolved_flags_json`` (JSON array) — ``[{"flag_type", "message", "severity", "params"}, ...]``
          Ordered by flag ``created`` descending (newest first). When there are no
          unresolved flags, ``unresolved_flags_json`` is ``None`` (not ``[]``).

        Need only the boolean? Use :meth:`with_has_unresolved_flags`.
        """
        from formkit_ninja.form_submission.models import Flag

        flags_json = (
            Flag.objects.filter(
                separated_submission=OuterRef("pk"),
                resolved_at__isnull=True,
            )
            .order_by()  # clear default ordering
            .values("separated_submission")  # grouping key
            .annotate(
                flags=JSONBAgg(
                    JSONObject(
                        flag_type="flag_type",
                        message="message",
                        severity="severity",
                        params="params",
                    ),
                    order_by="-created",
                )
            )
            .values("flags")[:1]
        )

        return self.annotate(
            has_unresolved_flags=_unresolved_flags("separated_submission"),
            unresolved_flags_json=Subquery(flags_json),
        )
