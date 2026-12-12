"""The old history (pghistory): kept, read-only, written by nothing from 8.0.

Up to 7.x a database trigger copied every ``Submission`` and ``SeparatedSubmission`` row into
``formkit_ninja_submissionevent`` / ``formkit_ninja_separatedsubmissionevent`` on every insert,
update and delete. Each submission's own event stream (``SubmissionEventRecord``) now records the
same history, so 8.0 removes those triggers. The tables and every row in them stay, and a trigger
refuses any insert, update or delete, so what a consumer reads there is what 7.x left. They are
dropped in a later major release, once the consumers' retention period has passed.

``FORMKIT_NINJA_PGHISTORY_RECORDING`` says whether this release records the old history. It is off,
and turning it on is a configuration error rather than a lever: to keep recording, stay on 7.3.

The labels ``insert``, ``update`` and ``delete`` stay registered (as manual events, which install no
trigger), so ``pgh_label`` on the old rows still names a registered event and
``pghistory.create_event`` still works for :func:`add_old_history_row`.
"""

from __future__ import annotations

import datetime
import warnings
from typing import Any

import pghistory
import pgtrigger
from django.conf import settings
from django.core import checks
from django.db import models

#: The setting that says whether the old history is recorded. Off; see the module docstring.
SETTING = "FORMKIT_NINJA_PGHISTORY_RECORDING"

#: The trigger on each old-history table that refuses writes.
READ_ONLY_TRIGGER = "old_history_is_read_only"

#: Manual events install no trigger; they keep the old labels registered on the event models.
TRACKERS = (
    pghistory.ManualEvent("insert"),
    pghistory.ManualEvent("update"),
    pghistory.ManualEvent("delete"),
)


class OldHistoryPendingDeprecationWarning(PendingDeprecationWarning):
    """Raised by the helpers that exist only while the old history tables do.

    They go when the tables are dropped. Its own class so a consumer can turn exactly these into
    errors (``-W error::formkit_ninja.form_submission.old_history.OldHistoryPendingDeprecationWarning``)
    to find what still leans on the old history.
    """


def event_model_meta() -> dict[str, Any]:
    """The ``Meta`` additions for an old-history event model: the trigger that refuses writes.

    The event models copy every field of ``Submission`` / ``SeparatedSubmission``, so a later migration
    that alters one of those fields alters the old-history table too. One that fills existing rows (making
    a column NOT NULL with a default, say) is refused by this trigger: fill the old-history column first,
    in a ``RunPython`` step under ``pgtrigger.ignore`` of this trigger, or leave that column as it is.
    """
    return {
        "triggers": [
            pgtrigger.Protect(
                name=READ_ONLY_TRIGGER,
                operation=pgtrigger.Insert | pgtrigger.Update | pgtrigger.Delete,
            )
        ]
    }


@checks.register()
def check_recording_setting(app_configs=None, **kwargs) -> list[checks.CheckMessage]:
    """A host that asks for the old history to be recorded is told to stay on 7.3."""
    if getattr(settings, SETTING, False):
        return [
            checks.Error(
                f"{SETTING} is set, but formkit-ninja 8.0 no longer records the old submission history (pghistory).",
                hint=f"Each submission's event stream is its history now. Remove {SETTING}, or stay on formkit-ninja 7.3 to keep recording.",
                id="formkit_ninja.E001",
            )
        ]
    return []


@checks.register()
def check_some_history_is_recorded(app_configs=None, **kwargs) -> list[checks.CheckMessage]:
    """A host whose event sink records nothing has no history of any save from 8.0, old or new."""
    from django.utils.module_loading import import_string

    from formkit_ninja.form_submission.sinks import EVENT_SINK_SETTING, NullSink

    path = getattr(settings, EVENT_SINK_SETTING, None)
    try:
        sink_class = import_string(path) if path else None
    except ImportError:
        return []  # a wrong path fails on the first save, as before 8.0; this check is about NullSink
    if sink_class is NullSink:
        return [
            checks.Warning(
                f"{EVENT_SINK_SETTING} names NullSink, so no history of any submission save, edit or delete is recorded: formkit-ninja 8.0 no longer writes the old history (pghistory) either.",
                hint="Point the setting at TableSink or your own event log before taking 8.0, or stay on 7.3. Silence formkit_ninja.W001 only if you really want no history.",
                id="formkit_ninja.W001",
            )
        ]
    return []


def add_old_history_row(
    obj: models.Model,
    label: str = "update",
    *,
    at: datetime.datetime | None = None,
) -> models.Model:
    """Write one old-history row for ``obj`` as 7.x's trigger would have, for tests that need one.

    Takes a snapshot of ``obj``'s fields as they are on the instance, with ``label`` (``insert``,
    ``update`` or ``delete``) and the current ``pghistory.context``. ``at`` sets ``pgh_created_at``
    (the trigger stamped the transaction's time; this helper stamps now unless told otherwise).

    For tests of code that reads the old history, which 8.0 no longer fills by saving. It steps
    round the read-only trigger for this one write. For a ``delete`` row, call it before
    ``obj.delete()``, which clears the instance's key. Goes when the tables are dropped.
    """
    warnings.warn(
        "add_old_history_row exists only while the old history tables do; it goes when they are dropped",
        OldHistoryPendingDeprecationWarning,
        stacklevel=2,
    )
    event_model = obj.pgh_event_model  # type: ignore[attr-defined]
    with pgtrigger.ignore(f"{event_model._meta.label}:{READ_ONLY_TRIGGER}"):
        event: Any = pghistory.create_event(obj, label=label)
        if at is not None:
            event_model.objects.filter(pk=event.pk).update(pgh_created_at=at)
            event.pgh_created_at = at
    return event
