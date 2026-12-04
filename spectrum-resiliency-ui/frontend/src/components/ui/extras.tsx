// CodeEditor (lazy CodeMirror), CompletenessBanner (the Studio's signature
// element), JsonDiff, Stat.
import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { motion, useMotionValue, useSpring, useTransform, animate } from 'framer-motion'
import { Sparkles, CircleDashed, CheckCircle2, ArrowUp, ArrowDown, Minus, RefreshCw } from 'lucide-react'
import { CountUp } from './motion'
import { cn } from '@/lib/utils'
import { Skeleton } from './core'

const CM = lazy(async () => {
  const [{ default: CodeMirror, EditorView }, { json }, { sql, PLSQL }, { HighlightStyle, syntaxHighlighting }, { tags: t }, { Prec }] = await Promise.all([
    import('@uiw/react-codemirror'), import('@codemirror/lang-json'), import('@codemirror/lang-sql'),
    import('@codemirror/language'), import('@lezer/highlight'), import('@codemirror/state'),
  ])
  // dark theme token colours, all >= 4.5:1 on the editor background (the stock dark palette dipped to ~3.7:1)
  const darkTokens = Prec.highest(syntaxHighlighting(HighlightStyle.define([
    { tag: [t.propertyName, t.attributeName], color: '#9cdcfe' }, { tag: [t.string, t.special(t.string)], color: '#e7a07f' },
    { tag: [t.keyword, t.operatorKeyword, t.modifier, t.definitionKeyword, t.controlKeyword], color: '#ffb86b' }, { tag: [t.number, t.bool, t.null, t.atom], color: '#b8e0a0' },
    { tag: [t.typeName, t.className, t.standard(t.name)], color: '#6fe0c8' }, { tag: [t.function(t.variableName)], color: '#f3e59a' },
    { tag: [t.comment, t.lineComment, t.blockComment], color: '#9aa7b8', fontStyle: 'italic' }, { tag: [t.name, t.variableName, t.operator, t.punctuation], color: '#e6edf6' },
  ])))
  // light theme token colours: the stock light palette paints keywords purple (#708), which the design rules exclude; blue / teal / amber / green, all >= 4.5:1 on white
  const lightTokens = Prec.highest(syntaxHighlighting(HighlightStyle.define([
    { tag: [t.propertyName, t.attributeName], color: '#0b5cad' }, { tag: [t.string, t.special(t.string)], color: '#9a3f00' },
    { tag: [t.keyword, t.operatorKeyword, t.modifier, t.definitionKeyword, t.controlKeyword], color: '#0a58a8' }, { tag: [t.number, t.bool, t.null, t.atom], color: '#0b6a3b' },
    { tag: [t.typeName, t.className, t.standard(t.name)], color: '#0a6b66' }, { tag: [t.function(t.variableName)], color: '#7a5600' },
    { tag: [t.comment, t.lineComment, t.blockComment], color: '#5a6676', fontStyle: 'italic' }, { tag: [t.name, t.variableName, t.operator, t.punctuation], color: '#1d2733' },
  ])))
  function Editor(p: { value: string; onChange?: (v: string) => void; lang: 'json' | 'sql' | 'text'; height: string; readOnly?: boolean; dark: boolean; label?: string }) {
    // the accessible name must sit on the editable element (.cm-content), not the wrapper
    const darkOrLight = (d: boolean) => (d ? darkTokens : lightTokens)
    const a11y = EditorView.contentAttributes.of({ 'aria-label': p.label || `${p.lang.toUpperCase()} editor` })
    const ext = [a11y, ...(p.lang === 'json' ? [json()] : p.lang === 'sql' ? [sql({ dialect: PLSQL })] : []), darkOrLight(p.dark)]
    return (
      <CodeMirror value={p.value} onChange={p.onChange} extensions={ext} height={p.height} readOnly={p.readOnly} theme={p.dark ? 'dark' : 'light'}
        aria-label={p.label}
        basicSetup={{ lineNumbers: true, foldGutter: true, highlightActiveLine: !p.readOnly, autocompletion: false }} />
    )
  }
  return { default: Editor }
})

function useDark() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))
  useEffect(() => {
    const o = new MutationObserver(() => setDark(document.documentElement.classList.contains('dark')))
    o.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
    return () => o.disconnect()
  }, [])
  return dark
}

export function CodeEditor({ value, onChange, lang = 'json', height = '360px', readOnly, className, label }: {
  value: string; onChange?: (v: string) => void; lang?: 'json' | 'sql' | 'text'; height?: string; readOnly?: boolean; className?: string; label?: string
}) {
  const dark = useDark()
  return (
    <div className={cn('overflow-hidden rounded-xl border border-line', className)} data-testid={label ? `editor-${label}` : undefined} data-length={value.length}>
      {label && <textarea hidden readOnly value={value} data-editor-value aria-hidden tabIndex={-1} />}
      <Suspense fallback={<Skeleton className="w-full" />}>
        <CM value={value} onChange={onChange} lang={lang} height={height} readOnly={readOnly} dark={dark} label={label} />
      </Suspense>
    </div>
  )
}

function AnimatedNumber({ value }: { value: number }) {
  const mv = useMotionValue(0)
  const rounded = useTransform(mv, (v) => Math.round(v))
  const [shown, setShown] = useState(0)
  useEffect(() => rounded.on('change', setShown), [rounded])
  useEffect(() => { const c = animate(mv, value, { duration: 0.9, ease: [0.2, 0.8, 0.2, 1] }); return () => c.stop() }, [value, mv])
  return <>{shown}</>
}

/**
 * Navy strip with an animated ring and a "signal" bar: how much of what a
 * person must decide is filled, plus how many fields were filled for them.
 */
export function CompletenessBanner({ pct, essentials, overall, autoFilled, missing, onJump, title, subtitle, right }: {
  pct: number
  essentials: { filled: number; total: number }
  overall: { filled: number; total: number }
  autoFilled: number
  missing: { path: string; label: string }[]
  onJump?: (path: string) => void
  title: ReactNode
  subtitle?: ReactNode
  right?: ReactNode
}) {
  const spring = useSpring(0, { stiffness: 70, damping: 18 })
  useEffect(() => { spring.set(pct) }, [pct, spring])
  const dash = useTransform(spring, (v) => `${(v / 100) * 163.4} 163.4`)
  const width = useTransform(spring, (v) => `${v}%`)
  const done = pct >= 100
  const overallPct = overall.total ? Math.round((overall.filled / overall.total) * 100) : 100
  const lastPct = useRef(pct)
  const [pulse, setPulse] = useState(false)
  useEffect(() => {
    if (pct === 100 && lastPct.current < 100) { setPulse(true); const t = setTimeout(() => setPulse(false), 1400); return () => clearTimeout(t) }
    lastPct.current = pct
  }, [pct])

  return (
    <div className="relative overflow-hidden rounded-2xl bg-navy-900 text-white shadow-lift" data-testid="completeness-banner">
      {/* signal lines */}
      <svg className="pointer-events-none absolute inset-0 h-full w-full opacity-[0.16]" preserveAspectRatio="none" viewBox="0 0 800 120" aria-hidden>
        {[0, 1, 2, 3].map((i) => (
          <path key={i} d={`M0 ${70 + i * 12} C 160 ${20 + i * 18}, 320 ${110 - i * 10}, 480 ${60 + i * 6} S 720 ${30 + i * 14}, 800 ${55 + i * 10}`}
            fill="none" stroke="#38A0F0" strokeWidth={1.2 - i * 0.2} />
        ))}
      </svg>
      <div className="relative flex flex-wrap items-center gap-5 px-5 py-4 sm:px-6">
        <div className="relative h-[68px] w-[68px] shrink-0">
          <svg viewBox="0 0 60 60" className="h-full w-full -rotate-90" aria-hidden>
            <circle cx="30" cy="30" r="26" stroke="rgb(255 255 255 / 0.12)" strokeWidth="6" fill="none" />
            <motion.circle cx="30" cy="30" r="26" stroke={done ? '#34D399' : '#38A0F0'} strokeWidth="6" strokeLinecap="round" fill="none" style={{ strokeDasharray: dash }} />
          </svg>
          <div className="absolute inset-0 grid place-items-center">
            <span className="text-[19px] font-extrabold tabular" aria-live="polite" data-testid="completeness-pct"><AnimatedNumber value={pct} />%</span>
          </div>
          {pulse && <span className="absolute inset-0 rounded-full ring-4 ring-emerald-400/60 animate-ping" aria-hidden />}
        </div>
        <div className="min-w-[220px] flex-1">
          <div className="flex items-center gap-2">
            {done ? <CheckCircle2 className="h-4 w-4 text-emerald-300" /> : <CircleDashed className="h-4 w-4 text-sky-300" />}
            <h2 className="text-[16px] font-bold">{title}</h2>
          </div>
          {subtitle && <p className="mt-0.5 text-[12.5px] text-white/85">{subtitle}</p>}
          <div className="mt-2.5 h-2 w-full max-w-xl overflow-hidden rounded-full bg-white/10">
            <motion.div className={cn('h-full rounded-full', done ? 'bg-emerald-400' : 'bg-gradient-to-r from-brand-500 to-sky-300')} style={{ width }}>
              {!done && <div className="h-full w-full animate-stripes opacity-30" style={{ backgroundImage: 'linear-gradient(45deg, rgba(255,255,255,.5) 25%, transparent 25%, transparent 50%, rgba(255,255,255,.5) 50%, rgba(255,255,255,.5) 75%, transparent 75%)', backgroundSize: '20px 20px' }} />}
            </motion.div>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12.5px] text-white/90">
            <span><b className="text-white tabular">{essentials.filled}/{essentials.total}</b> essentials</span>
            <span><b className="text-white tabular">{overallPct}%</b> of the full config</span>
            <span className="inline-flex items-center gap-1"><Sparkles className="h-3.5 w-3.5 text-sky-300" /><b className="text-white tabular">{autoFilled}</b> filled for you</span>
          </div>
        </div>
        {right}
      </div>
      {missing.length > 0 && (
        <div className="relative flex flex-wrap items-center gap-1.5 border-t border-white/10 bg-white/[0.03] px-5 py-2 sm:px-6">
          <span className="mr-1 text-[12px] text-white/80">Still needed:</span>
          {missing.slice(0, 8).map((m) => (
            <button key={m.path} type="button" onClick={() => onJump?.(m.path)}
              className="rounded-full bg-white/10 px-2.5 py-0.5 text-[12px] font-semibold text-white hover:bg-white/20 cursor-pointer">{m.label}</button>
          ))}
          {missing.length > 8 && <span className="text-[12px] text-white/80">+{missing.length - 8} more</span>}
        </div>
      )}
    </div>
  )
}

/** Side-by-side-ish diff of two JSON documents: changed paths with before / after. */
export function JsonDiff({ before, after, paths }: { before: unknown; after: unknown; paths: string[] }) {
  const get = (o: unknown, p: string) => {
    if (p.startsWith('@')) return undefined
    return p.split('.').reduce<unknown>((c, k) => (c && typeof c === 'object' ? (c as Record<string, unknown>)[k] : undefined), o)
  }
  const show = (v: unknown) => (v === undefined ? '∅ (absent)' : typeof v === 'string' ? v : JSON.stringify(v))
  const rows = useMemo(() => paths.map((p) => ({ p, a: get(before, p), b: get(after, p) })), [paths, before, after])
  if (!rows.length) return <p className="text-[13px] text-ink-3">No changes.</p>
  return (
    <div className="overflow-hidden rounded-xl border border-line">
      {rows.map((r) => (
        <div key={r.p} className="grid grid-cols-1 gap-1 border-b border-line px-3 py-2 last:border-0 md:grid-cols-[220px_1fr_1fr] md:gap-3">
          <div className="mono truncate font-semibold text-ink" title={r.p}>{r.p}</div>
          <div className="mono break-all rounded bg-bad/5 px-2 py-1 text-bad line-through decoration-bad/40">{show(r.a)}</div>
          <div className="mono break-all rounded bg-ok/5 px-2 py-1 text-ok">{show(r.b)}</div>
        </div>
      ))}
    </div>
  )
}

function statSize(v: ReactNode): string {
  const n = typeof v === 'string' || typeof v === 'number' ? String(v).length : 0
  return n > 14 ? 'text-[20px]' : n > 11 ? 'text-[24px]' : n > 8 ? 'text-[28px]' : 'text-[32px]'
}

/** A KPI tile: icon, label, big number, and (when there is a previous period) a delta pill.
 *  `delta` is the % change against the previous period; `goodWhen` says which direction is good (rejects falling is good). */
export function Delta({ pct, goodWhen = 'up' }: { pct: number; goodWhen?: 'up' | 'down' }) {
  const flat = Math.abs(pct) < 0.05
  const good = flat ? null : (pct > 0) === (goodWhen === 'up')
  const cls = good === null ? 'bg-sunken text-ink-3' : good ? 'bg-ok/10 text-ok' : 'bg-bad/10 text-bad'
  return (
    <span data-testid="stat-delta" className={cn('inline-flex items-center gap-0.5 rounded-full px-2.5 py-0.5 text-[12px] font-semibold tabular', cls)} title="Change against the previous period">
      {flat ? <Minus className="h-3 w-3" aria-hidden /> : pct > 0 ? <ArrowUp className="h-3 w-3" aria-hidden /> : <ArrowDown className="h-3 w-3" aria-hidden />}<span className="sr-only">{flat ? 'No change' : pct > 0 ? 'Up' : 'Down'}</span>{Math.abs(pct).toFixed(Math.abs(pct) >= 10 ? 0 : 1)}%
    </span>
  )
}

export function Stat({ label, value, hint, icon, tone = 'brand', delta, goodWhen = 'up' }: { label: string; value: ReactNode; hint?: ReactNode; icon?: ReactNode; tone?: 'brand' | 'ok' | 'warn' | 'bad'; delta?: number | null; goodWhen?: 'up' | 'down' }) {
  const tile = { brand: 'bg-brand-50 text-brand-600', ok: 'bg-ok/10 text-ok', warn: 'bg-warn/10 text-warn', bad: 'bg-bad/10 text-bad' }
  return (
    <div className="card p-5" data-testid="stat">
      <div className="flex items-center justify-between gap-3">
        <span className="text-[13px] font-medium text-ink-2">{label}</span>
        {icon && <span className={cn('grid h-8 w-8 place-items-center rounded-xl', tile[tone])}>{icon}</span>}
      </div>
      {/* long figures (hundreds of millions) shrink to fit instead of being cut off */}
      <div className={cn('mt-3 min-w-0 font-bold leading-none tracking-tight tabular text-ink [overflow-wrap:anywhere]', statSize(value))} title={typeof value === 'string' || typeof value === 'number' ? String(value) : undefined}>{typeof value === 'string' || typeof value === 'number' ? <CountUp value={value} /> : value}</div>
      <div className="mt-3 flex flex-wrap items-center gap-2 text-[12px] text-ink-3">
        {delta != null && Number.isFinite(delta) ? <Delta pct={delta} goodWhen={goodWhen} /> : <span data-testid="stat-delta" className="inline-flex items-center rounded-full bg-sunken px-3 py-0.5 text-[12px] font-medium text-ink-3" title="No previous period to compare with">no prior period</span>}
        {hint && <span>{hint}</span>}
      </div>
    </div>
  )
}

/** A chart card: title, optional action, and a body that is never broken — loading shows a skeleton, no data shows an empty state.
 *  Charts occupy 60-70% of the card height and never touch its edge (equal 20px padding). */
export function ChartShell({ title, subtitle, action, loading, empty, emptyText = 'No data for this period', height = 220, children }: { title: ReactNode; subtitle?: ReactNode; action?: ReactNode; loading?: boolean; empty?: boolean; emptyText?: ReactNode; height?: number; children?: ReactNode }) {
  return (
    <section className="card p-5" data-testid="chart-shell">
      <header className="mb-4 flex items-start justify-between gap-3">
        <div className="min-w-0"><h3 className="text-[18px] font-semibold leading-tight text-ink">{title}</h3>{subtitle && <p className="mt-1 text-[13px] text-ink-3">{subtitle}</p>}</div>
        {action}
      </header>
      <div style={{ height }} className="relative">
        {loading ? <div data-testid="chart-loading" className="h-full w-full animate-pulse rounded-xl bg-sunken" aria-busy="true" />
          : empty ? <div data-testid="chart-empty" className="grid h-full place-items-center rounded-xl border border-dashed border-line text-center"><div><div className="mx-auto mb-2 h-8 w-8 rounded-full bg-sunken" aria-hidden /><p className="text-[13px] font-medium text-ink-2">{emptyText}</p><p className="meta mt-0.5">Nothing to draw yet</p></div></div>
          : children}
      </div>
    </section>
  )
}

/** Skeleton rows shaped like a table (not one grey block): the page looks laid out and alive from the first frame. */
export function RowsSkeleton({ rows = 8, cols = 5 }: { rows?: number; cols?: number }) {
  return (
    <div className="space-y-3 p-4" data-testid="rows-skeleton" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }).map((_, r) => (
        <div key={r} className="flex items-center gap-4">
          {Array.from({ length: cols }).map((__, c) => <div key={c} className={cn('relative h-4 overflow-hidden rounded-md bg-sunken', c === 0 ? 'w-1/4' : c === 1 ? 'w-24' : 'flex-1')}><div className="absolute inset-0 -translate-x-full animate-shimmer bg-gradient-to-r from-transparent via-white/40 dark:via-white/5 to-transparent" /></div>)}
        </div>
      ))}
    </div>
  )
}

/** How old the data is, and (with `onRefresh`) a Refresh button. Nothing refreshes on a timer: the person decides when they want the latest. */
export function Freshness({ fetching, updatedAt, className, onRefresh }: { fetching: boolean; updatedAt?: number; className?: string; onRefresh?: () => void }) {
  const [, tick] = useState(0)
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 5000); return () => clearInterval(t) }, [])
  const age = updatedAt ? Math.max(0, Math.round((Date.now() - updatedAt) / 1000)) : null
  return (
    <span className={cn('inline-flex items-center gap-2', className)}>
      <span data-testid="freshness" data-state={fetching ? 'updating' : 'idle'} className="meta inline-flex items-center gap-1.5" role="status" aria-live="polite">
        <span className={cn('h-1.5 w-1.5 rounded-full', fetching ? 'animate-pulse bg-brand-600' : 'bg-ok')} aria-hidden />
        {fetching ? 'Updating…' : age == null ? '' : age < 5 ? 'Updated just now' : age < 90 ? `Updated ${age} s ago` : `Updated ${Math.round(age / 60)} min ago`}
      </span>
      {onRefresh && (
        <button type="button" onClick={onRefresh} disabled={fetching} data-testid="refresh-data" title="Read the latest data now"
          className="inline-flex h-8 items-center gap-1.5 rounded-full bg-brand-50 px-3 text-[12.5px] font-semibold text-brand-700 ring-1 ring-brand-500/25 hover:bg-brand-100 disabled:opacity-60 cursor-pointer">
          <RefreshCw className={cn('h-3.5 w-3.5', fetching && 'animate-spin')} aria-hidden />Refresh
        </button>)}
    </span>
  )
}
