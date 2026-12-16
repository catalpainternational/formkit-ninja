// The SF_4_1 pilot form, from the structured read the Python tests write.
import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import fixture from '../fixtures/SF_4_1.structured.json'
import { StructuredFormView, problems } from '../src'
import type { Option, ResolveOptions, StructuredForm, TextKey } from '../src'

const form = fixture as unknown as StructuredForm

// Shaped like Partisipa's place lists: a disabled "----" entry first, then places by number.
const NONE: Option = { value: '', label: '----', attrs: { disabled: true } }
const PLACES: Record<string, Option[]> = {
  '': [NONE, { value: 1, label: 'Aileu' }, { value: 2, label: 'Ainaro' }],
  '1': [NONE, { value: 11, label: 'Aileu Vila' }, { value: 12, label: 'Laulara' }],
  '1/11': [NONE, { value: 111, label: 'Seloi Kraik' }],
}
const IDA: Record<string, Option[]> = {
  cycle: [{ value: 'c1', label: 'Cycle 1' }],
  meetingobjective: [
    { value: 'm1', label: 'Planning' },
    { value: 'm2', label: 'Review' },
  ],
}

const resolveOptions: ResolveOptions = (source, answers) => {
  if (source.kind === 'locations') {
    const parents = (source.ancestors ?? []).map((ref) => String(answers[ref.field] ?? ''))
    return PLACES[parents.join('/')] ?? []
  }
  if (source.kind === 'ida') return IDA[source.set] ?? []
  return []
}
const translate = (key: TextKey) => `[${key.key}]`

// Each level of the place cascade waits on the one above it.
async function settle() {
  for (let i = 0; i < 5; i++) await flushPromises()
}

async function render(onSubmit?: (answers: unknown) => void) {
  const wrapper = mount(StructuredFormView, { props: { form, resolveOptions, translate, onSubmit } })
  await settle()
  return wrapper
}

type Wrapper = Awaited<ReturnType<typeof render>>
const field = (wrapper: Wrapper, name: string) => wrapper.find(`[data-field="${name}"]`)
const chosen = (wrapper: Wrapper, name: string) =>
  field(wrapper, name).find('select').find<HTMLOptionElement>('option:checked').text()

async function pick(wrapper: Wrapper, name: string, label: string) {
  const options = field(wrapper, name).findAll('option')
  const option = options.find((o) => o.text() === label)!
  await field(wrapper, name).find('select').setValue(option.element.value)
  await settle()
}

describe('SF_4_1', () => {
  it('is fully described by its structured fields', () => {
    expect(problems(form)).toEqual([])
  })

  it('labels every field from its text key', async () => {
    const wrapper = await render()
    expect(wrapper.findAll('.fn-field label > span').map((s) => s.text())).toEqual([
      '[Date]',
      '[Municipality]',
      '[Activity name]',
      '[Meeting objective]',
    ])
  })

  it('takes the first entry of a select with no placeholder, as FormKit does, so the next place stays hidden', async () => {
    const wrapper = await render()
    expect(chosen(wrapper, 'district')).toBe('----')
    expect(field(wrapper, 'administrative_post').exists()).toBe(false)
    // The pick is FormKit's, not the user's, so no error shows until they act.
    expect(field(wrapper, 'district').find('[role=alert]').exists()).toBe(false)
  })

  it('opens each level of places once the one above it is chosen', async () => {
    const wrapper = await render()
    await pick(wrapper, 'district', 'Aileu')
    expect(chosen(wrapper, 'administrative_post')).toBe('----')
    expect(field(wrapper, 'administrative_post').findAll('option').map((o) => o.text())).toEqual([
      '----',
      'Aileu Vila',
      'Laulara',
    ])
    expect(field(wrapper, 'suco').exists()).toBe(false)
    await pick(wrapper, 'administrative_post', 'Aileu Vila')
    expect(field(wrapper, 'suco').findAll('option').map((o) => o.text())).toEqual(['----', 'Seloi Kraik'])
  })

  it('offers no disabled entry to choose', async () => {
    const wrapper = await render()
    expect(field(wrapper, 'district').find('option').attributes('disabled')).toBeDefined()
  })

  it('does not choose for the user where the select has a placeholder or is a dropdown', async () => {
    const wrapper = await render()
    expect(chosen(wrapper, 'activity')).toBe('[Please select]')
    expect(chosen(wrapper, 'meeting_objective')).toBe('')
  })

  it('submits the answers under the form group, places as numbers, and refuses an unanswered required field', async () => {
    const submitted: unknown[] = []
    const wrapper = await render((a) => submitted.push(a))

    await wrapper.find('form').trigger('submit')
    await settle()
    expect(submitted).toEqual([])
    expect(field(wrapper, 'date').find('[role=alert]').text()).toBe('[Date] is required.')

    await field(wrapper, 'date').find('input').setValue('2026-12-16')
    await pick(wrapper, 'district', 'Aileu')
    await pick(wrapper, 'administrative_post', 'Aileu Vila')
    await pick(wrapper, 'suco', 'Seloi Kraik')
    await pick(wrapper, 'activity', 'Cycle 1')
    await pick(wrapper, 'meeting_objective', 'Review')
    await wrapper.find('form').trigger('submit')
    await settle()
    expect(submitted).toEqual([
      {
        SF_4_1: {
          date: '2026-12-16',
          district: 1,
          administrative_post: 11,
          suco: 111,
          activity: 'c1',
          meeting_objective: 'm2',
        },
      },
    ])
  })
})
