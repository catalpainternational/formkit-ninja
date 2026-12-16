// The structured read of a form (`schema/by-uuid/{id}/structured`), as
// formkit_ninja/structured_schema.py serves it. Kept by hand for the pilot; the
// tests render fixtures/SF_4_1.structured.json, which tests/test_sf41_pilot.py writes.

export interface FieldRef {
  field: string
  per_index?: boolean
}

export interface IdaSource {
  kind: 'ida'
  set: string
  arg?: string
  filter?: { param: string; source: FieldRef }
}

export interface LocationsSource {
  kind: 'locations'
  ancestors?: FieldRef[]
}

export interface NamedSource {
  kind: 'named'
  getter: string
  args?: FieldRef[]
}

export type OptionSource = IdaSource | LocationsSource | NamedSource

export interface Condition {
  field: string
  operator: 'answered' | 'equals' | 'not_equals'
  value?: string | number | boolean
}

export interface SourceNotEmpty {
  operator: 'source_not_empty'
  source: OptionSource
}

export type AnyCondition = Condition | SourceNotEmpty

export interface TextKey {
  key: string
  context?: string
}

export interface NodeTextKeys {
  label?: TextKey
  placeholder?: TextKey
  help?: TextKey
  messages?: Record<string, TextKey>
}

export interface DateConstraints {
  min_field?: string
  max_field?: string
}

export interface Calculation {
  formula: string
}

export type Concern = 'visible_when' | 'option_source' | 'text_keys' | 'date_constraints' | 'calculation'

export interface StructuredNode {
  key: string
  text?: string
  props: Record<string, unknown>
  visible_when?: AnyCondition[]
  option_source?: OptionSource
  text_keys?: NodeTextKeys
  date_constraints?: DateConstraints
  calculation?: Calculation
  literals: Concern[]
  children: StructuredNode[]
}

export interface StructuredForm {
  key: string
  label?: string
  nodes: StructuredNode[]
}

export interface Option {
  /** Kept as given, as FormKit keeps it: a number stays a number in the answers. */
  value: string | number | boolean | null
  label: string
  attrs?: { disabled?: boolean }
}

/** Answers so far, by field name. Field names are unique within a form. */
export type Answers = Record<string, unknown>

/** Supplied by the app: the options for a source, given the answers it refers to. */
export type ResolveOptions = (source: OptionSource, answers: Answers) => Option[] | Promise<Option[]>

/** Supplied by the app: the text for a key, in the user's language. */
export type Translate = (key: TextKey) => string
