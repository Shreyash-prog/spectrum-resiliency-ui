/* eslint-disable @typescript-eslint/no-explicit-any */
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { motion } from 'framer-motion'
import { EASE } from '@/components/ui/motion'
import { ArrowDown, ArrowUp, CircleHelp, Lightbulb, Target } from 'lucide-react'
import { Badge, Card, CardHeader, Field, Segmented, Select, Tip } from '@/components/ui/core'
import { cn, fmtNum } from '@/lib/utils'
import { dqBarStyle, GLYPH, TOKENS } from './trendColors'

// --------------------------------------------------------------------------- legend

export type LegendItem = { label: string; kind: 'bar' | 'band' | 'line' | 'dash' | 'dot'; color: string; opacity?: number; glyph?: string; hint?: string }

function Swatch({ item }: { item: LegendItem }) {
  const { kind, color, opacity = 1 } = item
  if (kind === 'band') return <span className="inline-block h-3 w-5 rounded-sm" style={{ background: color, opacity: 0.18, outline: `1px solid ${color}`, outlineOffset: -1 }} aria-hidden />
  if (kind === 'line') return <span className="inline-block h-0.5 w-5 rounded-full" style={{ background: color }} aria-hidden />
  if (kind === 'dash') return <span className="inline-block w-5 border-t-2 border-dashed" style={{ borderColor: color }} aria-hidden />
  if (kind === 'dot') return <span className="inline-block w-5 border-t-2 border-dotted" style={{ borderColor: color }} aria-hidden />
  return <span className="inline-block h-3 w-3 rounded-[3px]" style={{ background: color, opacity }} aria-hidden />
}

/** Swatch + meaning, shown under each chart. */
export function ChartLegend({ items, className, testId }: { items: LegendItem[]; className?: string; testId?: string }) {
  return (
    <ul className={cn('flex flex-wrap gap-x-4 gap-y-1.5 px-5 pb-4 text-[12px] text-ink-2', className)} aria-label="Colour legend" data-testid={testId}>
      {items.map((it) => (
        <li key={it.label} className="inline-flex items-center gap-1.5" title={it.hint}>
          <Swatch item={it} />
          {it.glyph && <span className="text-[12px] leading-none" style={{ color: it.color }} aria-hidden>{it.glyph}</span>}
          <span>{it.label}</span>
        </li>
      ))}
    </ul>
  )
}

export function dqLegend(method: string, metricLabel: string): LegendItem[] {
  const items: LegendItem[] = [
    { label: `Rise: more ${metricLabel} than expected (bad)`, kind: 'bar', color: TOKENS.rise, glyph: GLYPH.up },
    { label: `Fall: fewer ${metricLabel} than expected (good)`, kind: 'bar', color: TOKENS.fall, glyph: GLYPH.down },
    { label: 'Inside the expected band', kind: 'bar', color: TOKENS.inside, opacity: 0.85 },
    { label: 'Lighter shade: moderate, full colour: strong', kind: 'bar', color: TOKENS.rise, opacity: 0.55 },
    { label: 'Not scored yet (too little history)', kind: 'bar', color: TOKENS.pending, opacity: 0.4 },
    { label: method === 'ewma' || method === 'spc' ? 'Control limits' : 'Expected band', kind: 'band', color: TOKENS.band },
    { label: method === 'ewma' || method === 'spc' ? 'Centre line' : method === 'pct_change' ? 'Comparison value' : 'Expected', kind: 'dash', color: TOKENS.expected },
  ]
  if (method === 'ewma') items.push({ label: 'Smoothed level (EWMA)', kind: 'line', color: TOKENS.stat })
  if (method === 'spc') items.push({ label: '1σ and 2σ zones', kind: 'dot', color: TOKENS.pending })
  return items
}

/** Recharts <LabelList content> renderer: ▲ / ▼ above a flagged bar. */
export function glyphLabel(rows: { glyph?: string; glyphColor?: string }[]) {
  return function GlyphLabel(props: any) {
    const row = rows[props.index]
    if (!row?.glyph || props.x == null) return null
    const y = Math.max(10, Number(props.y) - 4)
    return <text x={Number(props.x) + Number(props.width) / 2} y={y} textAnchor="middle" fontSize={12} fill={row.glyphColor} aria-hidden>{row.glyph}</text>
  }
}

// --------------------------------------------------------------------------- number settings

/**
 * A threshold you can set to any value: quick picks for the usual choices plus a box
 * for your own number. Typing is checked against the allowed range and applied when
 * you pause, press Enter or leave the box, so a half-typed number never runs a query.
 */
export function NumberSetting({ label, value, def, onChange, presets = [], min, max, step = 0.1, unit = '', fmt, testId, hint }: {
  label: string; value: string; def: number; onChange: (v: string) => void; presets?: number[]; min: number; max: number
  step?: number; unit?: string; fmt?: (n: number) => string; testId?: string; hint?: string
}) {
  const id = useId()
  const cur = value === '' ? def : Number(value)
  // the box holds your own number; when a quick pick is chosen it stays empty
  const own = (x: number) => (presets.includes(x) ? '' : String(x))
  const [draft, setDraft] = useState(own(cur))
  const focused = useRef(false)
  useEffect(() => { if (!focused.current) setDraft(own(cur)) }, [cur]) // eslint-disable-line react-hooks/exhaustive-deps
  const n = Number(draft)
  const bad = draft.trim() !== '' && (Number.isNaN(n) || n < min || n > max)
  const commit = (d = draft) => {
    const x = Number(d)
    if (d.trim() === '' || Number.isNaN(x) || x < min || x > max || x === cur) return
    onChange(x === def ? '' : String(x))
  }
  useEffect(() => {
    if (!focused.current || bad) return undefined
    const t = setTimeout(() => commit(), 700)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft])
  const show = fmt || ((x: number) => `${x}${unit}`)
  return (
    <div data-testid={testId}>
      <span className="label">{label}</span>
      <div className="flex items-center gap-1.5">
        {presets.length > 0 && (
          <div role="radiogroup" aria-label={label} className="inline-flex rounded-xl bg-sunken p-1 ring-1 ring-inset ring-line">
            {presets.map((p) => (
              <button key={p} type="button" role="radio" aria-checked={cur === p} onClick={() => { setDraft(''); onChange(p === def ? '' : String(p)) }}
                className={cn('relative h-8 rounded-lg px-3 text-[13.5px] font-semibold transition-colors cursor-pointer', cur === p ? 'text-ink' : 'text-ink-3 hover:text-ink')}>
                {cur === p && <motion.span layoutId={`ns-${id}`} className="absolute inset-0 rounded-lg bg-surface shadow-card ring-1 ring-line/60" transition={{ duration: 0.22, ease: EASE }} />}
                <span className="relative">{show(p)}</span>
              </button>
            ))}
          </div>
        )}
        <label className={cn('flex h-10 items-center rounded-lg border bg-surface pl-2.5 pr-2 transition-[border-color,box-shadow] focus-within:shadow-glow',
          bad ? 'border-bad focus-within:border-bad' : draft === '' ? 'border-line focus-within:border-brand-500' : 'border-brand-500 ring-1 ring-brand-500/30')}>
          <span className="sr-only">{label}: your own value</span>
          <input type="number" inputMode="decimal" min={min} max={max} step={step} value={draft} data-testid={testId ? `${testId}-input` : undefined}
            placeholder="Other" onFocus={() => { focused.current = true }} onBlur={() => { focused.current = false; commit(); if (bad || draft.trim() === '') setDraft(own(cur)) }}
            onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') commit() }}
            className="w-14 bg-transparent text-[13.5px] font-semibold tabular text-ink outline-none placeholder:font-normal placeholder:text-ink-3 [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none" />
          {unit && <span className="text-[12.5px] font-semibold text-ink-3">{unit}</span>}
        </label>
      </div>
      <div className={cn('mt-1 text-[12px]', bad ? 'text-bad' : 'text-ink-3')}>{bad ? `Use a number from ${min} to ${max}` : hint || (value === '' ? 'Default' : `Default ${show(def)}`)}</div>
    </div>
  )
}

// --------------------------------------------------------------------------- method picker

export type Method = { id: string; label: string; short?: string; summary: string; how_to_read: string; best_for?: string; k_options?: number[]; k_default?: number | null }
export type MethodState = { method: string; k: string; pct: string; compare: string; metric: string; baseline?: string; lam?: string }

export const FALLBACK_METHODS: Method[] = [
  { id: 'robust_z', label: 'Robust z-score (median / MAD)', summary: 'Compares each day with the recent median; resistant to outliers.', how_to_read: '', k_options: [2.5, 3.5], k_default: 3.5 },
  { id: 'rolling_sigma', label: 'Rolling mean ± kσ', summary: 'Compares each day with the recent average.', how_to_read: '', k_options: [2, 3], k_default: 3 },
  { id: 'iqr', label: 'IQR / Tukey fences', summary: 'Flags days outside the box-plot fences.', how_to_read: '', k_options: [1.5, 3], k_default: 1.5 },
  { id: 'ewma', label: 'EWMA control chart', summary: 'Catches small but lasting shifts.', how_to_read: '', k_options: [2.7, 3], k_default: 3 },
  { id: 'seasonal', label: 'Day-of-week baseline', summary: 'Compares with the same weekday in earlier weeks.', how_to_read: '', k_options: [2, 3], k_default: 3 },
  { id: 'pct_change', label: 'Percent change', summary: 'Flags big moves vs the previous day or the recent median.', how_to_read: '', k_options: [] },
  { id: 'spc', label: 'SPC rules (Western Electric / Nelson)', summary: 'Control chart with run rules.', how_to_read: '', k_options: [] },
]

const K_LABEL: Record<string, string> = { robust_z: 'Threshold (robust z)', rolling_sigma: 'Band width', iqr: 'Fence (× IQR)', ewma: 'Limit (L × σ)', seasonal: 'Band width' }
const kText = (method: string, k: number) => (method === 'iqr' ? `${k}×` : method === 'robust_z' ? `${k}` : `${k}σ`)

export function MethodControls({ methods, state, onChange, hasTotals }: { methods: Method[]; state: MethodState; onChange: (s: MethodState) => void; hasTotals: boolean }) {
  const m = methods.find((x) => x.id === state.method) || methods[0]
  const kOpts = m?.k_options || []
  const set = (patch: Partial<MethodState>) => onChange({ ...state, ...patch })
  return (
    <div data-testid="dq-method-controls">
      <div className="flex flex-wrap items-start gap-x-5 gap-y-3">
        <label className="block min-w-[280px]"><span className="label">Detection method</span>
          <Select value={state.method} onChange={(e) => onChange({ ...state, method: e.target.value, k: '' })} aria-label="Detection method" data-testid="dq-method-select">
            {methods.map((x) => <option key={x.id} value={x.id}>{x.label}{x.id === 'robust_z' ? ' (default)' : ''}</option>)}
          </Select></label>
        {kOpts.length > 0 && (
          <NumberSetting label={K_LABEL[state.method] || 'Sensitivity'} testId="dq-k" value={state.k} def={Number(m.k_default ?? kOpts[0])} onChange={(v) => set({ k: v })}
            presets={kOpts} min={0.5} max={10} step={0.1} fmt={(k) => kText(state.method, k)} hint="Lower flags more days, higher flags fewer" />
        )}
        {state.method === 'pct_change' && <>
          <Field label="Compare with"><Segmented ariaLabel="Compare with" value={state.compare} onChange={(v) => set({ compare: v })} options={[{ value: 'baseline', label: 'Recent median' }, { value: 'previous', label: 'Previous day' }]} /></Field>
          <NumberSetting label="Threshold" testId="dq-pct" value={state.pct === '50' ? '' : state.pct} def={50} onChange={(v) => set({ pct: v || '50' })}
            presets={[25, 50, 100]} min={1} max={1000} step={5} unit="%" fmt={(p) => `±${p}%`} hint="Flag a day that moves more than this" />
        </>}
        {state.method === 'ewma' && (
          <NumberSetting label="Smoothing (λ)" testId="dq-lam" value={state.lam || ''} def={0.25} onChange={(v) => set({ lam: v })}
            presets={[0.1, 0.25, 0.5]} min={0.05} max={1} step={0.05} hint="Smaller reacts slower but catches small shifts" />
        )}
        {!(state.method === 'pct_change' && state.compare === 'previous') && (
          <NumberSetting label="History used" testId="dq-baseline" value={state.baseline || ''} def={28} onChange={(v) => set({ baseline: v })}
            presets={[14, 28, 56]} min={7} max={180} step={1} unit=" d" fmt={(d) => `${d}d`} hint="Earlier days each day is compared with" />
        )}
        <Field label="Measure"><Segmented ariaLabel="Measure" value={state.metric} onChange={(v) => set({ metric: v })} options={[{ value: 'errors', label: 'Rejected rows' }, { value: 'err_pct', label: 'Reject %' }]} /></Field>
      </div>
      <div className="mt-3 flex items-start gap-2 rounded-xl bg-sunken px-3.5 py-2.5 text-[12.5px] text-ink-2">
        <Target className="mt-0.5 h-4 w-4 shrink-0 text-brand-600" aria-hidden />
        <p className="min-w-0 flex-1">
          <span className="font-semibold text-ink">{m?.label}.</span> {m?.summary}
          {m?.best_for && <span className="text-ink-3"> Best for: {m.best_for}</span>}
          {state.metric === 'err_pct' && !hasTotals && <span className="text-warn"> No source totals for this table, so the reject % can't be scored.</span>}
        </p>
        {m?.how_to_read && (
          <Tip text={m.how_to_read}>
            <button type="button" className="inline-flex shrink-0 items-center gap-1 font-semibold text-brand-600 hover:text-brand-700 cursor-pointer" aria-label={`How to read this: ${m.how_to_read}`}>
              <CircleHelp className="h-3.5 w-3.5" />How to read this
            </button>
          </Tip>
        )}
      </div>
    </div>
  )
}

// --------------------------------------------------------------------------- summary panel

function Count({ n, label, icon, tone }: { n: number; label: string; icon: ReactNode; tone: 'bad' | 'ok' | 'brand' }) {
  const tones = { bad: 'text-bad bg-bad/10 ring-bad/20', ok: 'text-ok bg-ok/10 ring-ok/20', brand: 'text-brand-600 bg-brand-50 ring-brand-500/20' }
  return (
    <div className={cn('flex items-center gap-2.5 rounded-xl px-3 py-2 ring-1 ring-inset', tones[tone])}>
      {icon}
      <div><div className="text-[20px] font-extrabold leading-none tabular">{n}</div><div className="mt-0.5 text-[12px] font-semibold">{label}</div></div>
    </div>
  )
}

export function TrendSummary({ analysis, onPickDay }: { analysis: any; onPickDay?: (day: string) => void }) {
  const s = analysis?.summary
  if (!s) return null
  const st = s.strongest
  const style = st ? dqBarStyle(st) : null
  return (
    <Card data-testid="dq-trend-summary">
      <CardHeader title="What the method found" description={`${analysis.method_label} · ${analysis.basis}`} />
      <div className="space-y-4 px-5 pb-5">
        <div className="grid grid-cols-3 gap-2.5">
          <Count n={s.rises} label="Rises (worse)" tone="bad" icon={<ArrowUp className="h-4 w-4" aria-hidden />} />
          <Count n={s.falls} label="Falls (better)" tone="ok" icon={<ArrowDown className="h-4 w-4" aria-hidden />} />
          <Count n={Math.max(0, s.scored_days - s.flagged)} label="Days inside band" tone="brand" icon={<Target className="h-4 w-4" aria-hidden />} />
        </div>
        <p className="text-[14px] font-semibold text-ink">{s.headline}.</p>
        {st && style && (
          <button type="button" onClick={() => onPickDay?.(st.day)} className={cn('block w-full rounded-xl border px-3.5 py-2.5 text-left cursor-pointer transition-colors',
            st.flag === 'rise' ? 'border-bad/30 bg-bad/5 hover:bg-bad/10' : 'border-ok/30 bg-ok/5 hover:bg-ok/10')}>
            <div className="flex flex-wrap items-center gap-2 text-[13px] font-bold text-ink">
              <span style={{ color: style.fill }} aria-hidden>{style.glyph}</span>Strongest finding · {st.day}
              <Badge tone={style.tone === 'bad' ? 'bad' : 'ok'}>{style.label}</Badge>
              {st.rule && <Badge tone="neutral">{st.rule.split(':')[0]}</Badge>}
            </div>
            <p className="mt-1 text-[12.5px] text-ink-2">{st.reason}</p>
          </button>
        )}
        <div>
          <h4 className="mb-1.5 text-[12.5px] font-semibold text-ink-3">Reasoning</h4>
          <ul className="list-disc space-y-1 pl-5 text-[12.5px] text-ink-2">
            {(s.reasoning || []).slice(st ? 1 : 0).map((t: string, i: number) => <li key={i}>{t}</li>)}
          </ul>
        </div>
        {!!s.what_to_do?.length && (
          <div className="rounded-xl border border-info/30 bg-info/5 px-3.5 py-2.5">
            <div className="flex items-center gap-2 text-[13px] font-bold text-ink"><Lightbulb className="h-4 w-4 text-info" aria-hidden />What to do</div>
            <ul className="mt-1 list-disc space-y-1 pl-5 text-[12.5px] text-ink-2">{s.what_to_do.map((t: string, i: number) => <li key={i}>{t}</li>)}</ul>
          </div>
        )}
      </div>
    </Card>
  )
}

// --------------------------------------------------------------------------- flagged days

export function FlaggedDays({ points, metric, onPickDay }: { points: any[]; metric: string; onPickDay: (day: string) => void }) {
  const flagged = points.filter((p) => p.flag).slice().reverse()
  const fmt = (v: number | null) => (v == null ? '-' : metric === 'err_pct' ? `${Number(v).toFixed(2)}%` : fmtNum(Math.round(v)))
  return (
    <Card data-testid="dq-flagged-days">
      <CardHeader title="Flagged days" description="Newest first. Click a day to see its sample rows." />
      <div className="max-h-[460px] space-y-2 overflow-y-auto px-5 pb-5 scroll-thin">
        {!flagged.length && <p className="text-[13px] text-ink-3">No day falls outside the expected band with this method.</p>}
        {flagged.map((p) => {
          const st = dqBarStyle(p)
          return (
            <button key={p.day} type="button" onClick={() => onPickDay(p.day)} className="block w-full rounded-xl border border-line px-3.5 py-2.5 text-left transition-colors hover:bg-sunken cursor-pointer">
              <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
                <span className="font-mono font-semibold text-ink">{p.day}</span>
                <Badge tone={st.tone === 'bad' ? 'bad' : 'ok'}><span aria-hidden>{st.glyph}</span> {st.label}</Badge>
                {p.rule && <Badge tone="neutral">{String(p.rule).split(':')[0]}</Badge>}
                <span className="ml-auto tabular text-ink-3">{fmt(p.value)} vs {fmt(p.expected)} expected</span>
              </div>
              <p className="mt-1 text-[12.5px] text-ink-2">{p.reason}</p>
            </button>
          )
        })}
      </div>
    </Card>
  )
}

// --------------------------------------------------------------------------- tooltip

export function DqTrendTooltip({ active, payload, label, metric }: { active?: boolean; payload?: any[]; label?: string; metric: string }) {
  if (!active || !payload?.length) return null
  const p = payload[0]?.payload
  if (!p) return null
  const st = dqBarStyle(p)
  const fmt = (v: number | null | undefined) => (v == null ? '-' : metric === 'err_pct' ? `${Number(v).toFixed(2)}%` : Number(Math.round(v)).toLocaleString())
  return (
    <div className="max-w-xs rounded-xl border border-line bg-raised px-3 py-2 text-[12.5px] shadow-lift">
      <div className="mb-1 flex items-center gap-2 font-semibold text-ink">{label}<Badge tone={st.tone === 'neutral' ? 'neutral' : st.tone}>{st.glyph ? `${st.glyph} ` : ''}{st.label}</Badge></div>
      <div className="grid grid-cols-[auto_1fr] gap-x-4 text-ink-2">
        <span>{metric === 'err_pct' ? 'Reject %' : 'Rejected rows'}</span><span className="text-right font-semibold tabular text-ink">{fmt(p.value)}</span>
        {p.expected != null && <><span>Expected</span><span className="text-right tabular">{fmt(p.expected)}</span></>}
        {p.lower != null && <><span>Band</span><span className="text-right tabular">{fmt(p.lower)} – {fmt(p.upper)}</span></>}
        {p.stat != null && <><span>Smoothed</span><span className="text-right tabular">{fmt(p.stat)}</span></>}
        {metric !== 'err_pct' && p.err_pct != null && <><span>Reject %</span><span className="text-right tabular">{p.err_pct}%</span></>}
      </div>
      {p.reason && <p className="mt-1.5 border-t border-line pt-1.5 text-[12px] text-ink-2">{p.reason}</p>}
    </div>
  )
}
