import type { ComputedRef, InjectionKey } from 'vue'
import type { Answers, ResolveOptions, StructuredNode, Translate } from './types'

export interface RendererContext {
  // The TanStack form; typed loosely because its answers' shape comes from the stored form.
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  form: any
  answers: ComputedRef<Answers>
  /** Each field's place in the submitted answers, e.g. `SF_4_1.district`, by field name. */
  paths: Map<string, string>
  resolveOptions: ResolveOptions
  translate: Translate
}

export const RENDERER: InjectionKey<RendererContext> = Symbol('formkit-ninja renderer')

/**
 * Each field's place in the answers, by field name. A named group nests its
 * fields under its name, as FormKit's group does; a group with no name does
 * not add a level.
 */
export function fieldPaths(nodes: StructuredNode[], prefix = '', out = new Map<string, string>()): Map<string, string> {
  for (const node of nodes) {
    const name = node.props.name
    if (node.props.$formkit === 'group') {
      fieldPaths(node.children, typeof name === 'string' ? `${prefix}${name}.` : prefix, out)
    } else if (typeof name === 'string' && node.props.$formkit !== undefined) {
      out.set(name, `${prefix}${name}`)
    } else {
      fieldPaths(node.children, prefix, out)
    }
  }
  return out
}

/** The value at a dotted path, or undefined. */
export function valueAt(values: unknown, path: string): unknown {
  let here: unknown = values
  for (const part of path.split('.')) {
    if (here === null || typeof here !== 'object') return undefined
    here = (here as Record<string, unknown>)[part]
  }
  return here
}
