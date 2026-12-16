# How a renderer finds a form (#124)

The first structured read (`schema/by-uuid/{id}/structured`, `schema/by-label/{label}/structured`)
found a form by its `FormKitSchema` row. Partisipa, the one consumer, has none: it names each form
by its top node. This note compares the ways a renderer could find a form. It was written as input
to a decision, and describes the code as it was then.

**Decided: option 4.** One form read, `form/{ref}` and `form/{ref}/structured`, takes a schema id,
a top node id or a schema label (not the form type name), and the two routes above were removed before any release used them
(`docs/structured_schema.md`, "Reading a whole form").

Facts are marked *(measured: how)* or *(inferred)*, as of formkit-ninja main ca0495e, before the
form read was built.

## Who calls the structured read today

Nobody outside this repository.

- No release contains it *(measured: `git tag --contains 73d23b5` is empty)*.
- Partisipa is the only catalpainternational project that depends on formkit-ninja. It pins
  `==7.4.*` *(measured: its `backend/pyproject.toml` on develop)*.
- Inside this repository, only `tests/test_structured_read.py` and `tests/test_sf41_pilot.py`
  call it. The second test writes the TanStack renderer's fixture.

So the read's shape can still change freely.

## How a consumer names a form

| Name | Where it lives | Rows in Partisipa |
|---|---|---|
| `FormKitSchema` id or label | `FormKitSchema` + `FormComponents` | 0 *(measured: a copy restored from production)* |
| Top node id | `FormKitSchemaNode` | one per form. Partisipa's own form list, `SubmissionForm.schema`, points at it *(measured: SF_4_1 → 988dec37)* |
| Form type name, the top node's `name` | `SchemaVersion`, the schema event stream | used by Partisipa's reports and events *(from notes)*. No read route |

## The options

### 1. A structured read that starts from a node

Add `node/{id}/structured`, built on the existing `structured_node()`.

- **Cost to formkit-ninja.** One route of a few lines. It is an eighth way to read a form,
  next to seven that already disagree about what they return (see "Related" below).
- **Cost to Partisipa's data.** None. It already knows every form's top node.
- **Undoing it.** Easy before a release. After a release, removing it is a breaking change.

### 2. Partisipa creates `FormKitSchema` rows

Create one row per form, pointing at its top node.

- **Cost to formkit-ninja.** None.
- **Cost to Partisipa.**
  - A data migration for 55 forms *(measured: `form_submission_submissionform` count)*.
  - Something that keeps the rows in step whenever a form is added, copied or renamed in the
    form editor. Nothing does that today *(inferred)*.
  - Two records that each say "this is a form" and can drift apart.
- **Undoing it.** Delete the rows. But a renderer that relied on them breaks.

### 3. Find a form by its form type name

Look the top node up by its `name` (`SF_4_1`). That is the name Partisipa's URLs, reports and
events already use.

- **Cost to formkit-ninja.** A route, plus a rule for two top nodes with the same name. Copied
  forms such as `CFM_2_FF_4` / `_A` / `_B` differ only by label *(from notes)*, so the name is
  not unique by construction *(inferred)*.
- **Cost to Partisipa's data.** None.
- **Undoing it.** Like option 1.

### 4. One form read that accepts any of the names

One module turns any form reference (top node id, schema id or label) into the form's tree.
It serves the tree either compiled for FormKit or structured. The existing routes become thin
callers of it.

- **Cost to formkit-ninja.** More than option 1: the module, plus moving five routes onto it.
- **What it fixes on the way.** `schema/by-uuid|by-label|all` today return only the top-level
  nodes, with no children and no options. `get_schema_values` defaults `recursive=False` and
  `options=False` *(measured: models.py:1247-1257)*. No test reads them successfully over HTTP
  *(measured: grep of tests/)*.
- **What it gives later.** One place to put a version for the whole form, which today does not
  exist (see "Related").
- **Cost to Partisipa's data.** None.
- **Undoing it.** Same as option 1 before a release.

Option 1 is the smallest step towards option 4. Option 4 is what an architecture review should
weigh.

## How each option handles the spike's three findings

**Drafts.** Partisipa's FormKit page refuses to save a form whose `SubmissionForm.status` is
`draft`, and says nothing when it does *(measured: `SubmissionForm.vue` saveOrSubmit, and the
spike)*.
- Every option leaves this to Partisipa. Draft status is its own policy, outside formkit-ninja.
- Option 2 would add a second place where a form's existence is recorded, but not its status.

**Option answers, text or number.** Both renderers send `$ida` option answers as text. Partisipa's
server stores them as numbers when it saves *(measured: TanStack's answers run through
`option_answers.normalised` equal FormKit's stored submission)*. This is Partisipa's rule. No
option changes it.

**Finding option questions by the `$ida(` text.** Partisipa's server, and by hand its browser,
find option questions by matching `$ida(` in the compiled FormKit text
(`option_answers.py`, `option-values.ts`).
- On a restated form this still works, because formkit-ninja compiles `option_source` back into
  that text *(measured: the spike)*.
- Options 1, 3 and 4 all hand the consumer `option_source` as data. With them, Partisipa could
  read `kind: ida` instead of parsing text, though nothing forces it to.
- Option 2 gives the same data through the existing routes.

## Related, found while looking

- **Updates are not per form.** Clients follow two global feeds, `list-nodes` and
  `list-related-nodes`, each with its own `latest_change`.
  - Adding a node to a form or removing it (`FormComponents`) moves neither feed *(measured:
    models.py has only an ordering trigger there)*.
  - Partisipa syncs the two feeds in separate steps, and rebuilds forms if either step
    succeeded. That can pair new nodes with old links *(measured: its `idaforms.ts`
    updateNodesFromNetwork)*.
- **The "a literal wins" rule is in two code paths.** `option_source` is decided inline in
  `get_node_values`, and the other four concerns in `_compile_structured`.
  - When a node had both an option group and an `option_source`, the option group won, but
    the structured read's `literals` did not list it *(inferred, not reproduced)*. Saving a node
    refuses that pairing, so only a bulk update or raw SQL could make one. The form read lists it,
    and a test pins that.
