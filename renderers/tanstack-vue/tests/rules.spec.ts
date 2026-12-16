import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { StructuredFormView, isVisible, problems, ruleNames } from '../src'
import type { StructuredForm, StructuredNode } from '../src'

function node(props: Record<string, unknown>, extra: Partial<StructuredNode> = {}): StructuredNode {
  return { key: String(props.name ?? Math.random()), props, literals: [], children: [], ...extra }
}
const formOf = (...nodes: StructuredNode[]): StructuredForm => ({ key: 'f', nodes })

describe('isVisible', () => {
  it('shows a node with no conditions', () => {
    expect(isVisible(undefined, {})).toBe(true)
  })
  it('counts an answer as given when it is truthy, as the compiled FormKit `if` does', () => {
    const answered = [{ field: 'a', operator: 'answered' as const }]
    expect(isVisible(answered, { a: 'x' })).toBe(true)
    expect(isVisible(answered, { a: '' })).toBe(false)
    expect(isVisible(answered, {})).toBe(false)
  })
  it('compares equals and not_equals strictly', () => {
    expect(isVisible([{ field: 'a', operator: 'equals', value: 'yes' }], { a: 'yes' })).toBe(true)
    expect(isVisible([{ field: 'a', operator: 'equals', value: 1 }], { a: '1' })).toBe(false)
    expect(isVisible([{ field: 'a', operator: 'not_equals', value: 'yes' }], { a: 'no' })).toBe(true)
  })
  it('needs every condition to hold', () => {
    const both = [
      { field: 'a', operator: 'answered' as const },
      { field: 'b', operator: 'equals' as const, value: 'y' },
    ]
    expect(isVisible(both, { a: 'x', b: 'y' })).toBe(true)
    expect(isVisible(both, { a: 'x', b: 'n' })).toBe(false)
  })
})

describe('ruleNames', () => {
  it('reads the names out of a FormKit validation string', () => {
    expect(ruleNames('required|length:2,5|*min:1')).toEqual(['required', 'length', 'min'])
    expect(ruleNames(undefined)).toEqual([])
  })
})

describe('problems', () => {
  it('names a node a FormKit string still decides', () => {
    const f = formOf(node({ $formkit: 'text', name: 'a', label: 'A' }, { literals: ['text_keys'] }))
    expect(problems(f)).toEqual(['a: a FormKit string still decides text_keys'])
  })
  it('names a FormKit expression in a prop the renderer reads', () => {
    expect(problems(formOf(node({ $formkit: 'text', name: 'a', if: '$get(b).value' })))).toEqual([
      'a: "if" is a FormKit expression',
    ])
  })
  it('names what the pilot does not draw yet', () => {
    const f = formOf(
      node({ $formkit: 'repeater', name: 'rows' }),
      node({ $formkit: 'text', name: 'b', validation: 'required|number' }),
      node({ $formkit: 'datepicker', name: 'c' }, { date_constraints: { min_field: 'b' } }),
      node({ $formkit: 'text', name: 'b' }),
    )
    expect(problems(f)).toEqual([
      'rows: the field type "repeater" is not supported yet',
      'rows: repeaters are not supported yet',
      'b: the validation rule "number" is not supported yet',
      'c: date limits are not supported yet',
      'b: two fields have this name',
    ])
  })
  it('names the conditions, sources and props it would get wrong', () => {
    const f = formOf(
      node({ $formkit: 'number', name: 'total' }, { calculation: { formula: '$formula.total' } }),
      node(
        { $formkit: 'select', name: 'post' },
        { visible_when: [{ operator: 'source_not_empty', source: { kind: 'locations' } }] },
      ),
      node(
        { $formkit: 'select', name: 'row_post' },
        { option_source: { kind: 'locations', ancestors: [{ field: 'district', per_index: true }] } },
      ),
      node({ $cmp: 'Map', name: 'map' }),
      node({ $formkit: 'group', name: 'section' }, { visible_when: [{ field: 'a', operator: 'answered' }] }),
      node({ $el: 'div', name: 'note' }, { visible_when: [{ field: 'a', operator: 'answered' }] }),
      node({ $formkit: 'checkbox', name: 'agree', onValue: 'yes' }),
    )
    expect(problems(f)).toEqual([
      'total: calculations are not supported yet',
      'post: a condition on whether a list has options is not supported yet',
      'row_post: options that depend on a repeater row are not supported yet',
      'map: components are not supported',
      'section: a condition on a group or element is not supported yet',
      'note: a condition on a group or element is not supported yet',
      "agree: a checkbox's own on and off values are not supported yet",
    ])
  })
  it('shows the problems instead of the form', () => {
    const wrapper = mount(StructuredFormView, { props: { form: formOf(node({ $formkit: 'repeater', name: 'r' })) } })
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.find('[role=alert]').text()).toContain('repeaters are not supported yet')
  })
})

describe('a field that is hidden again', () => {
  it('loses its answer, as FormKit drops a field whose `if` turns false', async () => {
    const f = formOf(
      node({ $formkit: 'text', name: 'a' }),
      node({ $formkit: 'text', name: 'b' }, { visible_when: [{ field: 'a', operator: 'answered' }] }),
    )
    const submitted: unknown[] = []
    const wrapper = mount(StructuredFormView, { props: { form: f, onSubmit: (v: unknown) => submitted.push(v) } })
    await wrapper.find('[data-field="a"] input').setValue('x')
    await wrapper.find('[data-field="b"] input').setValue('kept?')
    await wrapper.find('[data-field="a"] input').setValue('')
    await flushPromises()
    expect(wrapper.find('[data-field="b"]').exists()).toBe(false)
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(submitted).toEqual([{ a: '' }])
  })
})

describe('a required field', () => {
  it('says what its text key for the required message says', async () => {
    const f = formOf(
      node(
        { $formkit: 'text', name: 'a', validation: 'required' },
        { text_keys: { label: { key: 'Name' }, messages: { required: { key: 'Please give a name' } } } },
      ),
    )
    const wrapper = mount(StructuredFormView, { props: { form: f, translate: (k: { key: string }) => `<${k.key}>` } })
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[role=alert]').text()).toBe('<Please give a name>')
  })
})

describe('a first submit after one field already shows an error', () => {
  it('still checks the other fields, and sends nothing', async () => {
    const f = formOf(
      node({ $formkit: 'text', name: 'a', validation: 'required' }),
      node({ $formkit: 'text', name: 'b', validation: 'required' }),
    )
    const submitted: unknown[] = []
    const wrapper = mount(StructuredFormView, { props: { form: f, onSubmit: (v: unknown) => submitted.push(v) } })
    await wrapper.find('[data-field="a"] input').setValue('x')
    await wrapper.find('[data-field="a"] input').setValue('')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-field="b"] [role=alert]').text()).toBe('b is required.')
    expect(submitted).toEqual([])
  })
})

describe('radio and checkbox lists', () => {
  it("answer with each option's own value, and offer no disabled option", async () => {
    const options = [
      { value: 0, label: 'None', attrs: { disabled: true } },
      { value: 1, label: 'One' },
      { value: 2, label: 'Two' },
    ]
    const f = formOf(
      node({ $formkit: 'radio', name: 'size', options }),
      node({ $formkit: 'checkbox', name: 'tags', options }),
    )
    const submitted: unknown[] = []
    const wrapper = mount(StructuredFormView, { props: { form: f, onSubmit: (v: unknown) => submitted.push(v) } })
    const radios = wrapper.findAll('[data-field="size"] input')
    const boxes = wrapper.findAll('[data-field="tags"] input')
    expect(radios[0].attributes('disabled')).toBeDefined()
    expect(boxes[0].attributes('disabled')).toBeDefined()
    await radios[2].setValue(true)
    await boxes[1].setValue(true)
    await boxes[2].setValue(true)
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(submitted).toEqual([{ size: 2, tags: [1, 2] }])
  })
})
