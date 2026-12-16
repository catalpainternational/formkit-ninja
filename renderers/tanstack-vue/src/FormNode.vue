<script setup lang="ts">
// One node of a stored form: a text, an element, a group, or a field.
import { computed, inject, ref, watch } from 'vue'
import { RENDERER } from './context'
import { INPUT_TYPES, isEmpty, isVisible, ruleNames, sourceFields } from './rules'
import type { Option, StructuredNode, TextKey } from './types'

const props = defineProps<{ node: StructuredNode }>()
const ctx = inject(RENDERER)!
const Field = ctx.form.Field

const p = computed(() => props.node.props)
const name = computed(() => (typeof p.value.name === 'string' ? p.value.name : undefined))
const type = computed(() => {
  const t = p.value.$formkit
  return typeof t === 'string' && t in INPUT_TYPES ? INPUT_TYPES[t as keyof typeof INPUT_TYPES] : undefined
})
const isField = computed(() => type.value !== undefined && name.value !== undefined)
const path = computed(() => (name.value ? ctx.paths.get(name.value) : undefined))

const visible = computed(() => isVisible(props.node.visible_when, ctx.answers.value))
// A hidden field's answer is removed, as FormKit removes a field whose `if` is false.
watch(visible, (now) => {
  if (!now && isField.value && path.value) ctx.form.deleteField(path.value)
})

function text(key: TextKey | undefined, literal: unknown): string | undefined {
  if (key) return ctx.translate(key)
  return typeof literal === 'string' ? literal : undefined
}
const label = computed(() => text(props.node.text_keys?.label, p.value.label))
const placeholder = computed(() => text(props.node.text_keys?.placeholder, p.value.placeholder))
const help = computed(() => text(props.node.text_keys?.help, p.value.help))
const required = computed(() => ruleNames(p.value.validation).includes('required'))
const requiredMessage = computed(
  () => text(props.node.text_keys?.messages?.required, undefined) ?? `${label.value ?? name.value} is required.`,
)

// Options: a fixed list in the props (an option group), or the app's answer for the source.
const options = ref<Option[]>(Array.isArray(p.value.options) ? (p.value.options as Option[]) : [])
const source = props.node.option_source
if (source) {
  let latest = 0
  const inputs = computed(() => sourceFields(source).map((ref) => ctx.answers.value[ref.field]))
  // A hidden field asks for no list: FormKit builds no field, so asks for none, while its `if` is false.
  watch(
    [inputs, visible],
    async () => {
      const mine = ++latest
      const list = visible.value ? await ctx.resolveOptions(source, ctx.answers.value) : []
      if (mine === latest) options.value = list
    },
    { immediate: true, deep: true },
  )
}

// FormKit's select with no placeholder takes its first option once options arrive and it has
// no value (measured: `shouldSelectFirstOption` in @formkit/inputs 2.10). Its dropdown does not.
const takesFirstOption = computed(() => p.value.$formkit === 'select' && !placeholder.value)
watch(
  [options, visible],
  () => {
    if (!takesFirstOption.value || !visible.value || !path.value || !options.value.length) return
    if (ctx.form.getFieldValue(path.value) === undefined) {
      // Not the user's doing, so not checked until they change it or submit.
      ctx.form.setFieldValue(path.value, options.value[0].value, { dontValidate: true })
    }
  },
  { immediate: true, flush: 'post' },
)

// TanStack runs on-change checks on submit too, so one check covers both.
const validators = {
  onChange: ({ value }: { value: unknown }) => (required.value && isEmpty(value) ? requiredMessage.value : undefined),
}
const submitted = ctx.form.useStore((s: { submissionAttempts: number }) => s.submissionAttempts)

function checkedValues(current: unknown, value: Option['value'], checked: boolean): Option['value'][] {
  const list = Array.isArray(current) ? (current as Option['value'][]).filter((v) => v !== value) : []
  return checked ? [...list, value] : list
}

// A select's DOM value is always text, so it holds the option's place in the list and the
// answer holds the option's own value.
function chosenIndex(value: unknown): string {
  const i = options.value.findIndex((o) => o.value === value)
  return i < 0 ? '' : String(i)
}
function chosenValue(index: string): Option['value'] | undefined {
  return index === '' ? undefined : options.value[Number(index)]?.value
}
</script>

<template>
  <template v-if="node.text !== undefined">{{ node.text }}</template>
  <template v-else-if="!visible" />
  <component :is="String(p.$el)" v-else-if="p.$el !== undefined" v-bind="(p.attrs as object) ?? {}">
    <FormNode v-for="child in node.children" :key="child.key" :node="child" />
  </component>
  <fieldset v-else-if="p.$formkit === 'group'" class="fn-group">
    <legend v-if="typeof p.title === 'string'">{{ p.title }}</legend>
    <FormNode v-for="child in node.children" :key="child.key" :node="child" />
  </fieldset>
  <Field v-else-if="isField && path" :name="path" :validators="validators" v-slot="{ field, state }">
    <div class="fn-field" :data-field="name">
      <template v-if="type === 'radio'">
        <fieldset>
          <legend>{{ label }}</legend>
          <label v-for="(o, i) in options" :key="i">
            <input
              type="radio"
              :name="path"
              :value="String(i)"
              :disabled="o.attrs?.disabled"
              :checked="state.value === o.value"
              @change="field.handleChange(o.value)"
              @blur="field.handleBlur"
            />
            {{ o.label }}
          </label>
        </fieldset>
      </template>
      <template v-else-if="type === 'checkbox' && options.length">
        <fieldset>
          <legend>{{ label }}</legend>
          <label v-for="(o, i) in options" :key="i">
            <input
              type="checkbox"
              :value="String(i)"
              :disabled="o.attrs?.disabled"
              :checked="Array.isArray(state.value) && state.value.includes(o.value)"
              @change="field.handleChange(checkedValues(state.value, o.value, ($event.target as HTMLInputElement).checked))"
              @blur="field.handleBlur"
            />
            {{ o.label }}
          </label>
        </fieldset>
      </template>
      <label v-else>
        <span>{{ label }}</span>
        <input
          v-if="type === 'checkbox'"
          type="checkbox"
          :name="name"
          :checked="state.value === true"
          @change="field.handleChange(($event.target as HTMLInputElement).checked)"
          @blur="field.handleBlur"
        />
        <select
          v-else-if="type === 'select'"
          :name="name"
          :value="chosenIndex(state.value)"
          @change="field.handleChange(chosenValue(($event.target as HTMLSelectElement).value))"
          @blur="field.handleBlur"
        >
          <option v-if="placeholder || p.$formkit === 'dropdown'" value="" disabled>{{ placeholder }}</option>
          <option v-for="(o, i) in options" :key="i" :value="String(i)" :disabled="o.attrs?.disabled">
            {{ o.label }}
          </option>
        </select>
        <textarea
          v-else-if="type === 'textarea'"
          :name="name"
          :placeholder="placeholder"
          :value="(state.value as string) ?? ''"
          @input="field.handleChange(($event.target as HTMLTextAreaElement).value)"
          @blur="field.handleBlur"
        />
        <input
          v-else
          :type="type"
          :name="name"
          :placeholder="placeholder"
          :value="state.value ?? ''"
          @input="field.handleChange(($event.target as HTMLInputElement).value)"
          @blur="field.handleBlur"
        />
      </label>
      <small v-if="help">{{ help }}</small>
      <p
        v-if="(state.meta.isTouched || submitted > 0) && state.meta.errors.length"
        class="fn-error"
        role="alert"
      >
        {{ state.meta.errors.join(' ') }}
      </p>
    </div>
  </Field>
</template>
