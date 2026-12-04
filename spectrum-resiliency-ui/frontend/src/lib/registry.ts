// Field registry: types + the "smart form" engine (defaults, derivations,
// pinning, visibility, completeness). Pure functions - unit tested.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { coerce, computeVars, evaluateLoose, type DeriveCtx } from './derive'
import { getPath, isEmpty, setPath, unsetPath } from './paths'
import { todayIso } from './utils'

export type EnumOpt = string | number | { value: string | number; label: string }
export type ItemField = { key: string; label: string; type: string; enum?: EnumOpt[]; required?: boolean; default?: any; derive?: string; suggest?: string[] }
export type Field = {
  path: string
  label: string
  section: string
  type: string
  tier: 'major' | 'advanced'
  status: 'active' | 'available' | 'deprecated' | 'orphan'
  required?: boolean
  enum?: EnumOpt[]
  default?: any
  help?: string
  derive?: string
  derive_fn?: string
  visible_when?: string
  widget?: string
  item_fields?: ItemField[]
  usage_pct?: number
  code_ref?: string
  bool_style?: string
  anchor?: boolean
  origin?: string
  examples?: any[]
}
export type Section = { id: string; label: string; icon: string; description?: string }
export type Preset = { id: string; label: string; description?: string; share?: string; config: any }
export type FrameworkReg = {
  label: string
  short: string
  description: string
  detect: 'mode' | 'no_mode'
  variables: Record<string, string>
  identity: Record<string, string>
  sections: Section[]
  presets: Preset[]
  fields: Field[]
  mode_blocks?: Record<string, string>
}
export type Rule = { id: string; label: string; description: string; icon?: string; requires: string[]; category: string; sql_check: string; error_code: string; error_msg: string; expand_columns?: boolean }
export type Registry = {
  frameworks: { eh: FrameworkReg; s3: FrameworkReg }
  constants: Record<string, string>
  email_defaults: Record<string, string>
  defaults: any
  dropdowns: any
  rules: Rule[]
  sql_chunk_size: number
  metadata_connections: string[]
  last_scan?: any
  /** the environment of this response; its S3 / GPG defaults are already in `constants` */
  env?: string
  env_defaults?: Record<string, Record<string, string>>
}
export type Fw = 'eh' | 's3'
export type Identity = { workflow_nm: string; mapping_nm: string; job_nm: string; subject_area?: string; is_active?: string; start_time?: string | null; end_time?: string | null }

export const IDENTITY_COLS = ['workflow_nm', 'mapping_nm', 'job_nm'] as const

export function detectFramework(cfg: any, row?: Partial<Identity>): Fw {
  if (cfg && typeof cfg === 'object' && cfg.mode) return 's3'
  if (cfg && (cfg.dq_sql || cfg.source)) return 'eh'
  const n = `${row?.mapping_nm || ''} ${row?.job_nm || ''}`.toLowerCase()
  return n.includes('_s3') ? 's3' : 'eh'
}

export function modeBlock(fw: FrameworkReg, cfg: any): string | null {
  const blocks = fw.mode_blocks
  if (!blocks) return null
  return blocks[String(cfg?.mode || '').toUpperCase()] || null
}

export function fieldApplies(field: Field, fw: FrameworkReg, cfg: any): boolean {
  const blocks = fw.mode_blocks
  if (!blocks) return true
  const active = modeBlock(fw, cfg)
  for (const b of Object.values(blocks)) if (field.path.startsWith(b + '.')) return b === active
  return true
}

function resolveRel(cfg: any, path: string, block: string | null) {
  const v = getPath(cfg, path)
  return v === undefined && block ? getPath(cfg, `${block}.${path}`) : v
}

export function isVisible(field: Field, cfg: any, block: string | null): boolean {
  const expr = field.visible_when
  if (!expr) return true
  const m = expr.match(/^\s*([\w.]+)\s*(==|!=)\s*'([^']*)'\s*$/)
  if (m) {
    const v = resolveRel(cfg, m[1], block)
    const sv = typeof v === 'boolean' ? String(v) : v == null ? '' : String(v)
    return m[2] === '==' ? sv === m[3] : sv !== m[3]
  }
  const v = resolveRel(cfg, expr.trim(), block)
  return !(v === undefined || v === null || v === '' || v === false || v === 'N' || v === 0)
}

export function resolveDefault(field: { default?: any }, reg: Registry): any {
  const d = field.default
  if (d === '$today') return todayIso()
  if (typeof d === 'string' && d.startsWith('$email_defaults.')) return reg.email_defaults?.[d.split('.')[1]] ?? ''
  return d
}

export function deriveCtx(fw: FrameworkReg, reg: Registry, cfg: any, identity?: Partial<Identity>): DeriveCtx {
  const base: DeriveCtx = { cfg, constants: { ...(reg.constants || {}) }, identity: identity as Record<string, string> }
  return { ...base, vars: computeVars(fw.variables, base) }
}

// ----------------------------------------------------------------- derive_fn

export function purgeRules(fw: FrameworkReg, reg: Registry, cfg: any): any[] | null {
  const ctx = deriveCtx(fw, reg, cfg)
  const entity = ctx.vars?.entity
  const logRoot = reg.constants?.log_root
  if (!logRoot) return null
  const block = modeBlock(fw, cfg)
  if (block === 's3_to_s3_config') {
    const work = getPath(cfg, `${block}.runtime.work_dir`)
    if (!work) return null
    const base = String(work).replace(/\/+$/, '')
    return [
      { path: `${base}/download`, include_globs: ['*.txt.gz', '*.txt.done'], older_than_days: 5 },
      { path: `${base}/encrypted`, include_globs: ['*.gpg'], older_than_days: 5 },
      { path: `${logRoot}/${entity || ''}`.replace(/\/$/, ''), include_globs: ['*.log'], older_than_days: 5 },
      { path: `${logRoot}/bi_wrapper`, include_globs: ['*.log'], older_than_days: 5 },
    ]
  }
  const out = getPath(cfg, `${block}.file.output_dir`)
  if (!out || !entity) return null
  const base = String(out).replace(/\/+$/, '')
  const name = String(getPath(cfg, `${block}.file.name_template`) || '.txt')
  const ext = name.includes('.') ? name.slice(name.lastIndexOf('.')) : '.txt'
  const encrypted = getPath(cfg, `${block}.encryption.enabled`) !== false
  const rules = []
  if (encrypted) rules.push({ path: `${base}/encrypted`, include_globs: ['*.gpg', '*.done'], older_than_days: 5 })
  rules.push({ path: `${base}/compressed`, include_globs: ['*.gz', '*.done'], older_than_days: 5 })
  rules.push({ path: `${base}/extract`, include_globs: [`*${ext}`, '*.done'], older_than_days: 5 })
  rules.push({ path: `${logRoot}/${entity}`, include_globs: ['*.log'], older_than_days: 5 })
  if (encrypted) rules.push({ path: `${logRoot}/bi_wrapper`, include_globs: ['*.log'], older_than_days: 5 })
  return rules
}

const DERIVE_FNS: Record<string, (fw: FrameworkReg, reg: Registry, cfg: any) => any> = { purge_rules: purgeRules }

// ----------------------------------------------------------------- derivations

export function derivedValue(field: Field, fw: FrameworkReg, reg: Registry, cfg: any, identity?: Partial<Identity>): any {
  if (field.derive_fn) return DERIVE_FNS[field.derive_fn]?.(fw, reg, cfg) ?? null
  if (!field.derive) return null
  const v = evaluateLoose(field.derive, deriveCtx(fw, reg, cfg, identity))
  return v === null ? null : coerce(field.type, v)
}

function deriveItems(field: Field, fw: FrameworkReg, reg: Registry, cfg: any, pinnedItems: Set<string>): any[] | null {
  const list = getPath(cfg, field.path)
  if (!Array.isArray(list) || !field.item_fields?.some((i) => i.derive)) return null
  const ctx = deriveCtx(fw, reg, cfg)
  let changed = false
  const next = list.map((item: any, idx: number) => {
    let it = item
    for (const f of field.item_fields || []) {
      if (!f.derive || pinnedItems.has(`${field.path}[${idx}].${f.key}`)) continue
      const v = evaluateLoose(f.derive, { ...ctx, item: it })
      if (v !== null && it?.[f.key] !== v) {
        it = { ...it, [f.key]: v }
        changed = true
      }
    }
    return it
  })
  return changed ? next : null
}

export type DeriveResult = { cfg: any; identity: Partial<Identity>; derived: Set<string> }

/**
 * Fill every derivable field that the user has not pinned. Runs a few
 * passes so chains (log_dir -> lock_dir) settle.
 */
export function applyDerivations(
  fw: FrameworkReg, reg: Registry, cfg: any, identity: Partial<Identity>, pinned: Set<string>,
): DeriveResult {
  let out = cfg
  let ident = { ...identity }
  const derived = new Set<string>()
  for (let pass = 0; pass < 3; pass++) {
    let changed = false
    for (const f of fw.fields) {
      if (f.status === 'deprecated' || !fieldApplies(f, fw, out)) continue
      // A derivable field that is hidden (e.g. the GPG keys while encryption is off) is not filled, and an
      // auto-filled value left over from when it was visible is removed: "off" means the keys are not emitted.
      if ((f.derive || f.derive_fn) && f.visible_when && !isVisible(f, out, modeBlock(fw, out))) {
        if (!pinned.has(f.path) && getPath(out, f.path) !== undefined) { out = unsetPath(out, f.path); changed = true }
        continue
      }
      if ((f.derive || f.derive_fn) && !pinned.has(f.path)) {
        const v = derivedValue(f, fw, reg, out, ident)
        if (v !== null && v !== undefined) {
          derived.add(f.path)
          if (JSON.stringify(getPath(out, f.path)) !== JSON.stringify(v)) {
            out = setPath(out, f.path, v)
            changed = true
          }
        }
      }
      if (f.type === 'object_list') {
        const items = deriveItems(f, fw, reg, out, pinned)
        if (items) { out = setPath(out, f.path, items); changed = true }
      }
    }
    const ctx = deriveCtx(fw, reg, out, ident)
    for (const [col, tpl] of Object.entries(fw.identity || {})) {
      if (pinned.has(`@${col}`)) continue
      const v = evaluateLoose(tpl, ctx)
      if (v !== null) {
        derived.add(`@${col}`)
        if ((ident as any)[col] !== v) { ident = { ...ident, [col]: v }; changed = true }
      }
    }
    if (!changed) break
  }
  return { cfg: out, identity: ident, derived }
}

/** For an existing config: pin every derivable field whose stored value differs from the convention. */
export function initialPins(fw: FrameworkReg, reg: Registry, cfg: any, identity: Partial<Identity>): Set<string> {
  const pins = new Set<string>()
  for (const f of fw.fields) {
    // list items (e.g. destinations[i].s3_path) are checked too: the list itself has no derivation, its items do
    if (!(f.derive || f.derive_fn) && !(f.type === 'object_list' && f.item_fields?.some((i) => i.derive))) continue
    const cur = getPath(cfg, f.path)
    if (isEmpty(cur)) continue
    // stored but hidden (encryption off with keys still in the JSON): keep exactly what is stored
    if (f.visible_when && !isVisible(f, cfg, modeBlock(fw, cfg))) { pins.add(f.path); continue }
    if (f.derive || f.derive_fn) {
      const v = derivedValue(f, fw, reg, cfg, identity)
      if (v === null || JSON.stringify(v) !== JSON.stringify(cur)) pins.add(f.path)
    }
    if (f.type === 'object_list' && Array.isArray(cur)) {
      const ctx = deriveCtx(fw, reg, cfg)
      cur.forEach((item: any, idx: number) => {
        for (const it of f.item_fields || []) {
          if (!it.derive || isEmpty(item?.[it.key])) continue
          if (evaluateLoose(it.derive, { ...ctx, item }) !== item[it.key]) pins.add(`${f.path}[${idx}].${it.key}`)
        }
      })
    }
  }
  for (const col of Object.keys(fw.identity || {})) pins.add(`@${col}`)   // never rename existing rows
  return pins
}

/**
 * Pins for list items (e.g. destinations[1].s3_path) after the person changed a list: an edited derived key
 * is pinned (so it is not re-derived over what they typed; clearing it hands it back to the convention), and
 * pins follow their item when it is removed or moved.
 */
export type ListChange = { kind: 'edit'; index: number; key: string; value: any } | { kind: 'remove'; index: number } | { kind: 'move'; from: number; to: number }
export function listPins(pins: Set<string>, fieldPath: string, change: ListChange): Set<string> {
  const re = new RegExp('^' + fieldPath.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\[(\\d+)\\]\\.(.+)$')
  const next = new Set<string>()
  const keep: [number, string][] = []
  for (const p of pins) {
    const m = p.match(re)
    if (!m) { next.add(p); continue }
    keep.push([Number(m[1]), m[2]])
  }
  const at = (i: number, k: string) => `${fieldPath}[${i}].${k}`
  for (const [i, k] of keep) {
    if (change.kind === 'remove') { if (i === change.index) continue; next.add(at(i > change.index ? i - 1 : i, k)) }
    else if (change.kind === 'move') {
      const { from, to } = change
      const ni = i === from ? to : from < to && i > from && i <= to ? i - 1 : from > to && i >= to && i < from ? i + 1 : i
      next.add(at(ni, k))
    } else next.add(at(i, k))
  }
  if (change.kind === 'edit') {
    if (isEmpty(change.value)) next.delete(at(change.index, change.key))
    else next.add(at(change.index, change.key))
  }
  return next
}

/** Fresh config for a framework (+ optional preset): defaults of every active field. */
export function seedConfig(fw: FrameworkReg, reg: Registry, preset?: Preset): any {
  let cfg: any = {}
  if (preset) cfg = JSON.parse(JSON.stringify(preset.config))
  if (fw.detect === 'mode' && !cfg.mode) cfg.mode = 'TABLE_TO_S3'
  for (const f of fw.fields) {
    if (f.status !== 'active' || !fieldApplies(f, fw, cfg)) continue
    if (f.default === undefined || getPath(cfg, f.path) !== undefined) continue
    if (f.visible_when && !isVisible(f, cfg, modeBlock(fw, cfg))) continue
    // Only keys most real configs carry (or that a person must decide) - keeps new configs lean.
    if (f.tier !== 'major' && !f.required && (f.usage_pct ?? 100) < 50) continue
    cfg = setPath(cfg, f.path, resolveDefault(f, reg))
  }
  return cfg
}

// ----------------------------------------------------------------- completeness

export type Completeness = {
  essentials: { filled: number; total: number; missing: { path: string; label: string }[] }
  overall: { filled: number; total: number }
  pct: number
  autoFilled: number
}

export function completeness(fw: FrameworkReg, cfg: any, identity: Partial<Identity>, derived: Set<string>): Completeness {
  const block = modeBlock(fw, cfg)
  const missing: { path: string; label: string }[] = []
  let eFilled = 0, eTotal = 0, oFilled = 0, oTotal = 0
  for (const col of IDENTITY_COLS) {
    eTotal++; oTotal++
    if ((identity as any)[col]) { eFilled++; oFilled++ } else missing.push({ path: `@${col}`, label: col.replace('_nm', ' name').replace('_', ' ') })
  }
  for (const f of fw.fields) {
    if (f.status === 'deprecated' || !fieldApplies(f, fw, cfg) || !isVisible(f, cfg, block)) continue
    const filled = !isEmpty(getPath(cfg, f.path))
    const essential = f.tier === 'major' || (f.required && !f.derive && f.default === undefined)
    if (essential) {
      eTotal++
      if (filled) eFilled++
      else missing.push({ path: f.path, label: f.label })
    }
    if (f.status === 'active' || f.required) {
      oTotal++
      if (filled) oFilled++
    }
  }
  const pct = eTotal ? Math.round((eFilled / eTotal) * 100) : 100
  return {
    essentials: { filled: eFilled, total: eTotal, missing },
    overall: { filled: oFilled, total: oTotal },
    pct,
    autoFilled: derived.size,
  }
}

export function enumOptions(e?: EnumOpt[]): { value: string; label: string }[] {
  return (e || []).map((o) => (typeof o === 'object' ? { value: String(o.value), label: o.label } : { value: String(o), label: String(o) }))
}
