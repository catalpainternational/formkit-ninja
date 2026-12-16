# Renderer-neutral forms: what other standards do, and what a second renderer needs

Research note, 2026-12-16. Background is issue catalpainternational/formkit-ninja#124: a stored form still carries FormKit code, so only
FormKit (Vue) can show it. Release 7.1.0 moved five concerns into structured fields
(`docs/structured_schema.md`). This note compares those fields with six other form standards. It then
asks what a TanStack Form (Vue) renderer, or a plain HTML form, would need from a stored form.

Versions read: HL7 FHIR R5 5.0.0, SDC IG 4.0.0 (STU4), FHIR Extensions Pack 5.4.1, ODK XForms spec
1.0.0 (2019-11-11) with the current ODK docs, SurveyJS `survey-core` 3.3.1 (npm, 2026-12-08), JSON
Forms 3.9.0, react-jsonschema-form 6.11.1 (7.0.0-beta.4 also out), formio.js `master`
(`@formio/js` 5.1.0-dev.2, `@formio/core` 2.5.1-rc.6, so no released version was checked), JSON
Schema 2020-12, JSON Logic (jsonlogic.com), and `@tanstack/vue-form` / `@tanstack/form-core` 1.33.6
(npm, published 2026-11-26; source read at TanStack/form `main` 13b8412, 2026-12-10). Statements about
formkit-ninja come from reading this repository at the start of branch `docs/renderer-neutral-research`
(based on 5e84ed5).

## 1. Summary

Every standard keeps a form's behaviour as data next to each field, and the patterns are the same
across them. A field has a show/hide rule. A choice field refers to a named option list, and a filter
on that list makes a cascade. Words are either translation keys or per-language maps. A calculated
value is set on the field that receives it. A repeating group is an array of rows, and a rule inside a
row can refer to its own row. Validation rules are named and each carries its own message. A version
of the form is stamped on every set of answers. For conditions, the standards that are built to be
portable (FHIR, JSON Forms, Form.io) all offer a small closed vocabulary of conditions. Almost all of
them also offer an expression language for the cases that vocabulary cannot express. formkit-ninja's structured fields follow these patterns
already. What is missing is mostly small: "any" as well as "all", comparisons such as greater than,
conditions that refer to a field in the same repeater row, a rule for what happens to a hidden field's
answer, and validation and calculations stored as data rather than as FormKit strings and client
helper names. The gap that mattered most when this note was written, that the read API served only
the compiled FormKit output, has since been closed: a form can now be read as structured data
(`schema/by-uuid/{id}/structured`, `docs/structured_schema.md`).

TanStack Form (Vue) is a realistic first renderer if its scope is kept small. It provides the hard
parts that a library should own: nested and array answer state, repeater operations, validation timing
(on change, on blur, on submit, async), standard validation-schema support, and listeners for linked
fields. It does not render anything from a schema, and nobody publishes a schema-driven layer for its
Vue adapter. The renderer would therefore be our own recursive component. That component maps each
field type to a widget, checks `visible_when`, loads option lists, resolves translation keys and turns
our validation rules into validator functions. For forms without repeaters and calculations this is a
few hundred lines of
code (inferred, not built). Repeaters, calculations and clearing hidden answers each add a clear but
separate piece of work. A plain HTML form covers required, limits, patterns and fixed option lists
natively, but every condition, cascade, calculation and repeater needs script.

## 2. Comparison

| Concern | formkit-ninja today | FHIR R5 + SDC | ODK XLSForm / XForms | SurveyJS | JSON Forms / RJSF | Form.io |
|---|---|---|---|---|---|---|
| 1. Visibility | `visible_when`: list, all must hold; `answered`, `equals`, `not_equals`, `source_not_empty` | `enableWhen` list (`exists = != > < >= <=`) + `enableBehavior` all/any; `enableWhenExpression` (FHIRPath) | `relevant` XPath expression | `visibleIf`/`enableIf`/`requiredIf` expressions | JSON Forms `rule` SHOW/HIDE/ENABLE/DISABLE with schema, LEAF, AND/OR conditions; RJSF only schema `dependencies`/`if-then-else` | `conditional`: simple `{conjunction, conditions[{component, operator, value}]}` or JSON Logic or JS |
| 2. Option lists | `option_group` inline, or `option_source` reference (`ida`, `locations`, `named`) with field-ref filters; options resolved by the consumer | `answerOption`, `answerValueSet` (canonical), `answerExpression`; cascade by expression on the value set | `choices` sheet `list_name`; `choice_filter`; `select_one_from_file` | `choices`, `choicesByUrl` with `{field}` in URL, `choicesFromQuestion`, `choicesVisibleIf` | `enum` / `oneOf {const, title}`; no remote source | `dataSrc` values/url/resource/custom; `refreshOn` for cascades |
| 3. Translations | `text_keys`: key + optional context; catalogs on the client | `translation` extension on every string (`lang`, `content`) | `label::Language (code)` columns; XForms `itext` | per-string locale map `{"default", "fr"}` | JSON Forms `i18n` key + `translate()`; RJSF none built in (not verified) | renderer `i18n` map keyed by the English text |
| 4. Date limits / constraints | `date_constraints`: min/max = a sibling field; `min`/`max`/`step` columns | `minValue`/`maxValue` extensions, dynamic via `cqf-expression` | `constraint` expression (`. >= ${start}`, `today()`) | `min`/`max`, `minValueExpression`/`maxValueExpression` | JSON Schema `minimum`/`maximum`; `format: date` is an annotation only | `datePicker.minDate/maxDate`; `validate.min/max` |
| 5. Calculated values | `calculation`: names a client helper run `onChange` of the source field | `calculatedExpression`, `initialExpression`, `variable` (FHIRPath) on the target | `calculate` row + `calculation` expression; `trigger` | `calculatedValues`, `expression` question, `setValueExpression` | none | `calculateValue` (JS string) |
| 6. Repeating groups | FormKit `repeater` node, `min`/`max`; `per_index` only on option-source field refs | `repeats` on a group, `minOccurs`/`maxOccurs` | `begin_repeat`, `repeat_count`, relative paths, `indexed-repeat()` | `paneldynamic` / `matrixdynamic`, `{panel.q}` refs | JSON Schema `type: array` + `items` | DataGrid / EditGrid; conditions see `row` |
| 7. Validation + messages | FormKit `validation` string in node JSON (e.g. 5 rule names in live forms); messages via `text_keys.messages`; server `validators` strings for code generation | `required`, `maxLength`, `targetConstraint {key, severity, expression, human}` | `constraint` + `constraint_message`, `required_message` | `validators [{type, text, ...}]` | JSON Schema keywords + ajv; messages via `translateError` / `ajv-errors` | `validate {required, pattern, custom, json, customMessage}` |
| 8. Versioning | `SchemaVersion` per form type (integer, minted by a migration or a design save); each submission event carries `schema_version` | `url` + `version`; response cites `questionnaire` canonical, `url\|version` | settings `version`; stamped on the submission's root | none in the form JSON | none beyond `$id` | form revisions; submission carries `_fvid` |

## 3. The standards in detail

### 3.1 HL7 FHIR R5 Questionnaire and SDC

FHIR is the most thorough standard. Its main lesson is that a small closed condition vocabulary
covers most needs, and an expression language sits alongside it only as an escape hatch.

1. **Visibility.** `item.enableWhen` holds `question` (a linkId), `operator` and `answer[x]`. The
   operators are exactly `exists | = | != | > | < | >= | <=`, and `exists` takes a boolean answer
   ([R5 Questionnaire.item.enableWhen](https://hl7.org/fhir/R5/questionnaire-definitions.html#Questionnaire.item.enableWhen)).
   `item.enableBehavior` is `all | any` and must be given when there is more than one condition
   ([R5 enableBehavior](https://hl7.org/fhir/R5/questionnaire-definitions.html#Questionnaire.item.enableBehavior)).
   `item.disabledDisplay` is `hidden | protected` (new in R5)
   ([R5 disabledDisplay](https://hl7.org/fhir/R5/questionnaire-definitions.html#Questionnaire.item.disabledDisplay)).
   SDC adds `enableWhenExpression` (FHIRPath or CQL) for and/or/not logic. It cannot be combined
   with `enableWhen`, and the IG says to prefer `enableWhen` when it is enough
   ([SDC expressions](https://hl7.org/fhir/uv/sdc/STU4/en/expressions.html#enableWhenExpression)).
   For hidden items, "no answers are stored for non-enabled content"
   ([SDC behavior](https://hl7.org/fhir/uv/sdc/STU4/en/behavior.html#enableWhen)).
   **Repeaters:** `enableWhen.question` refers to "the nearest question occurrence reachable by
   tracing first the 'ancestor' axis and then the 'preceding' axis and then the 'following' axis".
   Several equally near matches, as with a question in a separate repeating group, are an error, and
   the spec points to `enableWhenExpression` for that case
   ([R5 enableWhen.question](https://hl7.org/fhir/R5/questionnaire-definitions.html#Questionnaire.item.enableWhen.question)).
   In practice, a condition inside a repeating group refers to its own row by default.
2. **Option lists.** `answerOption` holds an inline list. `answerValueSet` refers to a named,
   versionable list by canonical URL. The two cannot both be set (rule que-4,
   [R5](https://hl7.org/fhir/R5/questionnaire-definitions.html#Questionnaire.item.answerValueSet)).
   SDC adds `answerExpression`, which computes the list
   ([SDC](https://hl7.org/fhir/uv/sdc/STU4/en/expressions.html#answerExpression)). It also adds a
   `cqf-expression` on `answerValueSet` that picks the value set from earlier answers, which is the
   official cascade
   ([SDC behavior](https://hl7.org/fhir/uv/sdc/STU4/en/behavior.html#answerValueSetExpression)), and
   `answerOptionsToggleExpression`, which enables or disables listed options
   ([SDC](https://hl7.org/fhir/uv/sdc/STU4/en/expressions.html#answerOptionToggleExpression)).
3. **Translations.** The `translation` extension (`lang`, `content`) can go on any string or
   markdown and repeats once per language
   ([extension](https://hl7.org/fhir/extensions/en/StructureDefinition-translation.html)). So the
   words travel inside the form rather than as keys.
4. **Limits.** The `minValue` and `maxValue` extensions apply to dates, times and numbers. With
   `cqf-expression` the limit can be dynamic, and the spec's example is "today() - 18 years"
   ([SDC behavior#minValue](https://hl7.org/fhir/uv/sdc/STU4/en/behavior.html#minValue)). Other
   limits are `maxLength`, `minLength`, `maxDecimalPlaces`, and `minQuantity`/`maxQuantity`. The
   `regex` extension is deprecated in favour of `targetConstraint`, because a constraint carries a
   human-readable message
   ([regex](https://hl7.org/fhir/extensions/en/StructureDefinition-regex.html)).
5. **Calculations.** `calculatedExpression` recalculates continuously, and once a user edits the
   value it SHOULD stop changing. `initialExpression` runs once. A named `variable` works on the
   form or on a field. All of these are FHIRPath placed on the **target** field
   ([SDC expressions](https://hl7.org/fhir/uv/sdc/STU4/en/expressions.html#calculatedExpression)).
   FHIRPath has `sum()`, `count()`, `min()`, `max()` and `avg()`.
6. **Repeating groups.** `item.repeats` on a group stores each row as a separate response item
   with the same linkId. `minOccurs` and `maxOccurs` are extensions
   ([SDC behavior#repeats](https://hl7.org/fhir/uv/sdc/STU4/en/behavior.html#repeats)).
7. **Validation.** `targetConstraint` holds `key`, `severity` (error | warning), `expression` and
   `human` (the message)
   ([extension](https://hl7.org/fhir/extensions/en/StructureDefinition-targetConstraint.html)).
   `required` is a core element.
8. **Versioning.** A form has `Questionnaire.url` plus `version`; R5 adds `versionAlgorithm[x]`.
   A response's `QuestionnaireResponse.questionnaire` is a canonical reference, which can pin a
   version as `url|version`
   ([R5 references](https://hl7.org/fhir/R5/references.html#canonical);
   [QuestionnaireResponse](https://hl7.org/fhir/R5/questionnaireresponse-definitions.html#QuestionnaireResponse.questionnaire)).
   An explicit rule that a response SHOULD pin the version: (not verified).

### 3.2 ODK XForms and XLSForm

ODK is the field-survey standard closest to our domain. It stores everything as XPath expressions in
spreadsheet columns.

1. **Visibility.** The `relevant` column takes an XPath boolean
   ([ODK form logic](https://docs.getodk.org/form-logic/#conditionally-showing-questions)). When it
   is false, the node and its children are **dropped from the submission**
   ([XForms spec, bind attributes](https://getodk.github.io/xforms-spec/#bind-attributes)). Fields
   are referred to as `${name}`, `.` (this field) and `..` (the parent group or repeat row), with
   relative paths and predicates
   ([ODK variables](https://docs.getodk.org/form-logic/#variables),
   [advanced paths](https://docs.getodk.org/form-logic/#advanced-xpath-paths)). Inside a repeat,
   `${name}` resolves to the same row, and `current()` and `position(..)` reach other rows
   ([xforms-spec current()](https://getodk.github.io/xforms-spec/#fn:current);
   [dynamic defaults in repeats](https://docs.getodk.org/form-logic/#dynamic-defaults-in-repeats)).
   Operators are `and or = != < > <= >=`, and functions include `selected()`, `count-selected()`,
   `not()`, `if()` and `coalesce()`
   ([operators and functions](https://docs.getodk.org/form-operators-functions/)).
2. **Option lists.** A `choices` sheet groups options by `list_name`, and a field says
   `select_one <list_name>`. `choice_filter` is an expression over the option list's own columns,
   e.g. `category=${job_category}`, and it is how cascades are built
   ([filtering options](https://docs.getodk.org/form-logic/#filtering-options-in-select-questions)).
   Large lists come from an attached file: `select_one_from_file x.csv`, with extra CSV columns
   usable in `choice_filter`
   ([form datasets](https://docs.getodk.org/form-datasets/#building-selects-from-csv-files)).
   **This is the same shape as our `option_source` with an `ida` filter.**
3. **Translations.** Columns are named `label::English (en)`, and the same goes for hint,
   `constraint_message` and `required_message`. There is no fallback: an empty cell shows nothing
   ([form language](https://docs.getodk.org/form-language/)). In XForms the words become `itext`
   entries referred to by id ([xforms-spec languages](https://getodk.github.io/xforms-spec/#languages)).
4. **Limits.** `constraint` is an expression, e.g. `. >= ${start}` or `. <= today()`, and it is not
   checked on an empty answer
   ([validating responses](https://docs.getodk.org/form-logic/#validating-and-restricting-responses)).
5. **Calculations.** A `calculate` row with a `calculation` expression is a hidden field that is
   saved. `trigger` limits recalculation to named source fields
   ([calculations](https://docs.getodk.org/form-logic/#calculations);
   [triggers](https://docs.getodk.org/form-logic/#multiple-triggers)).
6. **Repeating groups.** `begin_repeat` / `end_repeat`, with `repeat_count` and `indexed-repeat()`
   ([repeats](https://docs.getodk.org/form-logic/#repeating-questions)). Lowering `repeat_count` does
   not delete data.
7. **Validation.** `constraint` + `constraint_message`, and `required` + `required_message`. Both
   messages can be translated.
8. **Versioning.** The settings sheet has `form_id` and `version`. The version is stamped on the
   submission's root element and "tells the receiving server how to process the submission"
   ([xforms-spec primary instance](https://getodk.github.io/xforms-spec/#primary-instance)). In ODK
   Central, each publish needs a new version. Fields can be added or removed, but a field's type
   cannot change except to text, and a rename counts as a removal plus an addition
   ([Central forms](https://docs.getodk.org/central-forms/#updating-forms-to-a-new-version)).

### 3.3 SurveyJS

SurveyJS uses an expression language throughout and has the richest built-in behaviour. It is also
the least portable: only its own library evaluates its expressions.

1. **Visibility.** `visibleIf`, `enableIf` and `requiredIf` take an expression string
   ([question API](https://surveyjs.io/form-library/documentation/api-reference/question#visibleIf)).
   Operators are `empty`, `notempty`, `=`, `!=`, `>`, `<`, `>=`, `<=`, `contains`, `notcontains`,
   `anyof`, `noneof`, `allof`, `and`, `or` and `!`, and custom functions can be registered
   ([conditional logic](https://surveyjs.io/form-library/documentation/design-survey/conditional-logic)).
   **Repeaters:** `{panel.q}` is a sibling in the same dynamic-panel row, `{prevPanel.q}` is the row
   before, `{q}` is top level, and `{row.q}` is the matrix form.
2. **Option lists.** `choices` items can carry their own `visibleIf`. `choicesByUrl` cascades
   through a `{field}` placeholder in the URL
   ([choicesByUrl](https://surveyjs.io/form-library/documentation/api-reference/choicesrestful)).
   `choicesFromQuestion` copies choices from another field, and `choicesVisibleIf` filters with
   `{item}` ([select base](https://surveyjs.io/form-library/documentation/api-reference/questionselectbase#choicesVisibleIf)).
3. **Translations.** Any string can be a locale map `{"default": "...", "fr": "..."}`, which falls
   back to `default` ([localization](https://surveyjs.io/form-library/documentation/survey-localization)).
4. **Limits.** `min` and `max` hold fixed values, and `minValueExpression` / `maxValueExpression`
   compute them (e.g. `today(-1)`)
   ([text entry](https://surveyjs.io/form-library/documentation/api-reference/text-entry-question-model#minValueExpression)).
5. **Calculations.** `calculatedValues [{name, expression, includeIntoResult}]`, an `expression`
   question, `setValueExpression` and `triggers`
   ([question#setValueExpression](https://surveyjs.io/form-library/documentation/api-reference/question#setValueExpression);
   [expression model](https://surveyjs.io/form-library/documentation/api-reference/expression-model#expression)).
6. **Repeating groups.** `paneldynamic` with `templateElements`, `minPanelCount` and
   `maxPanelCount`. Its answer is an array of objects
   ([dynamic panel](https://surveyjs.io/form-library/documentation/api-reference/dynamic-panel-model#templateElements)).
7. **Validation.** `validators: [{type, text, ...}]` with the types `numeric`, `text`, `regex`,
   `email`, `expression` and `answercount`; `text` is the message
   ([data validation](https://surveyjs.io/form-library/documentation/data-validation#built-in-client-side-validators)).
8. **Versioning.** The form JSON has no version property, measured by a grep of `survey.ts`.
   Answers are plain JSON keyed by question name, and any link to a form version is left to the host.

### 3.4 JSON Forms and react-jsonschema-form

Both libraries store the answer shape as JSON Schema. JSON Forms adds a separate UI schema for layout
and show/hide rules.

1. **Visibility.** A JSON Forms `rule: {effect, condition}` has the effects `SHOW`, `HIDE`,
   `ENABLE` and `DISABLE` ([rules](https://jsonforms.io/docs/uischema/rules#rule-effect)). The
   source also has `READONLY`/`WRITABLE` and the condition kinds `SchemaBased {scope, schema}`,
   `LEAF {scope, expectedValue}`, `AND`/`OR {conditions}` and a JS-function kind
   ([uischema.ts](https://github.com/eclipsesource/jsonforms/blob/master/packages/core/src/models/uischema.ts)).
   The docs page describes only the schema-based kind. A schema-based condition reuses JSON Schema
   as the condition language, e.g. `{"scope": "#/properties/x", "schema": {"const": "yes"}}`. By
   default a missing value passes; `failWhenUndefined` changes that
   ([rule condition](https://jsonforms.io/docs/uischema/rules#rule-condition)). RJSF has no
   show/hide rule; conditional fields come from schema `dependencies`, `dependentSchemas` or `oneOf`
   ([RJSF dependencies](https://rjsf-team.github.io/react-jsonschema-form/docs/json-schema/dependencies#schema-dependencies)).
   JSON Schema 2020-12 itself has `if`/`then`/`else` and `dependentSchemas`
   ([core §10.2.2](https://json-schema.org/draft/2020-12/json-schema-core#section-10.2.2.1)).
2. **Option lists.** `enum`, or `oneOf: [{const, title}]`
   ([JSON Forms multiple choice](https://jsonforms.io/docs/multiple-choice);
   [RJSF enum labels](https://rjsf-team.github.io/react-jsonschema-form/docs/json-schema/single#custom-labels-for-enum-fields)).
   Neither has a built-in remote or cascading source (not verified beyond those pages).
3. **Translations.** The JSON Forms renderer takes `i18n: {locale, translate, translateError}`.
   Keys come from an `i18n` property on the element, or default to the property path, e.g.
   `<key>.label` and `<key>.error.<keyword>`
   ([JSON Forms i18n](https://jsonforms.io/docs/i18n)). This is the same "keys in the form,
   catalogs in the app" model as our `text_keys`. RJSF i18n: (not verified; docs page 404).
4. **Limits.** JSON Schema `minimum`, `maximum`, `minLength` and `pattern`
   ([validation spec §6](https://json-schema.org/draft/2020-12/json-schema-validation#section-6.2.2)).
   `format: "date"` is only an annotation by default; checking it is optional
   ([§7.2](https://json-schema.org/draft/2020-12/json-schema-validation#section-7.2.1)). Date limits
   (`formatMinimum`) are an ajv extension, not part of the standard
   ([ajv-formats](https://github.com/ajv-validator/ajv-formats)).
5. **Calculations.** None in either (not verified beyond the docs read).
6. **Repeating groups.** `type: array` with `items`. A JSON Forms array control takes
   `options.detail`, a UI schema for each row
   ([controls](https://jsonforms.io/docs/uischema/controls)). That rule scopes inside a row resolve
   against the row: (not verified).
7. **Validation.** ajv runs the JSON Schema. Messages go through `translateError` (JSON Forms), or
   `customValidate` / `transformErrors` (RJSF)
   ([RJSF validation](https://rjsf-team.github.io/react-jsonschema-form/docs/usage/validation)), or
   ajv-errors' `errorMessage` ([ajv-errors](https://github.com/ajv-validator/ajv-errors)).
8. **Versioning.** Nothing beyond `$id` / `$schema`
   ([core §8](https://json-schema.org/draft/2020-12/json-schema-core#section-8.2.1)).

### 3.5 Form.io

1. **Visibility.** `conditional` takes one of three shapes: the legacy `{show, when, eq}`, the
   simple `{show, conjunction: "all"|"any", conditions: [{component, operator, value}]}`, and the
   JSON Logic `{json: ...}`
   ([BaseComponent.ts](https://github.com/formio/core/blob/master/src/types/BaseComponent.ts);
   [conditions.ts](https://github.com/formio/core/blob/master/src/utils/conditions.ts)). There is
   also `customConditional`, a JavaScript string. The simple operators are `isEmpty` (verified),
   plus `isEqual`, `isNotEqual`, `isNotEmpty`, `lessThan`, `greaterThan`, `…OrEqual`, the
   `dateGreaterThan` family, `includes`, `notIncludes`, `startsWith` and `endsWith`. These others
   are inferred from the class names in
   [conditionOperators](https://github.com/formio/formio.js/tree/master/src/utils/conditionOperators)
   and were not each verified. `clearOnHide` defaults to true. **Repeaters:** conditions receive
   `row`, the current row's data, and simple conditions resolve paths using the row index.
2. **Option lists.** `dataSrc` is one of `values|json|url|resource|custom`, with `filter`.
   `refreshOn` names the field whose change reloads the list, which is how cascades work
   ([Component.ts](https://github.com/formio/core/blob/master/src/types/Component.ts)).
3. **Translations.** The renderer option `i18n: {es: {"First Name": "Nombre"}}` is keyed by the
   English text ([translations](https://help.form.io/dev/form-development/translations/embedded-translations.md)).
4. **Limits.** `datePicker.minDate` / `maxDate`, and `validate.min` / `max` / `pattern`.
5. **Calculations.** `calculateValue` is a JavaScript string; `allowCalculateOverride` and
   `calculateServer` are flags. Whether `calculateValue` accepts JSON Logic: (not verified).
6. **Repeating groups.** DataGrid and EditGrid.
7. **Validation.** `validate {required, pattern, custom (JS), json (JSON Logic), customMessage}`,
   with per-error message overrides in `errors`.
8. **Versioning.** Form revisions. A submission records the form version as `_fvid`
   ([form revisions](https://form.io/features/form-revisions)).

### 3.6 JSON Logic as a portable expression format

A JSON Logic rule is itself JSON: `{"==": [{"var": "a"}, 1]}`. `var` takes dot paths and a default.
The operators are `if`, `==`, `===`, `!=`, `!==`, `!`, `!!`, `and`, `or`, `>`, `>=`, `<`, `<=`
(with a between form), `+ - * / %`, `min`, `max`, `in`, `cat`, `substr`, `missing`, `missing_some`,
`map`, `filter`, `reduce`, `all`, `some`, `none` and `merge`
([operations](https://jsonlogic.com/operations.html)). Because it is data, a server can validate it,
walk it and rewrite field names inside it. A string expression language allows none of these without
a parser. Implementations:

| Library | Language | Latest release | Notes |
|---|---|---|---|
| [json-logic-js](https://github.com/jwadhams/json-logic-js) | JS | 2.0.5, 2024-07-09 | slow-moving; 68 open issues |
| [json-logic-py](https://github.com/nadirizr/json-logic-py) | Python | 0.6.3, 2015 | effectively unmaintained |
| [panzi-json-logic](https://github.com/panzi/panzi-json-logic) | Python | 1.0.1, 2021-09-12 | pure Python |

Form.io uses JSON Logic for conditions and validation.

## 4. TanStack Form (Vue)

Checked versions: `@tanstack/vue-form` 1.33.6 and `@tanstack/form-core` 1.33.6, both published
2026-11-26 (npm registry); source at TanStack/form `main` 13b8412 (2026-12-10). Line numbers below
refer to that commit.

**What it gives a renderer**

- **Answer shape and names.** `defaultValues` is a plain nested object. Field names are typed paths
  in dot and bracket form, such as `details.email` and `people[0].name`
  ([DeepKeys, util-types.ts:178](https://github.com/TanStack/form/blob/main/packages/form-core/src/util-types.ts);
  [validation guide](https://tanstack.com/form/latest/docs/framework/vue/guides/validation)).
  That type checking does not help a renderer that only learns field names when a stored form loads.
  The renderer works with plain strings, and the types drop away (inferred).
- **Repeaters.** `<form.Field name="people" mode="array">`, with row fields named
  `` `people[${i}].name` ``
  ([arrays guide](https://tanstack.com/form/latest/docs/framework/vue/guides/arrays)).
  `pushValue`, `insertValue`, `replaceValue`, `removeValue`, `swapValues`, `moveValue` and
  `clearValues` are available
  ([basic concepts#array-fields](https://tanstack.com/form/latest/docs/framework/vue/guides/basic-concepts#array-fields);
  FieldApi.ts:1105-1214). `removeValue` deletes the row's values and field state (FormApi.ts:2691,
  2799).
- **Validators.** Field-level and form-level validators run on `onMount`, `onChange`, `onBlur` and
  `onSubmit`, each with an async form, plus `onChangeAsyncDebounceMs` (FieldApi.ts:204-264,
  FormApi.ts:200-229). A form-level validator can return
  `{form, fields: {"people[0].name": "..."}}`, which puts errors on the named fields
  ([validation#field vs form level](https://tanstack.com/form/latest/docs/framework/vue/guides/validation#validation-at-field-level-vs-at-form-level)).
  This is also the place to map server-side errors back onto fields.
- **Standard Schema.** A Zod, Valibot or ArkType schema goes straight into a validator slot, with no
  adapter
  ([validation#standard-schema-libraries](https://tanstack.com/form/latest/docs/framework/vue/guides/validation#standard-schema-libraries);
  standardSchemaValidator.ts). The version in which adapters stopped being needed: (not verified).
- **Linked fields.** `validators.onChangeListenTo: ["start_date"]` re-runs a field's validator when
  another field changes
  ([linked fields](https://tanstack.com/form/latest/docs/framework/vue/guides/linked-fields)).
  This covers our date limits that depend on another field. The `listeners` prop
  (`onChange`, `onBlur`, `onMount`, `onUnmount`, `onSubmit`, with debounce) runs side effects such as
  `form.setFieldValue(...)` ([listeners](https://tanstack.com/form/latest/docs/framework/vue/guides/listeners)).
  This is how a calculated total would be wired; there is no declarative "computed field".
- **Conditional rendering.** `form.useSelector(state => ...)` or the `<form.Subscribe>` slot
  ([basic concepts#reactivity](https://tanstack.com/form/latest/docs/framework/vue/guides/basic-concepts#reactivity)).
  `form.useStore` is marked deprecated in vue-form `useForm.tsx`.

**What it does not give**

- **A hidden field keeps its answer.** Unmounting a field (FieldApi.ts:905-985) aborts its
  validation and resets its state, but never touches `values`. There is no option to drop a value on
  unmount. The renderer must call `form.deleteField(name)` (FormApi.ts:2691) itself, according to
  whatever policy we choose.
  FHIR, ODK and Form.io all drop or clear hidden answers by default (section 3), so this has to be
  a stated decision, not left to chance.
- **No schema-driven layer.** TanStack does not publish a JSON-schema or schema-driven renderer.
  The relevant discussions have no answers ([#1294](https://github.com/TanStack/form/discussions/1294),
  [#1202](https://github.com/TanStack/form/discussions/1202)). Third-party attempts are React-only
  and small: Formedible had 47 stars and a last push on 2026-10-20 (measured: GitHub search,
  2026-12-16). Nothing turned up for Vue.
- **Vue is behind React.** `@tanstack/vue-form` exports `useForm`, `useField`, `useFormGroup` and
  `useSelector`/`useStore`. React also exports `createFormHook`, `withForm`, `withFieldGroup` and
  `AppField`. The Vue guides have no form-composition, UI-libraries or focus-management pages
  (measured: `packages/vue-form/src/index.ts` against `packages/react-form/src/index.ts`, and the
  `docs/framework/{vue,react}/guides` folders). A Vue renderer is therefore a hand-written recursive
  component and does not use a composition helper.

**Verdict.** It is a reasonable small project if the first scope is a form with no repeaters and no
calculations. TanStack owns the answer state and validation timing. We would write a widget map (our
inputs to Vue components; FormKit Pro widgets such as currency and dropdown would need replacements),
a `visible_when` evaluator (about 30 lines for today's four operators, inferred), an option loader
for `option_group` and for each `option_source` kind, a translation-key resolver, and a converter
from our validation rule names to validator functions. Repeaters, calculations and hidden-answer
clearing each add a separate, well-understood piece. Nothing found is missing in a way that blocks the
work. What would make it ambitious is matching every FormKit Pro widget and the existing client
helpers (`$formula.*`, `$setDisabledDays`, `$ida`, `$getLocations`) in the first release.

## 5. Plain HTML form

Native HTML covers these (WHATWG HTML, living standard):

| Concern | Native support |
|---|---|
| Required | [`required`](https://html.spec.whatwg.org/multipage/input.html#attr-input-required) |
| Date and number limits | [`min`/`max`](https://html.spec.whatwg.org/multipage/input.html#attr-input-min) on `type=date` and `type=number`; [`step`](https://html.spec.whatwg.org/multipage/input.html#attr-input-step) |
| Text rules | [`pattern`](https://html.spec.whatwg.org/multipage/input.html#attr-input-pattern), [`minlength`/`maxlength`](https://html.spec.whatwg.org/multipage/form-control-infrastructure.html#attr-fe-minlength) |
| Fixed option lists | [`select`/`optgroup`/`option`](https://html.spec.whatwg.org/multipage/form-elements.html#the-select-element), [`datalist`](https://html.spec.whatwg.org/multipage/form-elements.html#the-datalist-element) |
| Grouping | [`fieldset`](https://html.spec.whatwg.org/multipage/form-elements.html#attr-fieldset-disabled); `disabled` on a fieldset disables everything inside it |
| Custom messages | [`setCustomValidity`, `checkValidity`, `reportValidity`, `validity`](https://html.spec.whatwg.org/multipage/form-control-infrastructure.html#the-constraint-validation-api) ([ValidityState, MDN](https://developer.mozilla.org/en-US/docs/Web/API/ValidityState)) |

Two rules matter for show/hide. A disabled control is "barred from constraint validation"
([spec](https://html.spec.whatwg.org/multipage/form-control-infrastructure.html#barred-from-constraint-validation)),
and it is left out of the submission
([constructing the entry list, step 5.1](https://html.spec.whatwg.org/multipage/form-control-infrastructure.html#constructing-the-form-data-set)).
The `hidden` attribute does neither: a hidden `required` field still blocks submission
([interactively validate the constraints](https://html.spec.whatwg.org/multipage/form-control-infrastructure.html#interactively-validate-the-constraints)).
So a plain renderer should hide a condition's fields **and** disable their `fieldset`, which also
gives the "drop hidden answers" behaviour of FHIR and ODK for free.

These need script: show/hide conditions, cascading options, calculations (the
[`output`](https://html.spec.whatwg.org/multipage/form-elements.html#the-output-element) element
only displays a value that script works out), and repeaters (a
[`template`](https://html.spec.whatwg.org/multipage/scripting.html#the-template-element) must be
cloned by script). A date limit that depends on another field also needs script, to update `min`.
HTML field names are flat strings, so nested and repeater answers need a naming convention such as
`people[0].name` that the server parses (inferred). Translation is done on the server when the page
is rendered.

A plain HTML renderer is useful as a minimum check that a form makes sense without FormKit. It is a
poor first target for forms with repeaters or cascades, because then the script it needs grows into a
small form library of its own.

## 6. Gaps in formkit-ninja's vocabulary

Compared with the module code as it is today (`conditions.py`, `option_sources.py`, `text_keys.py`,
`date_constraints.py`, `calculations.py`, `models.py`, `api.py`):

1. **The structured fields could not be read over the API (closed since, by pull request #162).**
   When this note was written, the read endpoints (`schema/by-uuid`,
   `schema/all`, `node/{id}`, `list-nodes`) returned `formkit_schema` types, i.e. the compiled FormKit
   output. `visible_when`, `option_source`, `text_keys`, `date_constraints` and `calculation` appeared
   in `api.py` only on the write models and were excluded from the node JSON on write.
   `formkit_schema.py` did not mention them (measured: grep of both files at 5e84ed5). A
   second renderer could not use them until some read endpoint returned them. The `/structured`
   endpoints now do.
2. **Conditions: "all" only.** `to_if_expression` joins with `&&`. There is no "any", unlike FHIR
   `enableBehavior`, JSON Forms `OR` and Form.io `conjunction: "any"`. There is no nesting or `not`.
3. **Conditions: few operators.** `Condition.operator` is `answered | equals | not_equals`. Missing,
   compared with FHIR and Form.io: `greater_than`, `less_than` and their or-equal forms (numbers and
   dates), "not answered" (FHIR `exists: false`, Form.io `isEmpty`), and "includes" for multi-select
   and checkbox answers (SurveyJS `contains`/`anyof`, ODK `selected()`, Form.io `includes`). `answered`
   compiles to JavaScript truthiness (`$get(f).value`), so `0`, `false` and `""` count as unanswered.
   A second renderer has to copy that rule exactly, or the rule should be defined as "not empty".
4. **Conditions cannot refer to the same repeater row.** `FieldRef` in `option_sources.py` has
   `per_index`, but `Condition` has only `field`. A condition on a field inside a repeater has no
   stored way to say "this row", as FHIR's nearest-ancestor rule, ODK's relative paths, SurveyJS
   `{panel.q}` and Form.io `row` do.
5. **No policy for hidden answers.** Nothing states whether a hidden field's answer is kept, cleared
   or left out of the submission. FHIR and ODK leave it out, and Form.io clears it by default.
   TanStack keeps it unless told otherwise. FormKit's own behaviour here was not checked
   (not verified).
6. **Date limits: sibling fields only.** `DateConstraints` accepts only `min_field` and `max_field`
   names. There is no fixed date, no "today", and no offset (FHIR `minValue` + expression, ODK
   `today()`, SurveyJS `today(n)`). The bound must be a sibling, and a field outside the repeater or
   in the same row cannot be named. The client helper `$setDisabledDays` is named in the output, not
   the data, which is fine.
7. **Calculations name a client helper.** `Calculation.formula` is a path to a client function, set
   on the **source** field and run `onChange`. Every standard puts the calculation on the **target**
   field as an expression its inputs can be read from (FHIR `calculatedExpression`, ODK `calculation`,
   SurveyJS `setValueExpression`, Form.io `calculateValue`). With only a helper name, another renderer
   has to reimplement each helper, and the server cannot recompute or check a total.
8. **Validation is still a FormKit string.** Rules live in the node JSON's `validation` prop
   (`formkit_schema.py:107`), e.g. `required|number|shouldNotAcceptNegativeValue`, which is FormKit's
   pipe syntax with FormKit-registered custom rules. The issue's audit counts 33 uses of 5 rules.
   Messages are already structured (`text_keys.messages`), so rule names and their parameters are
   the only part missing. Separately, `validators` holds Python validator strings for code generation, which is a
   second, unconnected list.
9. **Option lists: fine as references.** `option_source` matches ODK's named list plus filter and
   FHIR's `answerValueSet`. Two small gaps: a renderer needs a documented contract for what each kind
   returns (the `ida` and `locations` feeds belong to the consumer), and `named` getters, like
   calculations, are client functions.
10. **Translations: fine.** Keys plus a client catalog is the JSON Forms model. FHIR and SurveyJS
    carry the words in the form instead. Either works for a second renderer, as long as the catalog
    can be fetched.
11. **Versioning: fine.** An integer per form type, stamped on each submission event, matches ODK's
    version and Form.io's `_fvid`. FHIR's `url|version` adds nothing we need.

## 7. Recommendations (opinion, not fact)

These are my judgements from the evidence above. Each one names the section it rests on.

1. **Keep a closed condition vocabulary, extended additively. Do not adopt an expression language
   now.** FHIR, JSON Forms and Form.io show that a closed list with all/any covers ordinary forms,
   and FHIR says to prefer it when it is enough (3.1, 3.4, 3.5). The issue's audit found 40 of 45
   conditions already in the simple shape. Add these when a form needs them, as the module's own
   rule already says:
   - a `match: "all" | "any"` beside the list, or a single `{any: [...]}` wrapper;
   - `not_answered`;
   - `greater_than`, `greater_or_equal`, `less_than` and `less_or_equal` for numbers and dates;
   - `includes` for multi-select answers;
   - `per_index` (same-row) on `Condition`, reusing `FieldRef` (gaps 2-4).

   Also define `answered` as "has a non-empty value" in words, not by JavaScript truthiness.
   **If an escape hatch is ever needed, use JSON Logic, not FHIRPath, XPath or SurveyJS
   expressions.** It is data, so `save()` can validate it and check field names as it does now. It
   has a JavaScript evaluator, and the subset we would need is small enough to write our own Python
   evaluator rather than depend on the unmaintained Python packages (3.6). A closed condition list
   also translates directly into JSON Logic later, so this choice does not close any doors.
2. **Expose the structured fields on a read endpoint before building any renderer.** Done: this
   was the one gap that blocked a second renderer outright (gap 1), and the separate `/structured`
   form endpoints now return each node's structured fields without the compiled FormKit strings.
3. **State a hidden-answer policy, and make "clear when hidden" the default.** This matches FHIR,
   ODK and Form.io (3.1, 3.2, 3.5) and plain HTML's disabled fieldset (5). TanStack needs it written
   down because its default is the opposite (4). Store it per form, or per node if a form needs an
   exception, as FHIR does with `disabledDisplay`.
4. **Make calculations portable by moving them to the target field as a small arithmetic
   expression.** Store, for example, `{"calculation": {"sum": [{"field": "boys"}, {"field": "girls"}]}}`
   on the total field, as a closed set of operations: sum, difference, product, and sum over a
   repeater column. Alternatively store the JSON Logic arithmetic subset (`+ - * /`, `var`, `reduce`)
   (3.6). The server can then recompute and check totals, and any renderer can wire the expression
   with a TanStack listener (4) or a few lines of script (5). Keep `formula` as a kind for the
   existing five helpers until each is restated. The issue says the totals logic also lives in
   `formpostprocess.ts`, which is a good place to read the five formulas from.
5. **Store validation as a list of `{rule, args}` with a closed set of rule names.** Start with the
   five in use (`shouldNotAcceptNegativeValue`, `shouldBeWholeNumber`, `number`, `length`,
   `greaterThanOrEqualSum`) plus `required`, `min` and `max`, and compile them to the FormKit pipe
   string, as the other fields compile today. This matches SurveyJS `validators` and FHIR
   `targetConstraint` (3.1, 3.3). It also maps directly onto TanStack validators, onto HTML
   attributes for `required`, `min`, `max` and `pattern`, and onto server-side checks. Messages
   already have a home in `text_keys.messages`.
6. **Add "today" and fixed-date bounds to `date_constraints` only when a form asks**, following
   FHIR `minValue` and ODK `today()` (gap 6). No change is needed now.
7. **Smallest useful first TanStack Form renderer.** Its scope would be:
   - one form, read-only from the new read endpoint;
   - text, number, date, select, dropdown, radio and checkbox only, with currency as plain number
     and dropdown as a plain select;
   - `required`, `min` and `max`, and the five custom rules as validator functions;
   - `visible_when` with today's operators, plus the clear-when-hidden policy;
   - `option_group` lists, and `option_source` through one consumer-supplied resolver function;
   - `text_keys` through a resolver over the existing catalogs;
   - submission of the answer object to the existing submission API.

   Leave out repeaters, calculations and `date_constraints` at first; repeaters are the natural
   second step, using `mode="array"`. Of the issue's suggested pilots, only SF_4_1 has no repeater:
   it has 6 inputs, 2 `if` conditions, 1 datepicker, no repeater and no `onChange` (measured: walk
   of the last copy of these forms bundled with the Partisipa frontend, 2026-11-17, after which
   forms come from the server). SF_4_2 and TF_13_2_1 each have 1 repeater
   and no calculation, so they suit the repeater step. The only form with calculations is
   CFM_2_FF_4 (5). SF_4_1 is the pilot. The pilot form must also have its literal `if`, `options` and
   `label` strings removed. Under the "a literal wins" rule (`docs/structured_schema.md`), a node
   that keeps a literal is not fully described by its structured fields, and the pilot renderer would
   show something different from FormKit. The `/structured` read lists, per node, every concern a
   literal still overrides (`literals`), so a renderer can refuse or flag such a node instead of
   silently disagreeing. Measure success by rendering the same form in FormKit and
   in the TanStack renderer, then comparing the submitted answer objects.
8. **Use plain HTML as a test, not a product.** A server-rendered HTML version of a flat form
   (Django template, disabled fieldsets for hidden sections) would check that the structured data is
   enough without any client library (5). It is cheap after recommendations 2, 3 and 5, and not worth
   doing before them.

## 8. Sources

Standards and libraries (all read 2026-12-16):

- FHIR R5 Questionnaire: https://hl7.org/fhir/R5/questionnaire-definitions.html
- FHIR R5 QuestionnaireResponse: https://hl7.org/fhir/R5/questionnaireresponse-definitions.html
- FHIR R5 references (canonical `|version`): https://hl7.org/fhir/R5/references.html#canonical
- SDC STU4 behavior: https://hl7.org/fhir/uv/sdc/STU4/en/behavior.html
- SDC STU4 expressions: https://hl7.org/fhir/uv/sdc/STU4/en/expressions.html
- FHIR extensions, translation: https://hl7.org/fhir/extensions/en/StructureDefinition-translation.html
- FHIR extensions, targetConstraint: https://hl7.org/fhir/extensions/en/StructureDefinition-targetConstraint.html
- FHIR extensions, regex: https://hl7.org/fhir/extensions/en/StructureDefinition-regex.html
- ODK XForms spec 1.0.0: https://getodk.github.io/xforms-spec/ (changelog: https://getodk.github.io/xforms-spec/CHANGELOG.html)
- ODK form logic: https://docs.getodk.org/form-logic/
- ODK operators and functions: https://docs.getodk.org/form-operators-functions/
- ODK form datasets: https://docs.getodk.org/form-datasets/
- ODK form language: https://docs.getodk.org/form-language/
- ODK Central form versions: https://docs.getodk.org/central-forms/#updating-forms-to-a-new-version
- XLSForm: https://xlsform.org/en/
- SurveyJS conditional logic: https://surveyjs.io/form-library/documentation/design-survey/conditional-logic
- SurveyJS question API: https://surveyjs.io/form-library/documentation/api-reference/question
- SurveyJS localization: https://surveyjs.io/form-library/documentation/survey-localization
- SurveyJS validation: https://surveyjs.io/form-library/documentation/data-validation
- SurveyJS dynamic panel: https://surveyjs.io/form-library/documentation/api-reference/dynamic-panel-model
- JSON Forms rules: https://jsonforms.io/docs/uischema/rules
- JSON Forms i18n: https://jsonforms.io/docs/i18n
- JSON Forms UI schema source: https://github.com/eclipsesource/jsonforms/blob/master/packages/core/src/models/uischema.ts
- RJSF dependencies: https://rjsf-team.github.io/react-jsonschema-form/docs/json-schema/dependencies
- RJSF validation: https://rjsf-team.github.io/react-jsonschema-form/docs/usage/validation
- Form.io core types: https://github.com/formio/core/blob/master/src/types/BaseComponent.ts, https://github.com/formio/core/blob/master/src/types/Component.ts
- Form.io condition evaluator: https://github.com/formio/core/blob/master/src/utils/conditions.ts
- Form.io condition operators: https://github.com/formio/formio.js/tree/master/src/utils/conditionOperators
- Form.io logic and conditions: https://help.form.io/userguide/forms/form-building/logic-and-conditions
- Form.io revisions: https://form.io/features/form-revisions
- JSON Schema 2020-12 core: https://json-schema.org/draft/2020-12/json-schema-core
- JSON Schema 2020-12 validation: https://json-schema.org/draft/2020-12/json-schema-validation
- ajv-formats: https://github.com/ajv-validator/ajv-formats; ajv-errors: https://github.com/ajv-validator/ajv-errors
- JSON Logic: https://jsonlogic.com/operations.html; json-logic-js: https://github.com/jwadhams/json-logic-js; json-logic-py: https://github.com/nadirizr/json-logic-py; panzi-json-logic: https://github.com/panzi/panzi-json-logic
- TanStack Form Vue guides: https://tanstack.com/form/latest/docs/framework/vue/guides/basic-concepts, .../arrays, .../validation, .../linked-fields, .../listeners, .../dynamic-validation
- TanStack Form source: https://github.com/TanStack/form (packages/form-core/src/FieldApi.ts, FormApi.ts, util-types.ts, standardSchemaValidator.ts; packages/vue-form/src/index.ts, useForm.tsx)
- TanStack discussions: https://github.com/TanStack/form/discussions/1294, https://github.com/TanStack/form/discussions/1202, https://github.com/TanStack/form/discussions/1365
- WHATWG HTML forms: https://html.spec.whatwg.org/multipage/forms.html, https://html.spec.whatwg.org/multipage/input.html, https://html.spec.whatwg.org/multipage/form-control-infrastructure.html
- MDN ValidityState: https://developer.mozilla.org/en-US/docs/Web/API/ValidityState

This repository: `docs/structured_schema.md`; `formkit_ninja/conditions.py`, `option_sources.py`,
`text_keys.py`, `date_constraints.py`, `calculations.py`, `models.py` (`FormKitSchemaNode`,
`SchemaVersion`), `formkit_schema.py` (`RepeaterNode`, `validation`), `api.py`,
`form_submission/events.py` (`schema_version`); GitHub issue catalpainternational/formkit-ninja#124.
