// Derivation template engine (mirrors tools/build_field_registry.py docs).
//
//   {path.to.key}     CONFIG_JSON value      {$var}   registry variable / constant
//   {@workflow_nm}    identity column        {item.k} current list item field
//   {x|lower|strip_suffix:_INT|map:A=inc,M=hist|default:foo|rstrip:/|after_dot|s3base}
//   {{ / }}           literal braces
//
// A template returns null when any referenced value is empty, so derived
// fields are only filled once their inputs exist.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { getPath } from './paths'

export type DeriveCtx = {
  cfg: any
  vars?: Record<string, string>
  constants?: Record<string, string>
  identity?: Record<string, string>
  item?: any
}

const FILTERS: Record<string, (v: string, arg: string, ctx: DeriveCtx) => string> = {
  lower: (v) => v.toLowerCase(),
  upper: (v) => v.toUpperCase(),
  trim: (v) => v.trim(),
  strip_suffix: (v, a) => (v.toLowerCase().endsWith(a.toLowerCase()) ? v.slice(0, v.length - a.length) : v),
  strip_prefix: (v, a) => (v.toLowerCase().startsWith(a.toLowerCase()) ? v.slice(a.length) : v),
  rstrip: (v, a) => { let s = v; while (s && (a || ' ').includes(s[s.length - 1])) s = s.slice(0, -1); return s },
  lstrip: (v, a) => { let s = v; while (s && (a || ' ').includes(s[0])) s = s.slice(1); return s },
  after_dot: (v) => (v.includes('.') ? v.slice(v.lastIndexOf('.') + 1) : v),
  before_dot: (v) => (v.includes('.') ? v.slice(0, v.indexOf('.')) : ''),
  basename: (v) => v.replace(/\/+$/, '').split('/').pop() || '',
  dirname: (v) => v.replace(/\/+$/, '').split('/').slice(0, -1).join('/'),
  default: (v, a) => (v === '' ? a : v),
  replace: (v, a) => { const [f, t = ''] = a.split('='); return f ? v.split(f).join(t) : v },
  max: (v, a) => v.slice(0, Number(a) || v.length),
  add: (v, a) => v + a,
  // destination name (cx-prod / ct-prod) -> the S3 base of the selected environment; the registry supplies
  // the constants s3_base_cx_prod / s3_base_ct_prod for the request's environment. '' for a custom name.
  s3base: (v, _a, ctx) => ctx.constants?.[`s3_base_${v.trim().toLowerCase().replace(/-/g, '_')}`] ?? '',
  map: (v, a) => {
    for (const pair of a.split(',')) {
      const i = pair.indexOf('=')
      if (i > 0 && pair.slice(0, i).trim().toLowerCase() === v.toLowerCase()) return pair.slice(i + 1)
    }
    return ''
  },
}

export class EmptyRef extends Error {}

function stringify(v: any): string {
  if (v === undefined || v === null) return ''
  if (typeof v === 'boolean') return v ? 'true' : 'false'
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

function resolveRef(ref: string, ctx: DeriveCtx): string {
  ref = ref.trim()
  if (ref.startsWith('$')) {
    const name = ref.slice(1)
    if (ctx.vars && name in ctx.vars) return ctx.vars[name] ?? ''
    if (ctx.constants && name in ctx.constants) return ctx.constants[name] ?? ''
    return ''
  }
  if (ref.startsWith('@')) return stringify(ctx.identity?.[ref.slice(1)])
  if (ref.startsWith('item.')) return stringify(getPath(ctx.item, ref.slice(5)))
  return stringify(getPath(ctx.cfg, ref))
}

function evalExpr(expr: string, ctx: DeriveCtx): string {
  const [ref, ...filters] = expr.split('|')
  let v = resolveRef(ref, ctx)
  const hasDefault = filters.some((f) => f.startsWith('default:'))
  for (const f of filters) {
    const i = f.indexOf(':')
    const name = (i >= 0 ? f.slice(0, i) : f).trim()
    const arg = i >= 0 ? f.slice(i + 1) : ''
    const fn = FILTERS[name]
    if (!fn) throw new Error(`unknown filter ${name}`)
    v = fn(v, arg, ctx)
  }
  if (v === '' && !hasDefault) throw new EmptyRef(ref)
  return v
}

/** Evaluate a template; null if an input is empty. */
export function evaluate(template: string, ctx: DeriveCtx): string | null {
  let out = ''
  let i = 0
  try {
    while (i < template.length) {
      const ch = template[i]
      if (ch === '{' && template[i + 1] === '{') { out += '{'; i += 2; continue }
      if (ch === '}' && template[i + 1] === '}') { out += '}'; i += 2; continue }
      if (ch === '{') {
        const end = template.indexOf('}', i)
        if (end < 0) { out += template.slice(i); break }
        out += evalExpr(template.slice(i + 1, end), ctx)
        i = end + 1
        continue
      }
      out += ch
      i++
    }
  } catch (e) {
    if (e instanceof EmptyRef) return null
    throw e
  }
  return out
}

/** Concatenation templates like "{a}{b}" where only one side exists. */
export function evaluateLoose(template: string, ctx: DeriveCtx): string | null {
  const parts = template.match(/\{[^{}]+\}|[^{}]+/g) || []
  if (parts.length > 1 && parts.every((p) => p.startsWith('{'))) {
    const vals = parts.map((p) => evaluate(p, ctx))
    const got = vals.filter((v) => v !== null)
    return got.length ? got.join('') : null
  }
  return evaluate(template, ctx)
}

export function computeVars(defs: Record<string, string> | undefined, ctx: DeriveCtx): Record<string, string> {
  const vars: Record<string, string> = {}
  for (const [name, tpl] of Object.entries(defs || {})) {
    const v = evaluateLoose(tpl, { ...ctx, vars })
    vars[name] = v ?? ''
  }
  return vars
}

/** Typed value for a field from a derived string. */
export function coerce(type: string | undefined, v: string): any {
  if (type === 'integer') return Number.isFinite(parseInt(v, 10)) ? parseInt(v, 10) : v
  if (type === 'number') return Number.isFinite(Number(v)) ? Number(v) : v
  if (type === 'boolean') return v === 'true' ? true : v === 'false' ? false : v
  return v
}
