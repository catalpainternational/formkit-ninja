"""Record a form's design changes as they are saved: the sink named in ``FORMKIT_NINJA_SCHEMA_EVENT_SINK``.

The schema's half of what :mod:`formkit_ninja.form_submission.sinks` does for answers. With the
setting unset, nothing here runs a query and nothing is recorded; this is the default.

With it set, saving or deleting a node, a link between two nodes, an option or an option's label
notes which forms it reached, and each of those forms gets its changes appended once:

* outside a :func:`recording_schema_changes` block, straight after that one write;
* inside one, when the block ends, in the block's transaction, so a request that saves thirty nodes
  records one list of changes per form rather than thirty, and a sink that raises undoes them all.

The changes are worked out the way an application with its own log already does it: the form as
stored now, compared with the form its stream folds to (:func:`formkit_ninja.schema_emit.emit_schema`).
A stream with no nodes yet gets a snapshot. Because the comparison is with the stream and not with
the row before the write, a change the stream missed (a write made with no sink set, a migration, a
failed append outside a block) is picked up by the next change to that form, without a name.

Version mints go through the same sink. :func:`formkit_ninja.schema_version.mint_schema_version` notes
its form, so the mint is appended after that form's changes, and any version a migration minted that
the stream has not recorded yet goes with it (:func:`formkit_ninja.schema_emit.emit_schema_versions`).

A form here is the tree under a top node (a node that is no node's child) with a ``name`` and at least
one child: its name is the form's ``form_type``, as on ``Submission.form_type``. A write that reaches
no such tree records nothing, so a question saved before it is linked into a form makes no stream of
its own. A node with two parents is recorded in the form of its first parent only, and a node or
option moved from one form to another is recorded in the form it moved to; the form it left catches
up at its next change, as long as it still holds a question. When more than one top node holding children carries a form's name, that
form's changes are not recorded (a ``SchemaRecordingWarning`` says so) until only one does.

Like the rest of the library this module imports no stream library. The sink reads and writes the
application's log.
"""

from __future__ import annotations

import warnings
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Any, Iterable, Iterator, Protocol, Sequence

from django.conf import settings
from django.core.signals import setting_changed
from django.db import DEFAULT_DB_ALIAS, transaction
from django.db.models import Exists, OuterRef
from django.db.models.signals import post_delete, post_save, pre_delete
from django.dispatch import receiver
from django.utils.module_loading import import_string

from formkit_ninja import schema_emit
from formkit_ninja.schema_emit import SchemaEvent, SchemaVersionMinted

__all__ = [
    "SCHEMA_EVENT_SINK_SETTING",
    "SchemaEventSink",
    "SchemaRecordingWarning",
    "get_schema_sink",
    "note_forms",
    "record_schema_changes",
    "recording_schema_changes",
]

SCHEMA_EVENT_SINK_SETTING = "FORMKIT_NINJA_SCHEMA_EVENT_SINK"


class SchemaEventSink(Protocol):
    """Where a form's schema events are read from and appended to: the application's own log."""

    def recorded(self, form_type: str) -> Sequence[SchemaEvent]:
        """Every schema event already recorded for ``form_type``, oldest first; empty if none.

        Called inside the recording's transaction, before the form is read, one form at a time in
        sorted order. A sink that must keep two editors of one form apart can take a lock here.
        """
        ...

    def append(self, form_type: str, events: Sequence[SchemaEvent]) -> None:
        """Store ``events`` (one write's or one block's, in order).

        Inside a block this runs in the block's transaction. Outside one it runs straight after the
        write that caused it, in a transaction of its own (a savepoint, if the caller already has a
        transaction open, so a sink that fails then undoes the caller's transaction too).
        A sink that keeps its log outside this database should know that the write it records can
        still be rolled back after ``append`` returns.
        """
        ...


@lru_cache(maxsize=None)
def _sink_for(path: str | None) -> SchemaEventSink | None:
    return import_string(path)() if path else None


def get_schema_sink() -> SchemaEventSink | None:
    """The configured sink, or ``None`` when design changes are not recorded (the default)."""
    return _sink_for(getattr(settings, SCHEMA_EVENT_SINK_SETTING, None))


#: The forms a :func:`recording_schema_changes` block running in this thread or task has touched.
_touched: ContextVar[set[str] | None] = ContextVar("formkit_ninja_schema_forms_touched", default=None)


@contextmanager
def recording_schema_changes(using: str = DEFAULT_DB_ALIAS) -> Iterator[None]:
    """Record each form the writes inside the block touch once, when the block ends.

    With a sink set, the block is a transaction: if anything inside it raises, or the sink does,
    nothing it wrote is kept. Without one it does nothing at all, not even open a transaction. A
    block inside another block is part of the outer one.
    """
    if get_schema_sink() is None or _touched.get() is not None:
        yield
        return
    touched: set[str] = set()
    with transaction.atomic(using=using):
        token = _touched.set(touched)
        try:
            yield
        finally:
            _touched.reset(token)
        record_schema_changes(touched, using=using)


def note_forms(form_types: Iterable[str], using: str = DEFAULT_DB_ALIAS) -> None:
    """Say that a write reached ``form_types``: record them now, or when the running block ends."""
    if get_schema_sink() is None:
        return
    wanted = {f for f in form_types if f}
    if not wanted:
        return
    touched = _touched.get()
    if touched is not None:
        touched.update(wanted)
    else:
        record_schema_changes(wanted, using=using)


class SchemaRecordingWarning(UserWarning):
    """A form's changes could not be recorded this time; the next recorded change catches them up."""


#: What :func:`_form_root` returns when more than one top node could be the form.
_AMBIGUOUS = object()


def _is_form_top(node: Any) -> bool:
    """Is ``node`` a form's top node: named, and holding at least one child? A lone question that is
    not linked anywhere yet is not a form."""
    from formkit_ninja.models import NodeChildren

    name = node.node.get("name") if isinstance(node.node, dict) else None
    return isinstance(name, str) and bool(name) and NodeChildren.objects.using(node._state.db).filter(parent_id=node.pk).exists()


def _form_root(form_type: str, using: str) -> Any:
    """The form's top node: an active node named ``form_type`` that is no node's child, preferring
    one that holds children. ``None`` if there is none, ``_AMBIGUOUS`` if more than one could be it."""
    from formkit_ninja.models import FormKitSchemaNode, NodeChildren

    links = NodeChildren.objects.using(using)
    candidates = list(
        FormKitSchemaNode.objects.using(using)
        .filter(node__name=form_type, is_active=True)
        .exclude(pk__in=links.values("child_id"))
        .annotate(holds_children=Exists(links.filter(parent_id=OuterRef("pk"))))
        .order_by("pk")
    )
    picked = [n for n in candidates if n.holds_children] or candidates
    if len(picked) > 1:
        return _AMBIGUOUS
    return picked[0] if picked else None


def record_schema_changes(form_types: Iterable[str], using: str = DEFAULT_DB_ALIAS) -> dict[str, list[SchemaEvent]]:
    """Append, for each form, what changed since its stream last recorded it, then any unrecorded mints.

    Returns the events appended, by form. Does nothing without a sink. A form whose top node is gone
    records every node removed.
    """
    from formkit_ninja.models import SchemaVersion

    sink = get_schema_sink()
    if sink is None:
        return {}
    appended: dict[str, list[SchemaEvent]] = {}
    with transaction.atomic(using=using):
        for form_type in sorted(set(form_types)):
            recorded = [e for e in sink.recorded(form_type) if e.form_type == form_type]
            root = _form_root(form_type, using)
            if root is _AMBIGUOUS:
                warnings.warn(
                    f"{len(recorded)} events recorded for {form_type!r}, but more than one top node is named {form_type!r}; this change is not recorded until only one is",
                    SchemaRecordingWarning,
                    stacklevel=2,
                )
                appended[form_type] = []
                continue
            live: Any = root.get_node_values(recursive=True) if root is not None else []
            changes: list[SchemaEvent]
            if any(not isinstance(e, SchemaVersionMinted) for e in recorded):
                changes = list(schema_emit.emit_schema(live, form_type, prior=schema_emit.apply_schema_events(recorded, form_type=form_type)))
            elif root is not None:
                changes = [schema_emit.snapshot_schema(live, form_type)]
            else:
                changes = []
            minted = schema_emit.emit_schema_versions(
                SchemaVersion.objects.using(using).filter(form_type=form_type),
                prior_version=schema_emit.schema_version_after(recorded, form_type=form_type),
            )
            events: list[SchemaEvent] = [*changes, *minted]
            if events:
                sink.append(form_type, events)
            appended[form_type] = events
    return appended


def _forms_of_nodes(nodes: Iterable[Any]) -> set[str]:
    """The forms ``nodes`` belong to: the name of each one's top node, where that top node is a form.

    A node with two parents is counted in the form of the first one only (``get_root``).
    """
    forms = set()
    for node in nodes:
        root = node.get_root()
        if _is_form_top(root):
            forms.add(root.node["name"])
    return forms


def _forms_of_group(group_id: Any, using: str) -> set[str]:
    from formkit_ninja.models import FormKitSchemaNode

    if group_id is None:
        return set()
    return _forms_of_nodes(FormKitSchemaNode.objects.using(using).filter(option_group_id=group_id))


def _node_written(sender: Any, instance: Any, using: str = DEFAULT_DB_ALIAS, **kwargs: Any) -> None:
    if get_schema_sink() is not None:
        note_forms(_forms_of_nodes([instance]), using)


def _node_deleting(sender: Any, instance: Any, using: str = DEFAULT_DB_ALIAS, **kwargs: Any) -> None:
    # Before the delete, while the node can still find its form; recorded after it, below.
    if get_schema_sink() is not None:
        instance._schema_forms = _forms_of_nodes([instance])


def _record_stashed_forms(sender: Any, instance: Any, using: str = DEFAULT_DB_ALIAS, **kwargs: Any) -> None:
    if get_schema_sink() is not None:
        note_forms(getattr(instance, "_schema_forms", ()), using)


def _forms_of_link(link: Any, using: str) -> set[str]:
    from formkit_ninja.models import FormKitSchemaNode

    parent = FormKitSchemaNode.objects.using(using).filter(pk=link.parent_id).first()
    return _forms_of_nodes([parent]) if parent is not None else set()


def _link_written(sender: Any, instance: Any, using: str = DEFAULT_DB_ALIAS, **kwargs: Any) -> None:
    if get_schema_sink() is not None:
        note_forms(_forms_of_link(instance, using), using)


def _link_deleting(sender: Any, instance: Any, using: str = DEFAULT_DB_ALIAS, **kwargs: Any) -> None:
    # Before the delete: removing a form's last child leaves its top node holding none, so not a form.
    if get_schema_sink() is not None:
        instance._schema_forms = _forms_of_link(instance, using)


def _option_written(sender: Any, instance: Any, using: str = DEFAULT_DB_ALIAS, **kwargs: Any) -> None:
    if get_schema_sink() is not None:
        note_forms(_forms_of_group(instance.group_id, using), using)


def _option_label_written(sender: Any, instance: Any, using: str = DEFAULT_DB_ALIAS, **kwargs: Any) -> None:
    from formkit_ninja.models import Option

    if get_schema_sink() is None:
        return
    group_id = Option.objects.using(using).filter(pk=instance.option_id).values_list("group_id", flat=True).first()
    note_forms(_forms_of_group(group_id, using), using)


#: Every receiver above, as (signal, receiver, sender, dispatch_uid).
_RECEIVERS = [
    (post_save, _node_written, "formkit_ninja.FormKitSchemaNode", "node_saved"),
    (pre_delete, _node_deleting, "formkit_ninja.FormKitSchemaNode", "node_deleting"),
    (post_delete, _record_stashed_forms, "formkit_ninja.FormKitSchemaNode", "node_deleted"),
    (post_save, _link_written, "formkit_ninja.NodeChildren", "link_saved"),
    (pre_delete, _link_deleting, "formkit_ninja.NodeChildren", "link_deleting"),
    (post_delete, _record_stashed_forms, "formkit_ninja.NodeChildren", "link_deleted"),
    (post_save, _option_written, "formkit_ninja.Option", "option_saved"),
    (post_delete, _option_written, "formkit_ninja.Option", "option_deleted"),
    (post_save, _option_label_written, "formkit_ninja.OptionLabel", "option_label_saved"),
    (post_delete, _option_label_written, "formkit_ninja.OptionLabel", "option_label_deleted"),
]


def connect() -> None:
    """Connect the receivers above while a sink is set, and disconnect them while none is.

    Called from ``formkit_ninja.models`` and again whenever the setting changes. Not connecting them
    matters even though each returns at once without a sink: a delete receiver on a model stops Django
    deleting its rows in one query, so an application that records nothing would pay for it on every
    bulk delete of options, labels or links.
    """
    # From the setting's text alone: building the sink here, while the models are still loading,
    # would import the application's sink module half-way through ``django.setup()``.
    wanted = bool(getattr(settings, SCHEMA_EVENT_SINK_SETTING, None))
    for signal, handler, sender, name in _RECEIVERS:
        uid = f"formkit_ninja.schema_recording.{name}"
        if wanted:
            signal.connect(handler, sender=sender, dispatch_uid=uid)
        else:
            signal.disconnect(sender=sender, dispatch_uid=uid)


@receiver(setting_changed)
def _setting_changed(sender: Any, setting: str, **kwargs: Any) -> None:
    if setting == SCHEMA_EVENT_SINK_SETTING:
        connect()
