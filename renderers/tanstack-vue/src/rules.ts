// What the renderer decides from a node's structured fields, with no Vue in it.

import type { Answers, AnyCondition, FieldRef, OptionSource, StructuredForm, StructuredNode } from './types'


/** Field types the pilot draws, by FormKit type. */
export const INPUT_TYPES = {
  text: 'text',
  email: 'email',
  tel: 'tel',
  number: 'number',
  date: 'date',
  datepicker: 'date',
  textarea: 'textarea',
  select: 'select',
  dropdown: 'select',
  radio: 'radio',
  checkbox: 'checkbox',
} as const

export type InputType = (typeof INPUT_TYPES)[keyof typeof INPUT_TYPES]

/** The FormKit validation rules the pilot checks. Any other rule is a problem. */
export const RULES = ['required'] as const

/** Props the renderer reads; a FormKit expression in one would be shown as text. */
const READ_PROPS = ['label', 'placeholder', 'help', 'options', 'value', 'validation', 'if'] as const

/** An empty answer, as FormKit's `required` rule counts it. */
export function isEmpty(value: unknown): boolean {
  if (value === undefined || value === null) return true
  if (typeof value === 'string') return value.trim() === ''
  if (Array.isArray(value)) return value.length === 0
  return false
}

/**
 * Whether a node shows, given the answers so far. Every condition must hold,
 * as FormKit's compiled `if` joins them with `&&`. `problems` refuses a form
 * with `source_not_empty`, so it never reaches here.
 */
export function isVisible(conditions: AnyCondition[] | undefined, answers: Answers): boolean {
  if (!conditions) return true
  return conditions.every((c) => {
    if (c.operator === 'source_not_empty') throw new Error('source_not_empty is not supported yet')
    const answer = answers[c.field]
    // FormKit compiles `answered` to the truthiness of `$get(field).value`.
    if (c.operator === 'answered') return Boolean(answer)
    if (c.operator === 'equals') return answer === c.value
    return answer !== c.value
  })
}

/** The fields an option source reads, so its list can be fetched again when one changes. */
export function sourceFields(source: OptionSource): FieldRef[] {
  if (source.kind === 'ida') return source.filter ? [source.filter.source] : []
  if (source.kind === 'locations') return source.ancestors ?? []
  return source.args ?? []
}

/** The validation rules in a FormKit `validation` prop, by name. */
export function ruleNames(validation: unknown): string[] {
  if (typeof validation !== 'string' || validation.trim() === '') return []
  return validation
    .split('|')
    .map((rule) => rule.trim().split(':')[0].replace(/^[*?+]+/, ''))
    .filter(Boolean)
}

function walk(nodes: StructuredNode[], visit: (node: StructuredNode) => void) {
  for (const node of nodes) {
    visit(node)
    walk(node.children, visit)
  }
}

/**
 * Why the pilot cannot render this form the way FormKit would, one line per
 * reason. An empty list means it can. The renderer shows these instead of a
 * form that might quietly disagree with FormKit.
 */
export function problems(form: StructuredForm): string[] {
  const out: string[] = []
  const names = new Set<string>()
  walk(form.nodes, (node) => {
    const name = String(node.props.name ?? node.key)
    if (node.visible_when?.some((c) => c.operator === 'source_not_empty')) {
      out.push(`${name}: a condition on whether a list has options is not supported yet`)
    }
    for (const prop of READ_PROPS) {
      const value = node.props[prop]
      if (typeof value === 'string' && value.startsWith('$')) out.push(`${name}: "${prop}" is a FormKit expression`)
    }
    if (node.props.name !== undefined) {
      if (names.has(name)) out.push(`${name}: two fields have this name`)
      names.add(name)
    }
    if (node.literals.length) {
      out.push(`${name}: a FormKit string still decides ${node.literals.join(', ')}`)
    }
    const type = node.props.$formkit
    if (typeof type === 'string' && type !== 'group' && !(type in INPUT_TYPES)) {
      out.push(`${name}: the field type "${type}" is not supported yet`)
    }
    if (node.props.$cmp !== undefined) out.push(`${name}: components are not supported`)
    // Hiding a group or element would keep its fields' answers, where FormKit drops them.
    if (node.visible_when && (type === 'group' || node.props.$el !== undefined)) {
      out.push(`${name}: a condition on a group or element is not supported yet`)
    }
    if (node.props.onValue !== undefined || node.props.offValue !== undefined) {
      out.push(`${name}: a checkbox's own on and off values are not supported yet`)
    }
    if (type === 'repeater') out.push(`${name}: repeaters are not supported yet`)
    if (node.date_constraints) out.push(`${name}: date limits are not supported yet`)
    if (node.calculation) out.push(`${name}: calculations are not supported yet`)
    for (const rule of ruleNames(node.props.validation)) {
      if (!(RULES as readonly string[]).includes(rule)) out.push(`${name}: the validation rule "${rule}" is not supported yet`)
    }
    if (node.option_source) {
      for (const ref of sourceFields(node.option_source)) {
        if (ref.per_index) out.push(`${name}: options that depend on a repeater row are not supported yet`)
      }
    }
  })
  return out
}
