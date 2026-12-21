# What is public

This package is consumed by other projects, and until now nothing said which parts they may
rely on. The answer has been carried by habit and by the changelog, which is why a consumer
already imports at least one underscore-prefixed class. This page draws the line.

It follows the same three-tier shape as [rakaia's](https://github.com/joshbrooks/rakaia/blob/main/docs/public-api.md),
because the two libraries are consumed by the same application and a reader should not have to
learn two vocabularies for the same question.

## Tier 1 — Stable

Breaking these requires a major version and a note in `CHANGELOG.md` telling consumers what to
change.

- **The Django models and their fields**: `Submission`, `SeparatedSubmission`, `Flag`,
  `SubmissionFile`, `SeparatedSubmissionImport`, `FormKitSchemaNode`, `NodeChildren` — their
  table names, field names and the meaning of their values.
- **The decomposition**: `form_submission.emit` — `Emission`, `emit_submission`,
  `emit_reorder`, `slug`, `stream_path`, `reorder_stream_path`, and the `SUBMISSION_PREFIX` /
  `REORDER_PREFIX` constants. The path helpers are advisory defaults, since the application
  that writes to the log owns its stream names; `slug` is the shared rule for spelling a form's
  name inside a path.
- **The reserved keys**: `form_submission.reserved` — `UUID_KEY`, `RANK_KEY`,
  `RESERVED_ROW_KEYS`, `ReservedKey`, `strip_reserved`.
- **The document helpers**: `form_submission.utils` — `flatten`, `compose`, `sibling_groups`,
  `get_repeaters`, `pre_validation`.
- **The lifecycle vocabulary**: `Submission.Status`, and `Flag.severity`'s choices.
- **The schema types**: `formkit_schema` — the node classes and the two discriminated unions.
- **The schema version** (#108): `schema_version` — `MintSchemaVersion`, `mint_schema_version`,
  `current_schema_version`, `current_schema_versions`, `UnknownFormTypeWarning` — and the `SchemaVersion` model. A
  consumer's migrations import `MintSchemaVersion` and must keep importing it for as long as
  they exist, so its name, module and arguments are fixed.

## Tier 2 — Provisional

Useful, and consumed today, but the shape may change in a minor release. Depend on it with an
exact-minor pin if you do.

- `form_submission.events` — `SubmissionEvent` (the union of one shape per event type: `CreateEvent`,
  `EditEvent`, `StatusEvent`, `RemoveEvent`, `RestoreEvent`, `DeleteEvent`, `ResetEvent`, told apart by
  `type` with an `==` test, with `EVENT_SHAPES` mapping each type to its shape), `Changes` and `RowChanges` (what an edit
  changed), `SubmissionState`, `submission_events`, `fold`,
  `fold_versions`, `answer_history`, `answer_changes`, `diff_fields`, `apply_changes`, `reset_event`, `context`, `current_context`, `json_safe`, `EVENT_TYPES`,
  `EVENT_FORMAT`, `READABLE_EVENT_FORMATS`, `STATE_UNKNOWN` and the
  seven `SUBMISSION_*` type names; `form_submission.sinks` — `SubmissionEventSink` (a sink's
  `append(events, *, prior)`, where `prior` is the submission before the write or `None`), `TableSink`,
  `NullSink`, `get_sink`, `record_events`, `record_reset`, the `FORMKIT_NINJA_SUBMISSION_EVENT_SINK` setting; `form_submission.querysets` — `BulkWriteRefused`,
  `bulk_writes` and the `FORMKIT_NINJA_SUBMISSION_BULK_WRITES` setting (`"allow"`, `"record"` or `"refuse"`); and the
  `SubmissionEventRecord` model; `Submission.write_state`, which stores the fold of an application's own
  events and records nothing; `Submission.recorded_events`, the events the save or delete last called on an
  instance recorded; `Submission.label_edit` and `form_submission.events.LabelledEdit`, a receiver's label on an
  answer it rewrote; `Submission.roll_back_to`, which saves an earlier version's answers as a new edit; `form_submission.normalise` — `Normalisation`, `Normalised`,
  `normalise`, `get_normaliser`, `rules_version`, the `FORMKIT_NINJA_SUBMISSION_NORMALISER` setting;
  `form_submission.sent` — `sent_event`, `SUBMISSION_SENT`, `SENT_EVENT_FORMAT`. Provisional until
  a consumer has used them, like `schema_emit`.
- `form_submission.ordering` — `plan_ranks`, `document_position`, `document_order_key`.
- `form_submission.ranking` — `harvest_ranks`, `apply_ranks`. `apply_ranks` is deliberately
  not wired up yet; it ships ahead of the migration that starts writing `$rank`.
- `schema_emit` — a form's schema as values keyed the way FormKit files answers, never by id:
  `SchemaNode`, `SchemaSnapshot`, `SchemaChange`, `SchemaVersionMinted`, `SchemaEvent`,
  `NodeKey`, `ChangeKind`, `MintedVersion`, the `SchemaNodeRecord` / `SchemaSnapshotRecord` /
  `SchemaChangeRecord` / `SchemaVersionMintedRecord` JSON shapes, `SchemaStreamSink`,
  `schema_nodes`, `snapshot_schema`, `emit_schema`, `emit_schema_versions`,
  `apply_schema_events`, `schema_version_after`, `encode_schema_event`, `append_schema_events`,
  `schema_event_from_record`, `schema_stream_path` and `SCHEMA_PREFIX`. Provisional until a
  consumer has used it. `append_schema_events(..., stream_path=)` lets the application name
  the stream instead of using `schema_stream_path`, and `apply_schema_events(..., form_type=)`
  replays one form from a stream shared by several (without it, two forms on one stream raise
  `ValueError`).
- `schema_recording` — records a form's design changes through the application's own log:
  `SchemaEventSink` (a sink's `recorded(form_type)`, the form's schema events so far, and
  `append(form_type, events)`), `get_schema_sink`, `recording_schema_changes`, `record_schema_changes`,
  `note_forms`, `SchemaRecordingWarning`, `SCHEMA_EVENT_SINK_SETTING` and the `FORMKIT_NINJA_SCHEMA_EVENT_SINK` setting. A form is
  the tree under a top node with a `name`, and that name is its `form_type`. Off unless the setting is set.
- `parser` — the code-generation toolchain, as a whole: the package's public names,
  including `node_factory.default_factory` and `NodeRegistry`, not only the top-level
  module. It generates a consumer's own modules, so its output shape is the real coupling,
  not its call signatures. (Tier 3 below excludes "the internals of any module above that is
  not named there"; for `parser` the named thing is the package.)
- `api` — the HTTP schemas and the router. These move with django-ninja.
- `schema_edits` — `classify_node_edit`, `classify_link_edit`, `meaning_keys`,
  `node_edit_snapshot`, `PRESENTATIONAL_KEYS`, and the `FORMKIT_NINJA_SCHEMA_EDIT_POLICY`
  setting. The classifier says whether an edit to a form is *presentational* (a label, help
  text, an icon, sibling order) or changes what stored answers *mean* (anything else, including
  keys it has never seen). The setting is a dotted path to a callable
  `(root_node, node, edit_class, request) -> bool`, asked before every edit through the node
  API and the node admin, and on the option, schema and form-components admin pages as
  described below; `node` is `None` for a new node, and a refused edit is a 403 or a form error.
  Unset, the default, nothing is checked. Which forms to protect is the application's call;
  the allowlist may grow in a minor release, but only in the direction of allowing more.
  For option lists, `classify_option_edit` and `forms_using_option_group`: an edit to a
  shared option asks the policy about every `(root, node)` using its group, and one refusal
  refuses it. A changed or removed stored value is *meaning*, a label is *presentational*,
  and adding an option is always allowed.
  For the nodes a `FormKitSchema` is made of, `classify_component_edit` and
  `forms_linked_by_component`: adding, removing or re-pointing a `FormComponents` link is
  *meaning*, its order or label *presentational*, and the policy is asked about the linked
  node's `get_root()` and every root the schema links; one refusal refuses it. Covered on the
  schema page's component inline and in the form components admin (save, single delete and
  "delete selected"). Deleting a whole schema from its admin (single or "delete selected") is
  *meaning* for every root it links, via `schema_delete_refusals`.

- `form_submission.signals` — `import_success` and `import_error`. A rendezvous point,
  not something this library sends: the application sends them when its own importer
  succeeds or fails, and `import_monitoring` receives them and writes the
  `SeparatedSubmissionImport` row that the import-status queryset methods and admin
  columns read. Provisional because the set may still change: `submission_received`,
  which nothing ever sent, has been removed from it — see `CHANGELOG.md` for the release
  that carries the removal.

- `form_submission.wire` — `ContentEvent`, `ContentEventRequired`, `CONTENT_EVENT_KEYS`,
  `REQUIRED_CONTENT_EVENT_KEYS`: the part of a content event this library can vouch for, for a
  consumer to subclass. Provisional only until a consumer appends events with it; after that
  it moves to Tier 1, because an event in a log is permanent and a key renamed here would stop
  matching every event already written.

  Promoting it is a promise about *this* package and nothing else. The store a consumer
  appends to keeps its own tiers, on its own schedule, and the two need not agree — this
  package imports no stream library, and `tests/test_schema_emit.py` fails if one ever appears. The
  downstream example that proves the contract sits below both, which is what it is for: a
  change in either turns it red. So a red run there is not on its own evidence of a fault
  here, and whoever reads that failure should establish which side moved before looking for
  one.

- `NodeChildrenChange` — a row per node that has, or ever had, a child list, recording when it
  last changed, written
  only by a database trigger. Read it if you are reimplementing the incremental sync, but
  treat the *value* as opaque: it is comparable against the versions on nodes and link rows
  and against nothing else. Never write it; the trigger owns it.

## Tier 3 — Internal

No guarantees, may change or vanish in a patch: anything underscore-prefixed, the migrations,
`testproject`, and the internals of any module above that is not named there.

If you need something from Tier 3, open an issue rather than importing it — a consumer already
imports `_SeparatedSubmissionManagerBase`, and neither side noticed until an audit.

## Types

From 4.3.0 this package ships a `py.typed` marker, so a consumer's type checker reads the
annotations rather than treating everything as untyped. That is a new source of findings in
consumers that run one: annotations that were always there become visible for the first time.
Nothing about the runtime changed.

## Versioning

Semantic versioning, as `CHANGELOG.md` says. Pre-existing consumers should pin with an upper
bound — `formkit-ninja>=4.3,<5` — because an unrelated lockfile refresh would otherwise take
the next major silently.
