# TanStack Form (Vue) renderer — pilot

Draws a formkit-ninja form from its structured read
(`GET schema/by-uuid/{id}/structured`, see `docs/structured_schema.md`) with
[TanStack Form](https://tanstack.com/form) for Vue, instead of FormKit. Issue #124.

It is a pilot: tested against one live form, SF_4_1, and not published to npm.

```vue
<StructuredFormView
  :form="structuredRead"
  :resolve-options="(source, answers) => fetchOptions(source, answers)"
  :translate="(key) => t(key.key)"
  @submit="(answers) => save(answers)"
/>
```

The application supplies the option lists (`resolveOptions`, given the option
source and the answers so far) and the translations (`translate`, given a text key).

## What it draws

- Text, email, phone, number, date (and `datepicker`), long text, select,
  dropdown (as a plain select), radio and checkbox fields.
- Groups: a named group nests its answers under its name, as FormKit does.
  A group with no name adds no level; FormKit gives one an automatic name
  such as `group_7`, which no other renderer can reproduce.
- `visible_when`. A field that is hidden again loses its answer, as FormKit
  drops a field whose `if` turns false. A hidden field asks for no option list.
- A `select` with no placeholder takes its first option once its list arrives,
  as FormKit's does, even a disabled "none" entry; a dropdown does not.
- An option's value is kept as given, so a number stays a number in the
  answers, as in FormKit. A disabled option cannot be chosen.
- The `required` rule, with the `text_keys.messages.required` text if given.

## What it refuses

A form it would show differently from FormKit is not drawn; the reasons are
listed instead (`problems()` in `src/rules.ts`): a FormKit string that still
decides a concern (`literals`), a FormKit expression in a prop it reads,
repeaters, date limits, calculations, conditions on whether a list has
options, conditions on a group or element, options that depend on a repeater
row, a checkbox's own on and off values, components, any validation rule
other than `required`, other field types, and two fields with the same name.

## Trying it by hand

`pnpm dev` serves a playground at http://127.0.0.1:5179/: SF_4_1 drawn by the
renderer, its structured read as editable JSON beside it, the submitted answers,
and the option-list requests. Its option lists and the Tetum labels are stand-ins.

## Working on it

With Node 24 and pnpm, run `pnpm install --frozen-lockfile`, then `pnpm typecheck` and `pnpm test`.
Without Node, in a container:

```bash
cd renderers/tanstack-vue
podman run --rm -v "$PWD":/work:z -w /work docker.io/library/node:24-slim \
  sh -c "corepack enable && pnpm install --frozen-lockfile && pnpm typecheck && pnpm test"
# the playground needs the port published: add -p 127.0.0.1:5179:5179 and run `pnpm dev`.
# Use `:z`, not `:Z`: `:Z` gives each container a private label, which locks the
# others (a running playground, say) out of the folder.
```

`fixtures/SF_4_1.structured.json` is written by `tests/test_sf41_pilot.py`
(`UPDATE_FIXTURES=1`), which fails if the two drift apart.
