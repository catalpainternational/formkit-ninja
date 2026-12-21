"""A form's schema version: minted by a migration or a design save, read by whoever stamps events (#108).

Shared ADR-0006 decided that each form has its own version, counting 1, 2, 3.
It first said only a migration advances it. Amended 12 Dec 2026 (Josh Brooks, recorded as vk-2758): an application
whose forms are designed in its running database (not in code) may also mint
when a design is saved, with :func:`mint_schema_version`, in the save's own
transaction. The code that reads old answers forward then follows the version
instead of arriving with it. Both write the same table, and the count never skips.

A consumer mints a version in its own migration, next to the data changes::

    from formkit_ninja.schema_version import MintSchemaVersion

    class Migration(migrations.Migration):
        dependencies = [
            ("formkit_ninja", "0057_schemaversion"),  # the table this writes to
            ...
        ]
        operations = [
            ...,
            MintSchemaVersion("TF_6_1_1", migration=__name__),
        ]

or, from a design save, ``mint_schema_version("TF_6_1_1", by="maria", reason="design save")``,
and reads it back with :func:`current_schema_version` or, for a batch of events,
:func:`current_schema_versions`. A form never minted is at version 1.

To put a mint on the form's schema stream, set ``FORMKIT_NINJA_SCHEMA_EVENT_SINK``
(:mod:`formkit_ninja.schema_recording`), or pass the form's ``SchemaVersion`` rows to
:func:`formkit_ninja.schema_emit.emit_schema_versions` and append the result yourself.

**Reversing a mint.** Unapplying the migration deletes the version it minted,
and refuses when a later version exists — the count must not skip. A migration
that minted nothing on this database (applied with ``--fake``) unapplies as a
no-op.

Events already stamped with the removed version are then ahead of the registry,
and an upcaster chain asked to read them fails by name. That failure is the
intended one: those events were written against a reading of the form that no
longer exists, and nothing should guess what they meant. The same goes for the
schema stream: a version already appended to it stays there, so minting that
number again from another migration puts nothing new on the stream — the stream
keeps the first migration's name and time. Unmint only what was never published.
"""

from __future__ import annotations

import warnings
from typing import Any, Iterable

from django.db import DEFAULT_DB_ALIAS, router
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.operations.base import Operation
from django.db.models import Max
from django.utils import timezone

__all__ = [
    "MintSchemaVersion",
    "UnknownFormTypeWarning",
    "current_schema_version",
    "current_schema_versions",
    "mint_schema_version",
]

#: The version of a form no migration has minted.
UNMINTED = 1


class UnknownFormTypeWarning(UserWarning):
    """A version was minted for a form this database has no schema or submissions for.

    A warning, not an error: a form can exist in one environment and not yet in
    another, and the migration has to run in both.
    """


def current_schema_version(form_type: str) -> int:
    """The version to stamp on an event for ``form_type`` now. 1 if never minted."""
    return current_schema_versions([form_type])[form_type]


def current_schema_versions(form_types: Iterable[str]) -> dict[str, int]:
    """The current version of each form in ``form_types``, in one query.

    Every requested form is in the result; those never minted are at 1. Use
    this rather than :func:`current_schema_version` in a loop when stamping a
    batch of events. Nothing is cached: a version minted by a migration is
    visible to the next call.
    """
    from formkit_ninja.models import SchemaVersion

    wanted = set(form_types)
    found = dict(SchemaVersion.objects.filter(form_type__in=wanted).values("form_type").annotate(latest=Max("version")).values_list("form_type", "latest"))
    return {form_type: found.get(form_type, UNMINTED) for form_type in wanted}


def _warn_if_unknown(Submission: Any, FormKitSchemaNode: Any, form_type: str, db: str) -> None:
    if Submission.objects.using(db).filter(form_type=form_type).exists():
        return
    if FormKitSchemaNode.objects.using(db).filter(node__name=form_type).exists():
        return
    warnings.warn(
        f"Minting a schema version for {form_type!r}, which has no schema node or submission in this database",
        UnknownFormTypeWarning,
        stacklevel=3,
    )


def _mint_next(SchemaVersion: Any, form_type: str, minted_by: str, db: str) -> Any:
    """Write ``form_type``'s next version: the latest plus one, or 2 if never minted.

    Two mints of one form at once both read the same latest; the one-row-per-version
    constraint refuses the second rather than letting either skip or repeat a number.
    """
    latest = SchemaVersion.objects.using(db).filter(form_type=form_type).aggregate(latest=Max("version"))["latest"]
    return SchemaVersion.objects.using(db).create(
        form_type=form_type,
        version=(latest or UNMINTED) + 1,
        migration=minted_by,
        minted_at=timezone.now(),
    )


def mint_schema_version(form_type: str, *, by: str, reason: str, using: str = DEFAULT_DB_ALIAS) -> Any:
    """Give ``form_type`` its next version outside a migration, and return the new ``SchemaVersion`` row.

    For an application that mints when a form's design is saved (Shared ADR-0006, amended): call it
    inside the save's transaction, so a save that fails mints nothing. ``by`` names who saved and
    ``reason`` what minted it; both are kept as ``"<reason> (by <by>)"`` in the row's ``migration``
    column, which says what minted each version. With ``FORMKIT_NINJA_SCHEMA_EVENT_SINK`` set, the mint
    is appended to the form's schema stream for you (:mod:`formkit_ninja.schema_recording`); without
    it, turn the row into an event with :func:`formkit_ninja.schema_emit.emit_schema_versions` and
    append that.
    A version minted this way has no reverse, and it stops any migration that minted an earlier
    version from being unapplied.
    """
    from formkit_ninja.form_submission.models import Submission
    from formkit_ninja.models import FormKitSchemaNode, SchemaVersion

    if not by or not reason:
        raise ValueError("mint_schema_version needs who saved (by) and why (reason)")
    minted_by = f"{reason} (by {by})"
    limit = SchemaVersion._meta.get_field("migration").max_length
    if limit is not None and len(minted_by) > limit:
        raise ValueError(f"mint_schema_version: {minted_by!r} is longer than {limit} characters")
    from formkit_ninja.schema_recording import note_forms, recording_schema_changes

    _warn_if_unknown(Submission, FormKitSchemaNode, form_type, using)
    # With a schema event sink set, the mint is appended to the form's stream, after any change to
    # the form saved in the same block; a sink that raises undoes the mint.
    with recording_schema_changes(using=using):
        minted = _mint_next(SchemaVersion, form_type, minted_by, using)
        note_forms([form_type], using=using)
    return minted


class MintSchemaVersion(Operation):
    """A migration operation: give ``form_type`` its next version.

    ``migration`` names the migration doing it — pass ``__name__`` — and is
    recorded with the version, so a schema stream can say where each version
    came from. It is an ordinary argument, so the operation survives
    ``squashmigrations``.

    The migration using this must depend on formkit_ninja's
    ``0057_schemaversion``, which creates the table it writes to.
    """

    reversible = True
    reduces_to_sql = False

    def __init__(self, form_type: str, migration: str) -> None:
        self.form_type = form_type
        self.migration = migration

    def deconstruct(self) -> tuple[str, list[Any], dict[str, Any]]:
        return (self.__class__.__qualname__, [self.form_type], {"migration": self.migration})

    def state_forwards(self, app_label: str, state: Any) -> None:
        pass  # rows only; no schema changes

    def _model(self, state: Any) -> Any:
        try:
            return state.apps.get_model("formkit_ninja", "SchemaVersion")
        except LookupError as e:
            raise LookupError(f"MintSchemaVersion({self.form_type!r}) needs the SchemaVersion table: make this migration depend on ('formkit_ninja', '0057_schemaversion')") from e

    def database_forwards(self, app_label: str, schema_editor: Any, from_state: Any, to_state: Any) -> None:
        SchemaVersion = self._model(to_state)
        db = schema_editor.connection.alias
        if not router.allow_migrate_model(db, SchemaVersion):
            return
        _warn_if_unknown(to_state.apps.get_model("formkit_ninja", "Submission"), to_state.apps.get_model("formkit_ninja", "FormKitSchemaNode"), self.form_type, db)
        _mint_next(SchemaVersion, self.form_type, self.migration, db)

    def database_backwards(self, app_label: str, schema_editor: Any, from_state: Any, to_state: Any) -> None:
        SchemaVersion = self._model(from_state)
        db = schema_editor.connection.alias
        if not router.allow_migrate_model(db, SchemaVersion):
            return
        versions = SchemaVersion.objects.using(db).filter(form_type=self.form_type).order_by("-version")
        mine = versions.filter(migration=self.migration).first()
        if mine is None:
            # This migration minted nothing here, so there is nothing to remove
            # and no gap to open: its forward step never ran on this database
            # (it was applied with --fake, say).
            return
        latest = versions.first()
        if latest.pk != mine.pk:
            raise IrreversibleError(
                f"Cannot unmint {self.form_type!r} v{mine.version} from {self.migration}: v{latest.version} was minted after it ({latest.migration}). "
                "Unapply the migration that minted it first; if a design save minted it, it cannot be unminted and this migration has to stay applied."
            )
        mine.delete()

    def describe(self) -> str:
        return f"Mint the next schema version of {self.form_type}"

    @property
    def migration_name_fragment(self) -> str:
        return f"mint_{self.form_type.lower()}"
