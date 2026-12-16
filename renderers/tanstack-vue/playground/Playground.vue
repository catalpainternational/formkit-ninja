<script setup lang="ts">
// Try the renderer by hand: edit the form as JSON on the right, fill it in on the left.
import { computed, ref } from 'vue'
import sf41 from '../fixtures/SF_4_1.structured.json'
import { StructuredFormView, problems } from '../src'
import type { Option, ResolveOptions, StructuredForm, TextKey } from '../src'

// Stand-in lists, shaped like Partisipa's: a disabled "----" entry, then places by number.
const NONE: Option = { value: '', label: '----', attrs: { disabled: true } }
const PLACES: Record<string, Option[]> = {
  '': [NONE, { value: 1, label: 'Aileu' }, { value: 2, label: 'Ainaro' }, { value: 3, label: 'Baucau' }],
  '1': [NONE, { value: 11, label: 'Aileu Vila' }, { value: 12, label: 'Laulara' }],
  '2': [NONE, { value: 21, label: 'Ainaro' }, { value: 22, label: 'Maubisse' }],
  '3': [NONE, { value: 31, label: 'Baucau' }, { value: 32, label: 'Vemasse' }],
  '1/11': [NONE, { value: 111, label: 'Seloi Kraik' }, { value: 112, label: 'Lequidoe' }],
  '1/12': [NONE, { value: 121, label: 'Fahisoi' }],
  '2/22': [NONE, { value: 221, label: 'Maubisse Vila' }],
}
const IDA: Record<string, Option[]> = {
  cycle: [
    { value: 'c1', label: 'Cycle 1 (2026)' },
    { value: 'c2', label: 'Cycle 2 (2027)' },
  ],
  meetingobjective: [
    { value: 'm1', label: 'Planning' },
    { value: 'm2', label: 'Review' },
    { value: 'm3', label: 'Handover' },
  ],
}
const TETUM: Record<string, string> = {
  Date: 'Data',
  Municipality: 'Munisípiu',
  'Administrative Post': 'Postu Administrativu',
  Suco: 'Suku',
  'Activity name': 'Naran atividade',
  'Meeting objective': 'Objetivu enkontru',
  'Please select': 'Favór hili',
}

const calls = ref<string[]>([])
const resolveOptions: ResolveOptions = async (source, answers) => {
  calls.value = [`${new Date().toLocaleTimeString()} ${JSON.stringify(source)}`, ...calls.value].slice(0, 8)
  await new Promise((r) => setTimeout(r, delay.value))
  if (source.kind === 'locations') {
    const parents = (source.ancestors ?? []).map((ref) => String(answers[ref.field] ?? ''))
    return PLACES[parents.join('/')] ?? [NONE]
  }
  if (source.kind === 'ida') return IDA[source.set] ?? []
  return []
}

const language = ref<'en' | 'tet'>('en')
const delay = ref(200)
const translate = (key: TextKey) => (language.value === 'tet' ? (TETUM[key.key] ?? `«${key.key}»`) : key.key)

const text = ref(JSON.stringify(sf41, null, 2))
const parseError = ref('')
const form = computed<StructuredForm | undefined>(() => {
  try {
    const parsed = JSON.parse(text.value) as StructuredForm
    parseError.value = ''
    return parsed
  } catch (e) {
    parseError.value = String(e)
    return undefined
  }
})
const formProblems = computed(() => (form.value ? problems(form.value) : []))
// Remount the renderer whenever the form, language or speed changes.
const generation = computed(() => `${text.value.length}:${text.value}:${language.value}:${delay.value}`)

const submitted = ref<unknown>()
function reset() {
  text.value = JSON.stringify(sf41, null, 2)
  submitted.value = undefined
}
</script>

<template>
  <header>
    <h1>TanStack Form renderer · playground</h1>
    <label>Language
      <select v-model="language"><option value="en">English</option><option value="tet">Tetum (stand-in)</option></select>
    </label>
    <label>Option lists take <input v-model.number="delay" type="number" min="0" step="100" /> ms</label>
    <button type="button" @click="reset">Reset to SF_4_1</button>
  </header>
  <main>
    <section class="render">
      <h2>The form</h2>
      <StructuredFormView
        v-if="form"
        :key="generation"
        :form="form"
        :resolve-options="resolveOptions"
        :translate="translate"
        @submit="(a) => (submitted = a)"
      />
      <h2>Submitted answers</h2>
      <pre>{{ submitted === undefined ? '(not submitted yet)' : JSON.stringify(submitted, null, 2) }}</pre>
      <h2>Option list requests (latest first)</h2>
      <pre class="calls">{{ calls.join('\n') }}</pre>
    </section>
    <section class="source">
      <h2>Structured read (edit me)</h2>
      <p v-if="parseError" class="bad">{{ parseError }}</p>
      <p v-else-if="formProblems.length" class="bad">{{ formProblems.length }} problem(s): the renderer refuses this form.</p>
      <p v-else class="good">The renderer can draw this form.</p>
      <textarea v-model="text" spellcheck="false" />
    </section>
  </main>
</template>
