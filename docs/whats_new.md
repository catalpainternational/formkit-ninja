# What's new in 8.0

8.0 stops writing the old submission history. Since 7.2 every save and delete has also been recorded as
events in the submission's own stream, and those events are the history now. The old history's rows are kept, read-only, so
anything that still reads them keeps working. The full list is in the
[changelog](https://github.com/catalpainternational/formkit-ninja/blob/main/CHANGELOG.md#unreleased).
For the previous release, see [What's new in 7.3](whats_new_7_3.md).

## The old history is no longer written

Up to 7.3, a database trigger copied every submission and every split row into the old history
tables (django-pghistory's `formkit_ninja_submissionevent` and
`formkit_ninja_separatedsubmissionevent`) each time one was created, changed or deleted. 8.0's
migration `0069_stop_recording_old_history` removes those six triggers. Saving, splitting and
deleting add nothing to those tables from then on.

What changes for an application:

- **Read history from the events.** Each `save()` and `delete()` is recorded in the
  `SubmissionEventRecord` table (or your sink's own log); `fold_versions(...)` and
  `answer_history(...)` turn those events into versions. Code that reads the old tables sees
  everything up to the upgrade and nothing after it.
- **Bulk writes now leave no record anywhere.** The old trigger saw every row write; the events see
  only `save()` and `delete()`. A queryset `.update()`, `bulk_create`, `bulk_update`, raw SQL, or a
  submission's owner being cleared when the user is deleted was recorded in the old history up to
  7.3 and is recorded nowhere from 8.0. For a submission that still exists, the application can call
  `record_reset` after the write; nothing can do that for a split row, or for a row deleted by raw SQL.
- **The old rows stay, and cannot be changed.** Both tables keep every row, readable through the
  same models (`Submission.pgh_event_model`, `SeparatedSubmission.pgh_event_model`), the same
  reverse name (`submission.events`) and the admin. A trigger refuses any insert, update or delete,
  so what you read there is exactly what 7.3 left. To erase rows on purpose (a person's history,
  say), run the delete inside
  `pgtrigger.ignore("formkit_ninja.SubmissionEvent:old_history_is_read_only")` (and
  `formkit_ninja.SeparatedSubmissionEvent:old_history_is_read_only` for the split rows).
- **There is no switch to keep recording.** The setting `FORMKIT_NINJA_PGHISTORY_RECORDING` is off,
  and setting it on stops the application at start-up with the check `formkit_ninja.E001`. To keep
  recording the old history, stay on 7.3.

## Tests that need an old history row

A test of code that reads the old history used to get its rows by saving. In 8.0 it makes them:

```python
from formkit_ninja.form_submission.old_history import add_old_history_row

submission.save()
add_old_history_row(submission, "update", at=some_time)
```

`add_old_history_row` writes the row 7.3's trigger would have written (a snapshot of the instance's
fields, the label, and the current `pghistory.context`), stepping round the read-only trigger for
that one write. For a delete, call it before `delete()`, which clears the instance's key.

## Going in a later release

The old history tables are dropped in a later major release, after the consumers' retention period.
These go with them, and warn with
`OldHistoryPendingDeprecationWarning` where they can:

| What | Warns |
|---|---|
| The two old history tables and their models (`Submission.pgh_event_model`, `SeparatedSubmission.pgh_event_model`), and the `submission.events` / `separated_submission.events` reverse names | no (a model cannot warn on read) |
| Their admin pages (`SubmissionEventAdmin`, `SeparatedSubmissionEventAdmin`) | no |
| `form_submission.old_history.add_old_history_row` | yes |
| The setting `FORMKIT_NINJA_PGHISTORY_RECORDING` and its check `formkit_ninja.E001` | no (the check already stops start-up) |

The warning `formkit_ninja.W001` (no events recorded) stays: it is about the events, not the old tables.

Turn the warning into an error in your test run to find what still leans on the old history:
`-W error::formkit_ninja.form_submission.old_history.OldHistoryPendingDeprecationWarning`.

The form schema's own history (`FormKitSchemaNode`'s django-pghistory tracking) is not part of this
change and keeps recording.

## Upgrading from 7.3

1. Make sure events are recorded. If `FORMKIT_NINJA_SUBMISSION_EVENT_SINK` names `NullSink`, 8.0
   records no history of any save; the check `formkit_ninja.W001` warns. Use `TableSink` or your own
   event log, and have it running before you upgrade.
2. Move every reader of the old history to the events, or accept that it stops at the upgrade.
3. Remove `FORMKIT_NINJA_PGHISTORY_RECORDING` from your settings if you set it.
4. Run `migrate`. The migration removes six triggers and adds two; no table or column changes.
5. In tests, replace "save to make old history" with `add_old_history_row`.
