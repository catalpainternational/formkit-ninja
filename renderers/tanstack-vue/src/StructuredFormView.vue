<script setup lang="ts">
// A stored form, read from its structured read, drawn with TanStack Form.
// A form the pilot cannot draw the way FormKit would shows why instead.
import { useForm } from '@tanstack/vue-form'
import { computed, provide } from 'vue'
import { RENDERER, fieldPaths, valueAt } from './context'
import FormNode from './FormNode.vue'
import { problems } from './rules'
import type { Answers, ResolveOptions, StructuredForm, Translate } from './types'

const props = withDefaults(
  defineProps<{
    form: StructuredForm
    resolveOptions?: ResolveOptions
    translate?: Translate
    submitLabel?: string
  }>(),
  {
    resolveOptions: () => [],
    translate: (key: { key: string }) => key.key,
    submitLabel: 'Submit',
  },
)
const emit = defineEmits<{ submit: [answers: Record<string, unknown>] }>()

const issues = problems(props.form)
const paths = fieldPaths(props.form.nodes)

const form = useForm({
  defaultValues: {} as Record<string, unknown>,
  // Otherwise a first submit with any error already shown stops before checking the other
  // fields, so their messages never appear. An invalid form is still not submitted.
  canSubmitWhenInvalid: true,
  onSubmit: ({ value }) => emit('submit', value),
})
const values = form.useStore((s) => s.values)
const answers = computed<Answers>(() => {
  const out: Answers = {}
  for (const [name, path] of paths) out[name] = valueAt(values.value, path)
  return out
})

provide(RENDERER, {
  form,
  answers,
  paths,
  resolveOptions: props.resolveOptions,
  translate: props.translate,
})
</script>

<template>
  <div v-if="issues.length" class="fn-problems" role="alert">
    <p>This form cannot be shown here yet:</p>
    <ul>
      <li v-for="issue in issues" :key="issue">{{ issue }}</li>
    </ul>
  </div>
  <form v-else class="fn-form" novalidate @submit.prevent="form.handleSubmit()">
    <FormNode v-for="node in props.form.nodes" :key="node.key" :node="node" />
    <button type="submit">{{ submitLabel }}</button>
  </form>
</template>
