# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- **The admin's submission event pages say what happened.** The lists of submission events and separated submission events showed only "SubmissionEvent object (166639)", and an event record showed only its raw contents. All three lists now show the time, the action, the submission and its form, newest first, can be filtered by form and date, and can be searched by a submission's key or its first 8 characters, including one that has since been deleted. Opening an event shows each answer it changed, before and after. The event records list also shows who made the change, where the application records that. Searching event records now needs at least the first 8 characters of a key; the middle of one no longer matches.

### Fixed

- **Writing a submission from its events notices an answer changed in place.** `Submission.write_state` checks that what it stored is what the events hold, but a `pre_save` receiver that edited the answers in place also edited the copy they were compared with, so its change was missed, and a `Decimal` it set raised `TypeError`. Such a write is now rolled back with `ValueError`, and an amount set as an equal `Decimal` is stored; the state passed in is left as it was.

## [7.6.0] - 2026-12-22

### Added

- **Changes to a form's design can be recorded by the library.** Name a sink in `FORMKIT_NINJA_SCHEMA_EVENT_SINK` and every save or delete of a form's questions, the links between them, their options and their option labels is appended to that form's schema stream (a form being a top node with a name and at least one child; a node with two parents is recorded in its first parent's form only, and a form that loses a node to another form catches up at its own next change, as long as it still holds a question), and so is every new form version from `mint_schema_version`, after the change it was minted with. An application no longer needs its own signal receivers for this. Wrap a request in `schema_recording.recording_schema_changes()` and each form it touched is recorded once, when the request ends, in the same transaction, so a sink that fails undoes the request; outside such a block each write is recorded on its own, straight after it. Changes are worked out against what the stream already holds, so a change the stream missed, such as one made by a migration or while no sink was set, arrives with the next change to that form. Two people editing one form at the same moment can append overlapping changes, unless the sink locks the form when it is asked for that form's recorded events. With the setting unset nothing changes and nothing is queried. Whether a change alters what an answer means, and so mints a version, is still the application's call. See `formkit_ninja.schema_recording`.
- **Bulk changes to submissions can be recorded.** Set `FORMKIT_NINJA_SUBMISSION_BULK_WRITES = "record"` and changing many submissions at once (`update()`, `bulk_update()`) or creating many in one go (`bulk_create()`) records each submission's events just as saving it one by one would, so its history still replays to the stored submission without a reset. `"refuse"` makes those writes raise `BulkWriteRefused` instead. The default, `"allow"`, keeps today's behaviour: they record nothing. Deleting a user and writing to the database directly are still not recorded. See `docs/submission_architecture.md` § "Writes that record nothing".

### Changed

- **Python 3.13 or later is now required.** The supported range moves from 3.10–3.14 to 3.13–3.14, to match the oldest Python in use by applications that run formkit-ninja. Applications on Python 3.10, 3.11 or 3.12 should stay on 7.5.x. CI now tests on 3.13, and the development tools are locked for 3.13 and later only, which also clears the security alerts on the old file-locking library that was kept for Python 3.10.

## [7.5.0] - 2026-12-17

Released from `maint/7.5.x`. Python 3.10 to 3.14 stay supported in the 7.5 line. Nothing stored changes and no migration is needed.

### Added

- **A whole form can be read in one request, by any of its names (#124).** `GET form/{ref}` serves a form's whole node tree, children and options included, as FormKit gets it, and `GET form/{ref}/structured` serves it as structured data for a form renderer other than FormKit. A form can be named by its schema's id or label, or by its top node's id, for an application that keeps no schema rows for its forms. The structured read gives each node's five structured fields as data and its own props with nothing compiled from those fields. Each node also lists, under `literals`, the concerns where something else still decides what FormKit shows: an old FormKit string in its props, or for options the node's option group. A renderer can then tell which nodes the structured fields do not yet fully describe. A whole form costs one database query per level of nesting and two for its options, however many fields it has, and a node's own tree read (`get_node_values(recursive=True)`) is loaded the same way. In code: `formkit_ninja.form_read.find_form`, `formkit_nodes`, and `formkit_ninja.structured_schema.structured_form`. Which value FormKit gets, the old string or the structured field, is decided once, in `formkit_ninja.node_output.node_output`, for both reads.
- **A first form renderer other than FormKit, as a pilot (#124).** `renderers/tanstack-vue` draws a form from its structured read with TanStack Form (Vue): text, number, date, select, dropdown, radio and checkbox fields, show/hide conditions, option lists from the application, text from the application's translations, and required fields. It refuses to draw a form that uses anything it does not handle yet (repeaters, date limits, calculations, validation rules other than required, and the other cases its README lists), and says why. It is tested against SF_4_1 restated with its two conditions as data, which gives FormKit the same fields as the stored form does. It is not published to npm.

### Fixed

- **`schema/by-uuid/{id}`, `schema/by-label/{label}` and `schema/all` serve the whole form.** They used to serve only the form's top nodes, without their children, and without the options that come from an option group or an option source. They now serve the same whole form as `form/{ref}`, so their responses are larger and take longer to build than before: a schema's whole tree is loaded, one database query per level of nesting plus two for its options, and `schema/all` does that for every schema.
- **Saving a node in the admin without changing it no longer adds to its stored schema (#95).** The form used to fill an empty field from a database column of the same name: the HTML id became the node's database id, which differs between environments, and a node with no label of its own got the admin's name for it, which then showed in place of a translated label. It also wrote an empty value for every field the node did not have. Now only the props stored in their own columns (`min`, `max` and `step`) are filled from them, a field the node never had stays absent unless someone fills it in, and clearing a field the node does have still saves it empty. Values the old form already wrote are left as they are. The schema-edit policy no longer needs its exception for the self-filled id.

## [7.4.0] - 2026-12-14

### Added

- **A form's version can be minted when its design is saved.** For an application whose forms are designed in its running database, `schema_version.mint_schema_version(form_type, by=..., reason=...)` gives the form its next version from inside the save's transaction, in the same table and by the same count as a migration's `MintSchemaVersion`, and returns the new row; `emit_schema_versions` turns it into an event to append to the schema stream. The row's `migration` column says what minted it, `"<reason> (by <who>)"` for a design save. The account of Shared ADR-0006 in `schema_version.py` now says a migration is no longer the only minter; the shared ADR itself needs the same amendment. A version minted this way cannot be unminted, so a migration that minted an earlier version of the same form can no longer be unapplied.
- **One form's design can be kept as a file.** `manage.py export_node_tree <top node id>` writes the form's whole node tree as sorted JSON, leaving out timestamps, who saved and the change counter, so exporting an unchanged form gives the same file. `manage.py load_node_tree <file>` puts a file back: each node by its id, each group's children in the file's order, and no node deleted. A node the file does not change is not written, so devices are not sent it again. The same in code: `formkit_ninja.services.node_tree_file`.

### Deprecated

- **`import_forms` without `--delete-everything`.** It deletes every node, option and schema before loading the bundled samples. It still does, but now warns unless given `--delete-everything`; a later major release will refuse to run without the flag.

## [7.3.0] - 2026-11-25

### Added

- **Each save says which version of the cleaning rules was in force.** Set `rules_version` on the normaliser function and every create and edit records it, as does the raw copy, so a stored answer can be traced to the rules that made it. Without one, nothing changes.
- **A raw copy of the answers as they were sent.** `form_submission.sent.sent_event(...)` builds a `submission:sent` event holding a form's answers with the values exactly as received, with a hash and the save's correlation. An application keeps it in its own store to show what a person typed. The library stores nothing raw.
- **An application can tell when a save changed nothing.** After a submission is saved or deleted, it lists the events it recorded (`submission.recorded_events`); the list is empty when nothing changed, so an application can note an unchanged sending in its own log.
- **A change an application's own code made during a save can be labelled.** Code that rewrites an answer while a submission is saved calls `instance.label_edit(path, label)`, and the change is recorded with that label, so it no longer reads as an edit the person made. The person's own edits in the same save stay unlabelled.
- **Each kind of change has its own type.** A type checker now knows which keys each kind of change carries (an edit has its changes, a status move has the status before and after), so code that reads the wrong key is caught before it runs. `SubmissionEvent` is a union of one shape per event type, told apart by `type`, and an edit's changes have their own type, `Changes` (also what `diff_fields` returns). The events themselves are unchanged. Typed code that reads a key only some events have, such as `event["changes"]`, now has to check `event["type"] == SUBMISSION_EDIT` first (an `==` test; `in (...)` does not narrow), code that annotated what `diff_fields` returns as `dict[str, Any]` now needs `Changes` or `Mapping[str, Any]`, and `SubmissionEvent` can no longer be called or subclassed, being a union.
- **Readable history and rolling back.** A submission's history can now be read as each answer's old and new value (`answer_history`), worked out from the changes already stored, and a submission's answers can be put back as they were at an earlier version (`submission.roll_back_to`). Going back is recorded as a new change (when the answers differ), so the versions in between are kept, and the status and owner stay as they are.

### Fixed

- **A repeater row with no answers no longer changes on every save.** A row left with nothing in it, or only blank answers, was kept, given a new id each time the submission was saved, and recorded as an edit and split again as a new empty row. Saving now drops such a row, and drops the repeater too if no rows are left. A submission already holding one loses it at its next save, which records one edit; it is stable after that.

### Note for upgraders

- **Typed code may need a small change.** A type checker now sees each kind of change as its own type, so code that reads `event["changes"]` must first check `event["type"] == SUBMISSION_EDIT`, code that wrote `dict[str, Any]` for what `diff_fields` returns now needs `Changes` or `Mapping[str, Any]`, and `SubmissionEvent` can no longer be called or subclassed. Nothing stored changes: existing events read back as before, and no migration is needed.
- **Everything new is optional.** An application that sets no `rules_version`, labels nothing and never rolls back sees the same events as 7.2.1, apart from reading `recorded_events` after a save if it wants to.

## [7.2.1] - 2026-11-17

### Fixed

- **Generated input schemas read every answer a form collects.** The code generator's input schemas, which a project uses to check incoming submissions, missed answers in four ways, all now fixed. A form with a field called `date` produced files that would not load. An answer stored as a link, such as a district, was looked for under `district_id` instead of its own name. Fields, groups and repeaters inside a layout element (`$el`) were left out, and the element leaked into class names, so a repeater could point at a parent model that did not exist. And a validator a project added could not load, because its import was never written. Projects that override a single field's input line can now do so with `pydantic_input_code`.

### Note for upgraders

- **Regenerating can change generated code.** A form with inputs inside layout elements gains those fields, and its class names lose the layout element's part. The generated models change to match, so regenerated models may need a migration. The generated input schemas now write the date type as `date_`.

## [7.2.0] - 2026-11-16

### Added

- **Saving a submission records what changed.** Every save and delete now records an event — created, edited, status changed, switched off or on, deleted — in the same transaction as the write. An edit carries only the answers that changed, so a status change no longer copies every answer, and replaying a submission's events gives back the submission as each save left it, exactly, as long as every write to it went through saving or deleting (see below). A save made again from inside the same submission's save, by a receiver, is recorded once with the outer one. Events go to the new append-only `SubmissionEventRecord` table (migration 0068) unless `FORMKIT_NINJA_SUBMISSION_EVENT_SINK` names a class to send them elsewhere, such as an application's own event log; the sink is also told the submission as it was before the save, so it can start a stream with it. Each event carries the form's version at the time it was recorded. The existing history is unchanged for now; see `docs/submission_architecture.md` § "Recording what changed".
- **An application can say how answers are stored.** A function named in `FORMKIT_NINJA_SUBMISSION_NORMALISER` puts answers in their stored form on every save — for example an option's value as a number rather than text — and the recorded events list each answer it changed and why.
- **A history that a bulk write spoiled can be put right.** Writes that skip saving one submission at a time (bulk loads, bulk updates, a deleted user's submissions losing their owner, raw SQL) record nothing, and replaying then gives a different submission from the stored one, usually without any error. Comparing the replay with the stored row finds them; calling `form_submission.sinks.record_reset(submission)` records the submission's whole state, and replaying starts again from there. Deleting several submissions at once, including the admin's "delete selected", is recorded: one delete per submission, with the current context, which says who did it where the application sets one. See `docs/submission_architecture.md` § "Writes that record nothing".
- **Events say which format they are in, and history can be read one version at a time.** Every event carries `event_format` (1), the shape of the event itself, apart from the form's `schema_version`. `fold` refuses an event in a format it does not read, or with none; the replayed `SubmissionState` gains `schema_version`, which `==` leaves out so a replay still equals the stored row; and the new `fold_versions(events)` gives the state after each event, before and after any `submission:reset`, with `STATE_UNKNOWN` for an event before a reset whose state cannot be known.

### Note for upgraders

- **Every save now writes a row to a new table, unless you say otherwise.** With `FORMKIT_NINJA_SUBMISSION_EVENT_SINK` unset, each save or delete that changes a submission adds one row per event to `SubmissionEventRecord`, on top of the existing history. To record nothing, set `FORMKIT_NINJA_SUBMISSION_EVENT_SINK = "formkit_ninja.form_submission.sinks.NullSink"`; to send events to your own log, name your own sink class.
- **A save runs more queries, and holds its row lock longer.** To record what changed, a save reads and locks the stored row first and reads it back after the write, then looks up the form's version and appends the events when something changed. Measured on a local Postgres 16 against 7.1.1, saving a 45-answer form with a five-row repeater (five runs of 60 saves each, on a shared workstation; statements counted inside a test's transaction, including the split into rows) went from 8 statements to 12 when nothing changed, from 8 to 14 for a status change and from 9 to 15 for an edited answer (13 and 14 with `NullSink`). The median time roughly doubled, from about 4 to 4.5 ms to about 7 to 10 ms. The lock on the row is held until the caller's transaction ends, so a save inside a long transaction, such as an import, keeps other saves of that submission waiting until it commits. Deleting several submissions at once reads and locks them first, deletes exactly those, and adds one row per submission to the event table.
- **The event table refuses changes and deletes.** A database trigger on `SubmissionEventRecord` refuses `UPDATE` and `DELETE`, so trimming old events or erasing a person's history has to run inside `pgtrigger.ignore("formkit_ninja.SubmissionEventRecord:append_only")`.
- **Two mistakes now stop a save instead of passing silently.** A value given to `form_submission.events.context(...)` that cannot be written as JSON raises `TypeError` when the context is entered, and a normaliser that returns anything other than a `Normalised` raises `TypeError` on save; in both cases nothing is written.

## [7.1.1] - 2026-10-26

### Fixed

- **Saving a submission is much cheaper (#136).** Splitting a submission into its per-field
  rows used to read each derived row back one query at a time — Partisipa measured the split
  at 59% of an import's time, mostly those repeated reads. The rows are now read in one query
  and parents resolved from rows already in hand. The same rows are written and the same
  signals fire, so consumers change nothing.

## [7.1.0] - 2026-10-25

### Added

- **Stored forms can describe their behaviour as data, not FormKit code (#124).** The rules and the shape of each field are in [docs/structured_schema.md](docs/structured_schema.md). Five concerns become structured fields on a node: visibility, option sources, translation keys, datepicker limits and calculated totals. Each compiles to the FormKit output it always did, so existing forms and devices see no change, and a form renderer other than FormKit can read the same stored data. Migrations 0059 to 0067 add the columns, and the backfills copy each form's existing FormKit code into them without changing any node's JSON — except visibility rules, which have no backfill (see the docs page for why).
- **A field can be shown only while conditions hold (#124).** `visible_when` is a list of `answered`, `equals` and `not_equals` conditions, all of which must hold. `source_not_empty` shows a field only while an option list has choices, such as a cascade level. It can be set through the API and the admin, and changing it on a form that holds answers is a meaning change. A literal `if` in the node JSON still wins.
- **A field's options can come from a named source (#124).** `option_source` names a shared set, the district cascade or a named function, and compiles to the same `options` string as before. A node takes an `option_source` or an `option_group`, not both. The option rows still come from the consumer's own feed.
- **Labels, placeholders, help and validation messages can be translation keys (#124).** `text_keys` compiles to the `$gettext` and `$pgettext` calls the forms already use. Changing a label, placeholder or help key is a presentational edit; changing a message key is a meaning change. It can be set through the API and the admin.
- **A datepicker can be limited by other date fields (#124).** `date_constraints` names the fields that bound its earliest and latest dates, and compiles to the props the forms already use. A prop the node sets itself still wins.
- **A field's calculated total is stored as data (#124).** `calculation` names the client formula that recomputes totals when the field changes, and compiles to the same `onChange` as before. Changing it is a meaning change.

### Fixed

- **Option labels come out in the reader's language.** An option's label used to be whichever translation was stored first. It now follows the language of the request, counting a regional code such as en-us as en, and falls back to English, then to any stored label.
- **Filling in the new columns no longer looks like an edit (#133).** The backfills used to give every touched field a new change number — making every device re-download forms that had not changed — and would have stopped on a protected field. Found by Partisipa's compatibility run; on a production copy the fixed backfills move no change numbers at all.
- **The sync feeds come back in change order (#134).** The node and relation feeds used to return rows in storage order, which two databases holding the same data could disagree on.
- **The node history triggers match the model on a fresh install.** Each of the new columns was added in its own package, and each regenerated the triggers for itself alone. Migration 0065 regenerates them once over every column.

## [7.0.0] - 2026-10-24

Django 5.2 and 6 are supported, and Django 4 no longer is (catalpainternational/partisipa-import#1731).
Django 4's last long-term release stopped receiving security fixes in April 2026. The package now
accepts Django 5.2, 6.0 and 6.1, and the test suite passes on all three. Major only because a
project still on Django 4 has to upgrade Django to take this release. Nothing about forms,
submissions or the API changes, and there are no new migrations.

### Changed

- **Breaking: Django 5.2 or later is required (`Django>=5.2,<6.2`, was `Django==4.*`).** 5.2 is
  the long-term release to move to; 6.0 and 6.1 are tested too. 6.2 is refused until it has been
  tested.
- **No Django deprecation warnings.** Check constraints now use `condition=` and the flag lists
  use `order_by=`, including in migrations 0049, 0055 and 0057. The migrations' meaning is
  unchanged and nothing re-runs. On Django 6.1 the old `ordering=` was quietly ignored, so
  without this change unresolved flags would have come back oldest-first.
- **The admin's guarded "delete selected" works with Django 6.1's new admin actions.** A consumer
  that subclasses the schema edit policy admin mixins and overrides `get_actions()` itself
  should accept an `action_location` argument and pass it on when it is given.

## [6.2.0] - 2026-10-22

A feature: headings, notes and boxes can be added, changed and removed through the API, and a form
that already holds answers can still gain, reword, restyle or lose them. No migrations. Regenerate
any committed OpenAPI file. Still Django 4; the move to Django 5.2 comes in 7.0.0.

### Added

- **Headings, notes and boxes can be added through the API** (`create_or_update_element`): an
  element (`p`, `h1`, `h2`, `span`, `div`) with its words and CSS class, under a group, a repeater
  or another element. Regenerate any committed OpenAPI file.

### Changed

- **Through the API, a form that already holds answers can gain, reword, restyle or lose a
  heading or note.** An element holds no answers, so the schema edit policy is asked about these
  as presentational edits. Two stay meaning changes: deleting an element with an input anywhere
  under it, and changing the tag of one. A text node's words (`text_content`) join the
  presentational keys, in the admin too; words given to any other node are still a meaning change.
  A consumer whose policy allows presentational edits on such forms will start allowing these. The
  admin still treats every create and delete as a meaning change.

## [6.1.2] - 2026-09-23

A fix: deleting a field from a form now reaches devices that already have the form (#69).
Upgrading runs one migration, `0058_nodechildrenchange_nodechildren_version_child_list`, which
adds a table and gives every existing form the version it has already published. Nothing about
how fields are stored or read changes. Devices that missed a removal before the upgrade are not
repaired by it, so force one full re-fetch of the form structure if that matters. A group's
field list is now always present in the related-nodes answer, even when it is empty, so
regenerate any committed OpenAPI file. Not backported to 5.x.

### Fixed

- **Deleting a field from a form now reaches devices that already have it (#69).** A device asks
  "what has changed since I last looked?" with a version number. Removing a field moved that
  number *backwards*, so the device was never told, and went on showing the field. Nothing
  anywhere reported a fault: ask the server fresh and its answer was correct. A form's version is
  now recorded beside its list of fields instead of being worked out from the fields that remain,
  so removing one moves it forward like any other change. A form whose last field is removed is
  published as empty rather than dropping out of the answer altogether.

  The device was only ever wrong about the removal itself, and only until the next change of any
  kind to that form — versions only ever count upwards, so nothing after the removal was lost. A
  form that is never touched again is the one that stays wrong, on every device that had it.
  Upgrading does not repair those: the migration gives each form the version it already
  published, so no device is told of a change that did not happen, which also means none is told
  about the removals it slept through. **If that matters to you, force a full re-fetch of the
  form structure once** in the release that adopts this. Adds one table and one migration;
  nothing about how fields are stored or read changes, and asking a form for its fields is
  unaffected.

  Two smaller changes come with it, both about a form whose fields have *all* been removed. Such
  a form is now listed when you ask which forms have changed, where before it was missing even
  from a full fetch — it is listed with an empty field list, which is the point. And asking for
  its version now answers with a number where it used to answer with nothing, so re-ordering it
  is refused on a stale token rather than refused always.

## [6.1.1] - 2026-09-22

A patch: the API document is valid OpenAPI again, so strict tools such as openapi-typescript 7
accept it (#115). No migrations; nothing about validating or reading nodes changes.

### Fixed

- **The API document is valid OpenAPI again (#115).** The node types nest one discriminated union
  inside another, and under Pydantic 2 that wrote a discriminator mapping entry as a whole schema,
  where OpenAPI allows only a `$ref`. Strict tools refused the document, and openapi-typescript 7
  crashed on it. The entry is now left out: every node type is still listed, the inner union keeps
  its own discriminator, and validating or serialising a node is unchanged. A test now checks the
  document with a strict OpenAPI validator. Consumers that commit a generated OpenAPI file will see
  that entry disappear when they regenerate.

## [6.1.0] - 2026-09-22

Minor because everything here is new: each form now has a schema version that only a migration
can move (#108), and a new version reaches the form's schema stream. Upgrading runs one
migration, `0057_schemaversion`, which only adds a table. Upgrade whatever reads a schema stream
before anything writes a version to it — a 6.0 reader cannot parse the new event.

### Added

- **Each form has a schema version, and only a migration moves it (#108).** A version says which
  reading of a form an answer was given against, so old answers can be replayed correctly after
  a form changes what its answers mean. A form counts 1, 2, 3 on its own; one never changed is at
  1. A consumer puts `MintSchemaVersion("TF_6_1_1", migration=__name__)` in the migration that
  changes the form, depending on this package's `0057_schemaversion`, and stamps
  `current_schema_versions(...)` on the events it writes. Unapplying that migration removes the
  version again, and refuses if a later one exists. The admin lists versions and cannot edit
  them.
- **A new version reaches the form's schema stream.** `emit_schema_versions` turns the new
  versions into `SchemaVersionMinted` events carrying the time they were minted, and
  `schema_version_after` reads the version back from a stream. A form never versioned produces
  no such event, so every existing schema stream stays byte-for-byte the same. `SchemaEvent` now
  includes the new event, so code that handles every kind of schema event should expect it;
  `apply_schema_events` already skips it. A reader still on 6.0 cannot parse the new event, so
  upgrade whatever reads a schema stream before anything writes a version to it.

## [6.0.0] - 2026-09-21

Major because three things a consumer could rely on are gone or changed:
`SchemaNode.name` is removed, the `submission_received` signal is removed, and
**`Flag.separated_submission` can now be `None`** — code that follows it on every flag has to
allow for that. Upgrading runs two migrations, `0055_flag_request_key` and `0056_flag_params`;
both only add columns and relax a constraint, so existing rows need no backfill.

### Removed

- **`SchemaNode.name`.** It returned the last segment of a node's key and nothing called it —
  not this package, not its tests, not the one consumer using the schema stream. It is removed
  rather than left as an untested piece of public surface; `node.key[-1]` is what it did.

### Changed

- **Breaking: `flag.separated_submission` can be `None` (#109).** It was always set; a flag on a
  request that was never stored has none. Code that follows it on every flag, rather than
  through a submission's own flags, needs to allow for that.

- **Some of the tests for the form-editing guard could not fail, and are replaced (#106).** One
  took the list of safe edits it was meant to police from the code under test, so widening that
  list made the test agree rather than object — proved by adding "remove a validator" to the
  list and watching it grow a passing case. Another declared an event valid and then checked
  only that it survived being written out and read back, which is true of any data. The guard on
  shared option lists and on the nodes a form is built from is now checked directly as well as
  through the admin screens, so repointing an option at a different source row, or a form at a
  different node, is classified in a test; the message someone gets when their form is frozen
  completely is read; and `tests/test_wire.py` is type-checked, which is where the content-event
  shape is actually enforced.

- **The submission architecture page now describes what the code does.** It had told a
  reader to connect a `separated_submission_created` signal, import an
  `auto_populate_model` handler and call `SeparatedSubmission.to_model()`. All three were
  real once and all three were deleted together in the February 2026 signals re-work; the
  page was never updated to match, so for seven months anyone following it got an
  `ImportError` on their first line. The page now documents the arrangement that actually
  works: your `post_save` receiver derives the rows, and your importer sends
  `import_success` / `import_error` for the library to record. It also no longer claims
  that re-running the split fires `post_save` on every derived row — the split is
  change-aware, so rebuilding by hand needs `force=True`.

### Removed

- **`form_submission.signals.submission_received`**, which nothing ever sent — not this
  library and not any known consumer. `import_success` and `import_error` are unaffected:
  an application sends those and `import_monitoring` records them, which is how the
  import-status columns get their data.

### Added

- **A flag can be about a request that was never stored (#109).** A consumer that refuses a
  request (say, a new report from someone outside their area) can now raise a flag on it, so it
  reaches the same review queue as every other problem. `Flag.request_key` holds the consumer's
  own id for the request; `Flag.separated_submission` is now optional, and a flag must have one or
  the other, or both. Flags that name only a request belong to no submission, so they never mark
  a submission as flagged.
- **`Flag.params`** holds the values a flag's message refers to, such as the id of a colliding
  submission, so the message itself can stay fixed, translatable text. It defaults to `{}`, and
  the `unresolved_flags_json` annotation now includes it.

- A check that every `formkit_ninja` import shown in `docs/` or in a repo-root guide
  resolves against the module it is imported from, so a page cannot again tell a reader
  to import something that does not exist. It reads import statements only: a method
  call, a decorator or a claim made in prose is still invisible to it.

## [5.0.0] - 2026-09-17

Major because the package now requires **Pydantic v2 and django-ninja 1.x**.
Installing this version forces both upgrades on the consuming project, and
`ninja.Schema` subclasses in consumer code must move to v2 syntax. The
`FormKitNodeFactory` change below is breaking on its own account.

### Fixed

- **`GET /api/formkit/options` no longer 500s when `settings.LANGUAGES` differs
  from tet/en/pt.** `label_tet`/`label_en`/`label_pt` were declared `str | None`
  with no default, which in pydantic v2 is a *required* field whose value may be
  null. Their values come from a queryset annotation driven by
  `settings.LANGUAGES`, so a deployment declaring a different set left them
  absent and response validation rejected the whole list. They now default to
  `None`; with the route's existing `exclude_none=True` an undeclared language is
  simply omitted. Third instance of the shape #64 fixed. (#70)

- **Editing a protected node returns 403, not 500.** `protect_node_updates`
  raises, and `create_or_update_node`'s bare `except Exception` reported it as
  "An unexpected error occurred". `delete_node` already answered 403 for the same
  condition, so the two endpoints disagreed about one situation and an
  authorisation outcome was hidden behind a server error. Matched narrowly on
  pgtrigger's own message so unrelated database errors still surface as 500. (#70)

- **`additional_props` accepts any JSON value through the API.** It was
  `dict[str, str | int]` on `FormKitNodeIn` while the library stores
  `dict[str, Any]`, so lists and nested objects were rejected with 422 — a schema
  imported from YAML could hold props that could never be edited back through the
  API. (#70)

- **`api.SchemaDescription` reads from `models.SchemaDescription`.** It was
  declared against `models.SchemaLabel`. The two models happen to declare
  identical fields, so both the served data and the OpenAPI document were correct
  by coincidence, and would have gone wrong the moment either gained a field. (#71)

- **`recognised_node_prop_keys()` notices node types registered after first
  use.** The result was memoised for the life of the process after one walk of
  `__subclasses__()`, so a consumer registering a custom node type — which
  `NodeRegistry` explicitly invites — had its fields misfiled into
  `additional_props`. Now cached against the class set it was built from. (#71)

- **Reordering a node's children is now visible to incremental clients, and
  `reorder_node_children` can actually succeed.** `NodeChildren.track_change`
  was stamped from its own Postgres sequence, `nodechildren_change_id`, which no
  read endpoint published. Two silent defects followed (issue #68):

  1. `list-related-nodes` derived each parent's `latest_change` from the *node*
     sequence only. A reorder changes no node row — just `NodeChildren.order` —
     so the published watermark never moved and a client that had already synced
     kept rendering the **old child order indefinitely**.
  2. `reorder_node_children` validated its token against the NodeChildren
     sequence while the client's only source for that token served the node
     sequence. The two are never equal, so every well-behaved reorder got
     `409 "change conflict"`. Not caught because nothing calls the endpoint, and
     because every existing test took its token from the server-side
     `NodeChildren.objects.latest_change` helper rather than from the API.

  `NodeChildren` now stamps `track_change` from `formkitschemanode_change_id`,
  the same sequence as `FormKitSchemaNode`, so link rows and the nodes they join
  form one comparable change stream. `latest_change` is the greatest of the
  parent's version, the greatest child's version, and the greatest link-row
  version — computed by one expression that both the endpoint and the token
  check now share.

  Migration `0054` re-points the trigger and `setval`s the node sequence past any
  value already stored on a link row. **Existing rows are deliberately not
  re-stamped**: that would mark every relation as changed and force a full
  re-fetch on every client, and the `setval` is what makes it unnecessary.

  `NodeChildrenManager.latest_change()` called with no `parent_id` now returns
  the greatest *published* token rather than `Max(NodeChildren.track_change)`.
  The old value was on a sequence no endpoint exposed.

- **`additional_props` no longer provokes a Pydantic serializer warning for
  every non-string value.** It was declared `dict[str, str | dict[str, Any]]`,
  but real schemas carry ints (`cols: 8`), bools and lists there — and because
  the field is assigned *after* validation, the narrow type never rejected
  anything. It only made pydantic warn on serialization. Worse, the warning
  propagated up through every union member of `children`, so one int in a leaf
  node produced a cascade of spurious "expected `str`" / "expected
  `FormKitSchemaCondition`" warnings on all of its ancestors — 68 of the
  suite's 71 warnings came from this one narrow annotation. Now
  `dict[str, Any]`, matching what the field always held.

- **Endpoints return `ninja.Status(...)` rather than a `(status, body)`
  tuple.** django-ninja 1.x deprecates the tuple form and 2.x removes it.

- **A node property that has a Pydantic *alias* is no longer stored twice.**
  `FormKitNode.parse_obj` decided what counted as an arbitrary extra prop by
  excluding the node model's *field names* — but not their aliases. FormKit
  JSON only ever uses the alias, so a key like `validation-label` was parsed
  into the `validationLabel` field *and* copied into `additional_props`. That
  was invisible on the wire, because both copies held the same value — until
  something edited the field, at which point the stale `additional_props` copy
  won: `_serialize` merges `additional_props` last. Field names and aliases are
  now resolved together by `formkit_schema.model_key_names`, shared with
  `schema_props`.

- **`FormKitNodeFactory` no longer drops arbitrary props on its fast path.**
  When a node's `$formkit` type was in the registry, the factory validated
  against that class directly, which fills only declared fields — so every
  unrecognised FormKit prop was silently discarded. The same input routed
  through the fallback (`FormKitNode.parse_obj`) kept them. Both paths now
  produce identical output.

- **`FormKitNodeFactory` now uses the registry it was constructed with.**
  `from_dict`/`from_json` were `staticmethod`s reading the module-level
  `default_registry`, so a `NodeRegistry` passed to `__init__` was accepted and
  then ignored.

### Changed

- **Importing this package no longer loosens Pydantic for the whole application.** *(Added
  after release; this entry was missing when 5.0.0 shipped.)* Up to 4.x, importing
  `formkit_ninja` set `arbitrary_types_allowed` on every Pydantic model in the process, including
  the application's own. A model that declares a field of a type Pydantic cannot validate — a
  Django model, a queryset, an arbitrary class — may have worked only because of that, and now
  fails when its module is imported ("Unable to generate pydantic-core schema"). Give such a model
  its own `model_config = ConfigDict(arbitrary_types_allowed=True)`, or a proper type. Importing
  every schema module once is enough to find them all.
- **Decimals reach the wire as strings.** *(Added after release.)* Under Pydantic 2 and
  django-ninja 1, a `Decimal` field — including those in the code generator's `schemas.py` and
  `schemas_in.py` templates — is serialised as `"12.50"`, not `12.5`, so the amount keeps its
  precision. Code that reads these values from the API and does arithmetic or comparisons on them
  must parse them as numbers first, or it will join or compare them as text.
- **`FormKitNodeFactory.from_dict` and `.from_json` are instance methods.**
  They were `staticmethod`s; call them on an instance
  (`FormKitNodeFactory().from_dict(...)`) or use the new
  `formkit_ninja.parser.node_factory.default_factory` singleton, which reads the
  same `default_registry` the old staticmethods did. This is what makes the
  constructor's `registry` argument meaningful. A call left in the old form fails
  at runtime, not at import, with
  `TypeError: FormKitNodeFactory.from_dict() missing 1 required positional argument: 'data'`.

### Removed

- **Unused Pydantic-v1-era leftovers in `formkit_schema`.** `HtmlAttrs`,
  `ChildNodeType`, the empty `FormKitTypeDefinition` stub, and
  `FormKitContextShape` (whose `_value` field v2 treats as a private attribute
  and drops) had no references in the package, its tests, or its docs. The
  blocks of commented-out `update_forward_refs()` calls went with them —
  Pydantic v2 resolves these forward references lazily.

## [4.4.0] - 2026-09-11

### Added

- **The application can name a form's schema stream, and replay one form from a shared
  stream (#101).** `append_schema_events()` takes an optional `stream_path=` that sends the
  whole batch to that path instead of the one each event derives from its form type, since the
  application writing the log owns its stream names (Shared ADR-0007). `apply_schema_events()`
  takes an optional `form_type=` that replays only that form's events. Streams are shared in
  practice: `FF_1_1` and `FF_11` both slug to `schema/ff11`. Without `form_type`, a stream
  holding events for two different forms now raises `ValueError` instead of letting one form's
  snapshot silently replace the other's; a single-form stream replays exactly as before.

- **`schema_emit` — a form's schema, described as a snapshot and a list of changes.** New
  `formkit_ninja/schema_emit.py` does for a form's definition what `emit_submission()` does for
  its answers. `snapshot_schema()` gives the whole form as one value, which is what a form's
  stream starts with: the old audit history is too incomplete to rebuild a form from, and the
  links between nodes were never recorded at all. `emit_schema()` compares the form with how it
  was last recorded and returns one `SchemaChange` per node added, changed, moved or removed. A
  reorder is a move and a deletion is a removal, so both are values in their own right — the two
  changes the related-nodes change stream cannot carry today (#68, #69). Each value carries its
  node's parent and position, so `apply_schema_events()` rebuilds the tree from the stream alone.

  Nodes are keyed the way FormKit files answers, never by id: the names of their named
  ancestors, then their own. Node ids differ between environments, and a name on its own is
  reused across forms and groups. Unnamed wrappers add nothing to that key, so wrapping a field
  or moving it between wrappers leaves its key alone, matching where stored submissions file
  those fields. (FormKit gives an unnamed group a generated name, but answers are not stored
  under it, so it never reaches a key.) The wrappers are still rebuilt, because
  every node also records its parent and position. A node with no name is keyed by its kind —
  its element tag, `text`, or its FormKit type — numbered within that kind under its nearest
  named ancestor, so inserting a heading does not renumber the wrappers around it. Heading text
  is a node of its own, so renaming a heading is one change. Every value is plain JSON with a `total=False` record type,
  and encodes to the same bytes every time. Like the submission emitter it reads only the tree
  it is handed and imports no stream library: `SchemaStreamSink` is a structural type, so a
  consumer passes in its own store, along with whatever options say who made the change.
  Provisional (Tier 2) until a consumer has used it.
- **An application can now stop form edits that change what stored answers mean.** Twice a
  form's meaning was changed with no migration and no record: an admin edit dropped a validator
  from two fields, and a shell fix was applied by hand. This stops the first kind; a hand-run
  script bypasses it by design. New
  `schema_edits.classify_node_edit` sorts an edit into *presentational* (label, help,
  placeholder, title, icon, description, add-label, CSS classes, up/down controls, sibling
  order) or *meaning* (everything else, including creating or deleting a field, moving it to
  another parent, and any key it does not recognise). Set `FORMKIT_NINJA_SCHEMA_EDIT_POLICY` to
  a dotted path to `(root_node, node, edit_class, request) -> bool` and the node API
  (create/update, delete, reorder) and the node admin ask it first; a refused edit is a 403, or
  a form error in the admin, that names the fields and says to use a migration. Deleting from
  the admin, one node or several with "delete selected", is asked about node by node; if any
  is refused, nothing is deleted and the admin says why. The node list on the option-group page
  is covered. The options themselves, and linking a top-level node to a schema from the schema
  and form-components pages (and deleting a whole schema), are covered separately, below.

  **Off by default.** With the setting unset nothing is classified and nothing is refused, so
  an application that does not opt in sees no change. Which forms are protected is the
  application's decision, not this package's (Shared ADR-0006).

- **Option lists are covered by the same policy (#94).** An option group is shared, so an
  edit to one of its options asks the policy about every form node whose `option_group` is that
  group (with its `get_root()`), and the strictest wins: if any refuses, the edit is refused.
  Changing an option's stored `value`, its `object_id` or its group, or deleting it, is
  *meaning*; its order and its labels and translations are *presentational* and still
  asked about as that; adding an option is always allowed and asks nobody. Enforced in the
  option, option-group and option-label admins: save, inline edits, single delete and "delete
  selected". Options written by the importers (`SchemaImportService.import_options`,
  `OptionGroup.copy_table`, `import_forms`) are not checked. New in `schema_edits`:
  `classify_option_edit`, `option_edit_snapshot`, `forms_using_option_group`,
  `option_group_edit_refusals`.

- **Which nodes make up a form is covered by the same policy.** A `FormKitSchema` renders the
  nodes its `FormComponents` rows link, so adding, removing or re-pointing one of those links
  (another node, or another schema) is *meaning*; changing only its order or its label is
  *presentational*. The policy is asked about the linked node's own form (its `get_root()`) and
  every form the schema links, before and after; if any refuses, the edit is refused. Enforced
  on the schema page's component inline and in the form components admin: save, single delete
  and "delete selected". Deleting a whole schema from its admin, one or several, removes every
  link it has, so it is *meaning* for every root the schema links, each asked once; if any
  refuses, nothing is deleted. Links written by the importers and management commands
  (`SchemaImportService`, `create_schema`, `add_schema_field`) are not checked. New in
  `schema_edits`: `classify_component_edit`, `component_edit_snapshot`,
  `forms_linked_by_component`, `component_edit_refusals`, `schema_delete_refusals`.
  Deleting a node from the node admin also removes its links, but asks only the node's own
  form, not every form a schema linking it renders.

- `FormKitSchemaNode.get_root()` returns the top of a node's tree, and
  `FormKitSchemaNode.sync_promoted_props()` is the part of `save()` that reconciles the promoted
  columns with the node JSON, split out so an edit can be previewed without saving it.

- **`form_submission.wire` — the shape of a content event, as a type.** A consumer that appends
  one event per row to a log has, until now, built that event as an untyped dictionary, so a
  missing key went unnoticed until a replay found it. This declares the keys the decomposition
  alone can vouch for — `submission`, `form_type` and `fields`, always; `parent_submission`,
  `ordinality` and `schema_version`, when known — as a `TypedDict` a consumer subclasses to add
  its own. `CONTENT_EVENT_KEYS` is the runtime check beside it.

  `schema_version` is optional on purpose: nothing mints it yet, and a required key with no
  producer would make every consumer invent a value. No stream library is imported.

### Changed

- **Docs: the stream-path helpers are a default, not a rule.** `stream_path` and
  `reorder_stream_path` now say that the application writing to the log owns the names of its
  streams, so a consumer may name them differently (Partisipa already stores ~95k events under
  `submissions/<form>`). `slug` remains the one shared rule for spelling a form's name in a path,
  and consumers should reuse it rather than keep a copy. No behaviour or constant changed.

## [4.3.0] - 2026-09-10

### Added

- **`py.typed` — this package now declares that it is typed.** Every annotation here has
  always been there and none of it was visible to a consumer: under PEP 561 a package without
  the marker is treated as untyped, so a consumer's type checker silently inferred `Any` for
  `Emission`, `emit_submission`, and everything else on the seam. Shipping one empty file makes
  the existing annotations count.

  **This can surface new findings in a consumer that runs a type checker.** Nothing about the
  runtime changed — what changed is that mistakes which were always there are now reported. A
  consumer that pins this release and sees new errors is seeing its first honest reading, not a
  regression.

- **`reserved.ReservedKey`** — the reserved-row-key set as a `Literal`, for annotating a
  parameter that may only be one of those keys. `RESERVED_ROW_KEYS` stays as the runtime
  membership test; neither replaces the other, since a `Literal` cannot be tested with `in` and
  a frozenset cannot reject a wrong string before it is written.

- **[What is public](docs/public-api.md)** — a three-tier statement of what consumers may rely
  on, matching the shape rakaia uses so the two libraries can be read the same way. There was
  no such statement before, which is how a consumer came to import a private manager base.

### Changed

- **`Emission.fields` is now typed `Mapping[str, Any]` rather than `dict`.** An emission owns
  its answers and nothing should write through them. The dict was already the emission's own —
  `flatten` deep-copies, so popping the bookkeeping keys during construction never reached the
  caller's document — but `dict` invited a consumer to mutate a value that reads as frozen, and
  `frozen=True` does not stop that. Runtime behaviour is unchanged; a consumer that was mutating
  `emission.fields` will now be told so.

- **`RepeaterOrderDescriptor` declares what it returns.** The removed `repeater_order` attribute
  was enforced only by a runtime warning; a type checker inferred the descriptor object for
  every read, so a correct use looked like an error and a wrong one went unreported. An
  `@overload` pair now distinguishes class-level access (which really does return the
  descriptor, because Django does that while building querysets) from instance access, which is
  `int | None`.

- `strip_reserved` accepts any `Mapping` and returns `dict[str, Any]`, rather than bare `dict`
  in both positions.


## [4.2.0] - 2026-09-08

### Added

- **`emit_submission()` — the decomposition of a submission, as a value.** New
  `formkit_ninja/form_submission/emit.py` returns one frozen `Emission` per row of a
  document: its identity, its parent, its answers, its position, and the stream path its
  events belong on (`submission/tf611`, `submission/tf1321/repeaterprojectprogress`, nesting
  as deep as the document does). It queries nothing — that is the point. A producer that
  reads the rows it is about to write cannot be replayed, because on the second run those
  rows already say something different.

  `from_submission()` now walks those emissions instead of raw `flatten` tuples, so there is
  **one** decomposition rather than two that could drift. Behaviour is unchanged and the
  existing suite is the gate; `tests/test_emit.py` additionally asserts that the emitted row
  set, primary keys, parents, form types and order match what the splitter stores.

- **`ranking.apply_ranks()` — fractional positions computed from the document alone.** Pure,
  and deliberately **not yet wired up**: it ships one release ahead of the migration that
  starts writing `$rank` into canonical `fields`, so the mechanism can be reviewed and tested
  before any data moves. Prior ranks are read from the *stored* document, never from the
  incoming payload — a client that drops the key would otherwise re-mint every row, and one
  that echoes a stale key would silently reorder someone's data.

- **`reserved.py`** names the keys this library writes into a repeater row — `uuid`, and now
  `$rank`. Three places have to agree on that set and each fails *silently* if it does not.

### Fixed

- **A repeater row carrying only bookkeeping is still an empty row.** `_skip_value` asked
  whether a row's keys were *exactly* `{"uuid"}`; it now asks whether they are a subset of
  the reserved set. With the old test, adding any second reserved key would have stopped
  empty rows being dropped, and they would have begun materialising as real
  `SeparatedSubmission` rows and typed rows downstream — silently, and only on the *second*
  save, because `pre_validation` runs before the identity is minted, so a create looks fine
  and the edit is what breaks.

  `$rank` rather than `rank` or `_rank` deliberately: FormKit reserves `$` for schema
  expressions, so no form input can ever be named `$rank` and the collision is impossible by
  construction rather than merely unlikely.

  **Consumers must add `$rank` to any "is this row empty?" check of their own** before taking
  the release that starts minting it.

## [4.1.0] - 2026-09-06

### Changed

- **Upgrading no longer takes two deployments.** `0052_drop_repeater_order` now seeds the
  ranks it needs instead of refusing for want of them, so a database can go from any earlier
  release to this one in a single `migrate`.

  The old sequence existed for a real reason and was solved in the wrong place. The seed
  reads `repeater_order`, that migration removes it, and the seeding command ships in 3.4.x
  — so the work had to happen before the drop, and "before the drop" was implemented as "a
  previous deployment". It only ever needed to be *the line above*. Every installation was
  paying a second deployment for an ordering constraint that a single migration can satisfy
  on its own.

  Seeding inside a migration is otherwise the wrong instinct, and the docstring says why
  this is the exception: no release after this one can do the work, so the choice was never
  "migration or command", it was "one deployment or two".

- **Two things still refuse, and they are the two a person has to look at.** A sibling group
  holding a rank on *some* rows and not others — an interrupted seed, or a save that landed
  mid-run — because filling the gaps and ignoring them both produce an order nobody chose.
  And a rank that orders a group differently from the stored index, which is a contradiction
  between two sources rather than an absence, and picking one silently would reorder
  somebody's data. Both name the offending group, and both say the database is unchanged,
  which is the question a stopped deploy actually raises.

- `manage.py backfill_repeater_ranks` on 3.4.x still works and is still the way to do the
  seeding ahead of time if you would rather. It is now optional rather than a precondition.

## [4.0.2] - 2026-09-05

Tests only. No behaviour change, no schema change — the four branches below already did the
right thing, nothing proved it.

### Added

- **Cover the three states `document_position` answers `None` for**: a submission whose
  `fields` are empty, a submission that is gone, and a row naming a repeater the document
  does not describe. None of these is exotic — a wiped document and a row the canonical
  fields no longer mention are both states consumers have open issues about — and all three
  matter more than they look, because the usual consumer writes
  `document_position(row) or 0` into a NOT NULL ordinality column, so "no position" becomes
  "first row".

  One of these records a **correction**. `if not fields: return None` looks like the guard
  that makes the empty-document case safe, and removing it changes nothing:
  `sibling_groups` returns `{}` for both `None` and `{}` rather than raising, so the lookup
  misses and the `if not members` guard produces the same answer. It is an early-out that
  avoids walking a document that cannot answer. Both guards have to go before the tests
  fail, and the docstring says so rather than claiming a mutation that did not happen.

- **Cover the compatibility descriptor's two edges**: a root row read one-at-a-time (its
  `None` must agree with the annotation's, or the same row answers differently depending on
  how it was read), and class-level attribute access, which Django itself performs while
  building querysets and which must neither warn nor touch the database.


## [4.0.1] - 2026-09-05

The 3.4.1 corrections that still apply once the column is gone, plus the compatibility
3.4.1 could not offer from its own side. No schema change; `0052` is unchanged except for
what it says when it refuses.

### Added

- **`with_repeater_order()` now annotates `derived_repeater_order` as well as
  `repeater_order`.** 3.4.x had to use the longer name, because the column of the shorter
  one still existed and Django refuses an annotation that collides with a field. 3.4.x is
  also the release in which consumers were told to migrate their readers — so readers
  written in the transition window say `derived_repeater_order`, and dropping that name at
  the major would have broken exactly the people who upgraded early. One expression,
  annotated twice.

- **`ordering.document_position(row)`** — see 3.4.1. The row's index as its canonical
  document gives it, for anything running *while a document is being split*, where counting
  siblings cannot answer: the splitter writes a group in reverse rank order, so a per-row
  projection counts nought before itself every time. `compat.py` now says so where the
  descriptor is documented, because "one query per access" understated it — mid-split the
  answer is not expensive, it is wrong.

### Changed

- **`0052_drop_repeater_order` tells a skipped upgrade apart from a half-finished one.**
  Every row unranked means the database came straight from a release older than 3.4.0 and
  never had the chance to seed; some rows unranked means the seed ran and stopped. Those
  have different fixes and read identically before. The message now names 3.4.x as the
  release that still has the seeding command, says plainly that this release cannot seed
  for you (the seeding reads the column this migration removes), and states that the
  attempt changed nothing — the migration is transactional, and a refusal in a deploy log
  is read by someone deciding whether the database is now half-migrated.

### Note for upgraders

- **`0052` drops `repeater_order` from `formkit_ninja_separatedsubmissionevent` as well as
  from the row table**, so positions already recorded in pghistory go with it. The 4.0.0
  notes described only the Python-level shapes, and the compatibility layer is a descriptor
  — it cannot reach raw SQL. Anything that reads or writes those columns directly needs
  changing before you take this; one consumer had a history-reconstruction step that named
  `repeater_order` in an `INSERT` and found out at runtime.

- **`backfill_repeater_ranks --verify` on 3.4.0 may report differences that never blocked
  anything.** It compared the exact index; `0052` only requires each group to come back in
  the same order. 3.4.1 separates the two. If you are still on 3.4.0 and `--verify` refuses
  over rows whose *sequence* is fine, that is this bug and not your data.


## [4.0.0] - 2026-09-05

### Removed

- **`SeparatedSubmission.repeater_order` is no longer a column** (migration
  `0052_drop_repeater_order`). It held the rank's position within its sibling group,
  counted, and a dense array index is what made moving one row cost a write per row it
  passed. Measured on a move-to-front, before and after:

      with the stored index:  4/4, 8/8, 32/32 rows rewritten
      rank only:              1/4, 1/8,  1/32 rows rewritten

  The migration refuses to run while any repeater row is unranked, or while a rank
  orders a group differently from the stored index, and names the remedy. Run
  `backfill_repeater_ranks` and `backfill_repeater_ranks --verify` on the previous
  release first — the seeding command is not in this one, because after this migration
  there is nothing left to seed from.

  Reads keep working:

  - `row.repeater_order` returns the same number, computed, with a
    `RepeaterOrderDeprecationWarning`. It costs a query per row; `-W error::formkit_ninja.form_submission.compat.RepeaterOrderDeprecationWarning`
    in a test run turns the migration into a list of call sites.
  - `.order_by("repeater_order")`, `.filter(repeater_order=0)` and
    `.values_list("repeater_order")` work on a queryset that has been through
    `.with_repeater_order()` — same field name, one added call. Without it they raise
    `FieldError`, which is deliberate: the annotation is not applied by default because
    a window expression on `get_queryset()` reaches `.update()`, `.delete()` and
    `bulk_update()`, which Django will not run against one.
  - `SeparatedSubmission(repeater_order=…)` is accepted and discarded with a warning
    rather than raising `TypeError`. The value had nowhere to go before the drop either
    — the splitter recomputed it on every save.

  `FORMKIT_NINJA_RANK_IS_AUTHORITATIVE` is gone with the column it controlled.

## [3.4.0] - 2026-09-05

### Added

- **Repeater rows have a position that can be changed on its own.** Moving one row in a
  repeating section renumbers every row it passes, because the position is the array
  index `repeater_order` and the splitter re-saves any row whose values changed.
  Measured on a move-to-front: 4 rows rewritten out of 4, 8 out of 8, 32 out of 32, each
  with a `post_save` that downstream cannot tell from an edit to the row's contents.

  `SeparatedSubmission.repeater_rank` is a base-62 fractional index — a sortable string
  with a key always available strictly between any two others — so a re-order can be one
  row write. `formkit_ninja.fracrank` is the primitive, byte-compatible with the
  `fractional-indexing` npm package and the `fracdex` Go package so a client could mint
  a key locally and the backend would agree. The column is `db_collation="C"`, which is
  load-bearing: under a linguistic collation SQL and Python transpose every
  case-differing pair of keys, silently.

- `SeparatedSubmissionQuerySet.in_document_order()` and
  `formkit_ninja.form_submission.ordering.document_order_key` — one definition of the
  ordering rule, in SQL and in Python. `compose()` now uses the latter rather than
  spelling it out inline.

- `sibling_groups(fields, key)` alongside `flatten`/`compose`: what repeater groups a
  document describes and in what order. It carries the rule that was previously only
  written inside the splitter — a top-level repeater's rows report `parent_uuid=None`
  and resolve to the submission key.

- `manage.py backfill_repeater_ranks` seeds existing rows from the order already on
  screen, idempotent per sibling group, with `--dry-run`. `--verify` compares the rank
  against the stored index for every row and exits non-zero unless they agree
  everywhere — the gate for the removal below.

- `SeparatedSubmissionQuerySet.with_repeater_order()` annotates the array index computed
  from the rank rather than stored. It orders and filters like the column, so a reader
  can be migrated before the column goes.

### Deprecated

- **`SeparatedSubmission.repeater_order` will be removed in the next major release.** It
  holds the rank's position within its sibling group, counted, and nothing more —
  `--verify` proves that against your own data. A dense array index is also what makes a
  move cost a write per row it passes, so it cannot merely be supplemented.

  To migrate: upgrade, run `backfill_repeater_ranks`, run it again with `--verify`, then
  move readers to `with_repeater_order()` (same field name, one added call) or to
  `in_document_order()` where you only want the rows in order.


## [3.3.0] - 2026-09-03

### Fixed

- **Deleting a `Submission` or a `SeparatedSubmission` is recorded again.** Both models
  were decorated with a bare `@pghistory.track()`. django-pghistory 2.x included deletes
  in that default; 3.x resolves it to `(InsertEvent(), UpdateEvent())`, so the delete
  triggers were dropped at the 3.0 upgrade and nothing has recorded a deletion since.

  The failure is quiet in the worst way: a deleted row's *content* stays in the event
  table, so the history looks complete while giving no indication the row is gone. A
  reader sees a submission's last state and cannot tell "deleted" from "never touched
  again". Measured on one consumer's production data, 80 submissions had vanished with no
  event to say so — including rows removed by the reconcile sweep inside
  `from_submission`, which no user ever sees.

  Both models now track deletes explicitly (migration `0050_track_deletes` — two
  `delete_delete` triggers, no tracked-column changes, so the existing insert/update
  triggers are untouched). The event snapshots `OLD.*`, so a deletion is recoverable and
  not merely noted.

  `FormKitSchemaNode` is deliberately **not** changed: its `pgtrigger.SoftDelete` converts
  a `DELETE` into an `UPDATE`, so a delete trigger there could never fire.

  This does not backfill — deletions that happened while the trigger was absent cannot be
  recovered as events. Apply the migration before relying on the audit trail for anything
  destructive.

## [3.2.0] - 2026-08-14

### Fixed

- **`GET /api/formkit/options` no longer returns HTTP 500 when an `Option` has
  no group.** `Option.group` is nullable — `Option.__str__` has an explicit
  "No group" branch for exactly that state — but the response schema declared
  `group_name: str`. The `F("group__group")` annotation yields `None` for a
  group-less row, so pydantic rejected the *entire* list: one group-less option
  took every option down with it.

  `group_name` is now `str | None`, matching the model. The endpoint already
  serialises with `exclude_none=True`, so the key is simply omitted for a
  group-less option rather than serialised as `null`; grouped rows are
  unchanged. (#64)

- **A `$cmp` component node no longer stores its own discriminator a second
  time in `additional_props`.** `FormKitNode.parse_obj` carried a private copy
  of the structural-key set that listed `$el` and `$formkit` but omitted
  `$cmp`, so — unlike the other two node types — a component's `$cmp` key was
  treated as an arbitrary extra prop and duplicated into JSON storage
  alongside the parsed `cmp` field.

  The set is now defined once, as `formkit_schema.STRUCTURAL_NODE_KEYS`, and
  re-exported by `schema_props`, which had been maintaining the correct copy
  all along. No migration is required: existing rows carrying the stray key
  merge it back to the same value it already has.

### Removed

- **`formkit_schema.FormKitTagParser` has been removed.** It reversed a
  copy-pasted HTML `<formkit>` snippet back into schema nodes — a development
  convenience that was never referenced anywhere in the package, exercised by
  no test, and reachable only via a deep import. It also called the Pydantic v1
  private `__fields_set__` API, so it was untested code standing directly in
  the way of a v2 upgrade. The unused `formkit_schema.StrBytes` alias went with
  it.

## [3.1.0] - 2026-08-11

### Fixed

- **The OpenAPI document now names the `NodeChildrenOut` parent field `parent`,
  matching what the endpoints actually serialise.** `NodeChildrenOut` was a
  django-ninja `ModelSchema`, which names a FK field after the model attribute
  (`parent`) but attaches the attname as a pydantic alias (`parent_id`). The
  OpenAPI document is generated with `by_alias=True`, so `manage.py openapi`
  emitted `parent_id` while `GET list-related-nodes` served `parent` — one
  field, two published answers, and only the response body is the contract.

  Nothing was broken at runtime, which is what let it sit: the hazard is that a
  faithful regeneration of a downstream client produces type errors against the
  *correct* call sites, and the obvious fix — renaming them to `parent_id` —
  typechecks and then breaks at runtime. See
  catalpainternational/partisipa-import#2606.

  `NodeChildrenOut` is now a plain `Schema` with an explicit `parent: UUID` and
  no alias, so the field name, the serialised body and the emitted document
  agree. Regenerate any committed OpenAPI artefacts after upgrading.

### Changed

- **`POST reorder_node_children` now responds with `parent`, not `parent_id`.**
  The route set `by_alias=True` and returned the request payload, so it
  serialised the same schema the other way round — the two endpoints sharing
  `NodeChildrenOut` disagreed with each other on the wire. They now agree.

  The **request** body is unchanged: `NodeChildrenIn` still requires
  `parent_id`. Only the 200 response key is renamed. Minor rather than major on
  the understanding that partisipa is the only consumer and does not call this
  endpoint; if you read `parent_id` off this response, update it before
  upgrading.

## [3.0.0] - 2026-08-09

Major because of the `Submission.save()` change below: it is breaking for any
consumer that relied on the implicit split. The same fix is also on the 2.5.x
line as **2.5.4**, which ships it as a patch — the entry below says why.

### Changed

- **BREAKING: `Submission.save()` no longer splits the submission.** It called
  `SeparatedSubmission.objects.from_submission(self)` *after* `super().save()`
  had already emitted `post_save`, so a consumer that runs its own split from a
  `post_save` receiver split every submission twice — two full flatten + per-row
  walks, two orphan sweeps, and the consumer's whole downstream pipeline run
  twice. Measured on a production restore that was 39–48% of the queries and
  wall time per save. It was also an ordering hazard: any work the consumer did
  after its own split ran *before* the library's second pass, which could undo
  it.

  **Deriving `SeparatedSubmission` rows is now the consumer's responsibility.**
  If you relied on the implicit split, wire it explicitly:

  ```python
  @receiver(post_save, sender=Submission)
  def split_submission(sender, instance, **kwargs):
      SeparatedSubmission.objects.from_submission(instance)
  ```

  Consumers that already split from their own `post_save` receiver need no
  change — they simply stop doing the work twice. See issue #57.

  **If you do not wire a receiver, nothing splits.** There is no exception and no
  warning: `Submission` rows are stored correctly, but no `SeparatedSubmission`
  rows are derived, so the derived-model endpoints and anything downstream of
  them go quietly empty. This is the failure mode to check for first after
  upgrading. Note this fix is also backported to **2.5.4** — a patch release that
  is breaking by the same rule, published on the understanding that partisipa is
  the only consumer of the 2.5.x line. If you are on 2.5.x and are *not*
  partisipa, wire the receiver before upgrading to 2.5.4, or stay on 2.5.3.

### Added

- **Flag assignment and triage workflow in the admin.** `Flag` gains
  `assigned_to` / `assigned_at` and an `is_resolved` property, with an
  `assigned_flags` reverse relation on the user model (migration `0049`). The
  `Flag` changelist gets resolution and assignment filters and two bulk actions
  — *Assign selected flags to me* and *Mark selected flags resolved* — both
  gated on change permission, plus auto-fill of `created_by` / `resolved_by` /
  `assigned_at` from the request user on every admin write path. Both submission
  changelists gain a boolean **Flagged** column, and `SeparatedSubmission` gains
  an inline for managing flags from its change page. See issue #35.

  A `CheckConstraint` enforces that an assigned flag always has an
  `assigned_at`, so writers outside the admin (data migrations, management
  commands, a consumer's rule engine, bulk `.update()`) cannot leave the triage
  queue silently age-less. It is one-directional: `assigned_to` is `SET_NULL`,
  so deleting an assignee strands `assigned_at`, and that residue is tolerated
  rather than made undeletable.

- `SubmissionQuerySet.with_has_unresolved_flags()` and the matching
  `SeparatedSubmissionQuerySet` method — the boolean-only half of
  `with_unresolved_flags()`, for callers that need a column, filter or ordering
  without paying for the per-row JSON aggregate. A partial index on
  `Flag(separated_submission_id) WHERE resolved_at IS NULL` keeps the
  correlated `EXISTS` flat as the flag table grows.

- **`compose()`, the inverse of `flatten()`** — rebuilds the nested submission
  document from a `SeparatedSubmission` row tree. Children are bucketed by
  `repeater_parent` and emitted under their `repeater_key` sorted by
  `(repeater_order, pk)`, with each row's pk re-injected as `uuid`. The
  round-trip is covered by property tests:

  ```python
  pre_validation(compose(rows_of(s))) == pre_validation(s.fields)
  ```

  `pre_validation` is applied to *both* sides because the row fields were
  pre-validated on save (issue #48). `compose()` raises `ValueError` rather than
  returning a plausible-looking document when the row set is not exactly one
  intact tree — no root, several roots, a duplicated row, rows unreachable from
  the root, a non-object `fields`, or a `repeater_key` colliding with a
  non-repeater value in the parent. Two losses are unrecoverable by design and
  asserted in the tests: uuid-less document rows were never stored, and rows
  whose parent could not be resolved were re-parented to the root. See #52.

### Fixed

- **The group-order trigger is now `BEFORE UPDATE`.** `update_group_trigger`
  was declared `pgtrigger.After` while its body assigns to `NEW` — in an
  `AFTER` trigger those assignments are silently discarded, so the guard that
  restores a NULLed `order` never took effect. Fixes #53.

- **The group-order trigger handles NULL stored order and cross-group moves.**
  It could previously only express a move as "shift the span between
  `OLD."order"` and `NEW."order"`", and three cases fell outside that, each
  producing duplicate orders: a stored order that was already NULL (rows the
  pre-#53 `AFTER` trigger left behind); a move to a different group, where the
  source kept a hole and the target gained a duplicate; and ungrouped rows,
  which were never treated as a group at all, since every comparison used `=`
  and `= NULL` is never true. The first two are handled by one branch that
  treats the write as an insert into the destination group, closing the gap
  behind the row only when it held a slot in a group it has left; the third by
  `IS NOT DISTINCT FROM` throughout, in the insert trigger too. Migration
  `0048` regenerates both triggers for `FormComponents`, `NodeChildren` and
  `Option`. No data migration, so duplicates that already exist are not
  repaired. (Corrected: this entry first said a production restore measured
  zero NULL and zero duplicate orders in all three tables, but no recorded
  count covers the ungrouped rows. A consumer's restore later found 16
  duplicated rows among ungrouped options; an option with no group belongs to
  no field, so no form shows them (see #60).) Fixes #55.

## [2.6.0] - 2026-08-04

### Changed

- **`SeparatedSubmission.objects.from_submission` is now change-aware.** It
  previously re-saved *every* derived row on *every* parent `Submission.save()`
  via `update_or_create` (which always calls `.save()`), firing `post_save` — and
  the downstream projection cascade — for the full row set even when a row's
  `fields`/`status`/structural columns were byte-identical to what was stored.
  Each row's computed values are now compared against the stored row (with a
  `DjangoJSONEncoder` + sorted-key normalisation of `fields`, so
  Decimal/UUID/datetime and key-order differences do not read as changes) and the
  `.save()` is skipped when nothing moved. Re-saving an unchanged submission fires
  zero `post_save` on unchanged rows; a partial edit re-touches only the row(s)
  that actually changed. Orphan reconciliation is unchanged — skipped rows still
  count as written and survive the sweep.
- **`from_submission` gained a `force=` keyword (default `False`).** Pass
  `force=True` to restore the old unconditional re-touch — useful for consumers
  that relied on every save self-healing stale derived rows.
- **`from_submission` return widened to `(instance, created, changed)`.** The
  third element reports whether the row's content actually changed. Callers that
  only index the instance (`result[i][0]`) are unaffected.

## [2.5.3] - 2026-08-03

### Fixed

- **`SeparatedSubmission.status` no longer drifts from the root `Submission.status`.**
  It is a denormalised mirror that `from_submission()` keeps current on `save()`,
  but status changes that bypass `save()` — bulk `.update(status=…)`, restores, raw
  SQL — left it stale, so consumers reading `SeparatedSubmission.status` (or joining
  derived tables to it) could see a wrong status. A `pgtrigger` `AFTER UPDATE`
  trigger on `Submission` now propagates status changes to all its
  `SeparatedSubmission` rows for every write path, and a one-time backfill reconciles
  any pre-existing drift.

## [2.5.2] - 2026-07-06

### Fixed

- **Wheel no longer contains duplicate ZIP entries.** Two schema stubs
  (`formkit_ninja/schemas/ff1_2_3.json` and `fs_4_3.json`) collided on
  case-insensitive filesystems with the real `FF1_2_3.json` / `FS_4_3.json`
  and produced two entries with the same lowercase path in the built wheel.
  Modern uv refuses to extract such wheels ("ZIP file contains multiple
  entries with different contents"), which broke `formkit-ninja==2.5.1` on
  macOS. The lowercase filenames now hold the real schema content and the
  uppercase duplicates have been removed.

## [2.5.1] - 2026-06-18

### Fixed

- **Orphaned `SeparatedSubmission` rows are now reconciled away** — `from_submission`
  upserts one derived row per repeater-row `uuid` but previously never deleted rows
  whose `uuid` had disappeared from canonical `Submission.fields` (web-form round-trips
  that drop/regenerate `uuid`, flat↔repeater migrations, string→Decimal retypes, imports
  bypassing `save`). Those phantom rows are invisible in canonical fields but ARE served
  by the derived-model endpoints, so they double-counted in cumulative aggregates
  (e.g. partisipa-import's FF 11 infrastructure carryforward). `from_submission` now
  deletes, on every save, any `SeparatedSubmission` for the submission that is not part
  of the rows it just wrote (root + every repeater row at every nesting depth) — stateless
  and self-healing. **Behavioral change:** a derived row absent from canonical fields is
  removed and its CASCADE-linked children and dependent `SeparatedSubmissionImport` /
  `Flag` rows go with it.

### Added

- **`reconcile_separated_submissions` management command** — idempotent one-time sweep that
  deletes pre-existing orphaned `SeparatedSubmission` rows across all submissions. Run on
  deploy and on every fresh staging/prod restore to clean historical orphans the on-save
  reconcile cannot reach retroactively. Safety: `--dry-run` previews; a per-submission guard
  skips (and reports) any submission whose canonical fields declare no repeaters yet still
  has derived rows — the blanked/odd-shaped-`fields` case that would otherwise mass-delete —
  unless `--force` is given; unparseable documents are skipped without aborting the sweep;
  and a valid row pointing its `repeater_parent` at an orphan is detached before the delete
  so a stale FK can't cascade away live data.
- **`all_repeater_uuids` helper** (`form_submission/utils.py`) — recursively collects every
  repeater-row `uuid` at all nesting depths, complementing the one-level `get_repeaters_uuids`.
## [2.4] - 2026-06-10

### Added

- **`code_scheme` tag for geographic inputs** — a metadata field on `FormKitSchemaNode`
  recording which administrative-code scheme a Suco / Postu Admin / Munisipiu input's
  values use, so legacy and new identifier schemes can coexist on the same forms without
  ambiguity.
  - Choices: `pnds` (current PNDS zTable IDs), `estrada` (timor-locations pre-INTL pcodes),
    `intl2024` (new INTL string pcodes); nullable for non-geographic nodes.
  - Carried through the full JSON ↔ Pydantic ↔ database round-trip, covering both
    `option_group`-backed options and JS-backed `$getLocations()` inputs.
  - Surfaced in the node payload for downstream consumers (e.g. partisipa-import); added
    to the schema-node admin filter and change form.
  - formkit-ninja only records the tag — it does not validate or translate option values.

### Migrations

- `0043` — adds the `code_scheme` column to `FormKitSchemaNode` (and its history model).
- `0044` — backfills existing geographic nodes (matched by field name, `$getLocations()`,
  or a geographic `$ida()` group) to `pnds`.

## [0.8.1] - 2026-02-02

### Added

- **Database-Driven Code Generation** - Major new feature allowing configuration of code generation through Django admin
  - New `CodeGenerationConfig` model for storing type mappings and field overrides
  - `DatabaseNodePath` class implementing priority-based configuration cascade
  - Django admin interface for managing code generation rules
  - Priority system: node-specific → options pattern → FormKit type → settings → defaults
  - Support for Django settings configuration (`FORMKIT_NINJA` dict)
  - Custom `PrettyJSONWidget` for better JSON editing in admin
  - Caching for improved performance
  - Comprehensive test coverage (45 tests)
  - Full documentation with Mermaid diagrams

### Changed

- **BREAKING**: `GeneratorConfig` now uses `DatabaseNodePath` as the default `node_path_class` (previously `NodePath`)
  - Legacy code using custom `NodePath` classes can still specify `node_path_class` explicitly
  - No changes required for code only using default configuration

### Documentation

- Added comprehensive [Database-Driven Code Generation](docs/database_code_generation.md) guide
  - Architecture diagrams using Mermaid
  - Priority cascade explanation
  - Common use cases and examples
  - Admin interface guide
  - Migration guide from custom NodePath classes
  - Troubleshooting section
  - Best practices
- Updated [Code Generation Guide](docs/code_generation.md) with database configuration section
- Updated README with database-driven code generation highlights
- Updated documentation index with "What's New" section

### Migration Notes

**For most users**: No action required. Database-driven configuration is optional and backwards compatible.

**For users with custom NodePath classes**: Your custom classes will continue to work. To use them, explicitly specify:

```python
config = GeneratorConfig(
    app_name="myapp",
    output_dir=Path("./generated"),
    node_path_class=YourCustomNodePath,  # Explicitly specify
)
```

**For users wanting to migrate to database config**: See the [Migration Guide](docs/database_code_generation.md#migration-guide) for examples of converting custom NodePath classes to database configurations.

## [0.8.0] - Previous Release

(Previous changelog entries would go here)
