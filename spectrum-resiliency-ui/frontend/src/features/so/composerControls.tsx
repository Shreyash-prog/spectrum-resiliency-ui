// The Analyst's composer controls: Fast / Deep / Auto, the model picker, the context ring and the Claude token status dot.
// Models, defaults and per-environment limits come from the server (/copilot/models); nothing is hard-coded here.
import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Cpu, KeyRound, Zap } from 'lucide-react'
import { api } from '@/lib/api'
import { useClaudeBudget } from './analysisSources'
import { useEnv } from '@/lib/env'
import { cn } from '@/lib/utils'

export type Mode = 'fast' | 'deep' | 'auto'
type ModelInfo = { id: string; label: string; speed: number; intelligence: number; cost: number; context: number }
type Catalog = { models: ModelInfo[]; default_fast: string; default_deep: string; modes: Mode[]; explain: Record<Mode, string> }
type Ctx = { window: number; used: number; percent: number; model: string; estimate: boolean; breakdown: Record<string, number>; near_full: boolean; note: string }

const MODE_KEY = 'so_mode', MODEL_KEY = 'so_model'
const rd = (k: string) => { try { return localStorage.getItem(k) } catch { return null } }
const wr = (k: string, v: string) => { try { localStorage.setItem(k, v) } catch { /* private mode */ } }
export function readMode(): Mode { const v = rd(MODE_KEY); return v === 'fast' || v === 'deep' ? v : 'auto' }
export const readModel = () => rd(MODEL_KEY) || ''
export const saveMode = (m: Mode) => wr(MODE_KEY, m)
export const saveModel = (m: string) => wr(MODEL_KEY, m)

export function useModels() {
  const { env } = useEnv()
  return useQuery({ queryKey: ['copilot-models', env], queryFn: () => api<Catalog>('/copilot/models'), staleTime: 300_000, enabled: !!env })
}

const fmt = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(n >= 100000 ? 0 : 1)}k` : String(n))

/** Fast / Deep / Auto as a segmented control; hovering a segment says what it does. */
export function ModeSwitch({ value, onChange, picked }: { value: Mode; onChange: (m: Mode) => void; picked?: { mode: string; why?: string } | null }) {
  const cat = useModels().data
  const opts: { v: Mode; label: string }[] = [{ v: 'fast', label: 'Fast' }, { v: 'deep', label: 'Deep' }, { v: 'auto', label: 'Auto' }]
  return (
    <div className="flex items-center gap-1.5 text-[12px] text-ink-2" data-testid="mode-switch" title="Mode: how much work the answer gets">
      <Zap className="h-3.5 w-3.5 text-ink-3" aria-hidden /><span className="sr-only">Mode</span>
      <div role="radiogroup" aria-label="Mode" className="flex rounded-full border border-line bg-sunken p-0.5">
        {opts.map((o) => (
          <button key={o.v} type="button" role="radio" aria-checked={value === o.v} data-testid={`mode-${o.v}`} title={cat?.explain?.[o.v]}
            onClick={() => { onChange(o.v); saveMode(o.v) }}
            className={cn('rounded-full px-2.5 py-0.5 text-[12px] font-semibold transition-colors duration-200 cursor-pointer', value === o.v ? 'bg-[rgb(var(--fill))] text-white' : 'text-ink-2 hover:text-ink')}>{o.label}</button>))}
      </div>
      {value === 'auto' && picked && <span data-testid="auto-picked" className="meta" title={picked.why}>chose {picked.mode}{picked.why ? ` · ${picked.why}` : ''}</span>}
    </div>
  )
}

/** The model list for this environment. Empty choice = the default for the mode. */
export function ModelPicker({ value, onChange, mode }: { value: string; onChange: (id: string) => void; mode: Mode }) {
  const cat = useModels().data
  if (!cat || cat.models.length === 0) return null
  const def = mode === 'deep' ? cat.default_deep : cat.default_fast
  const cur = cat.models.find((m) => m.id === (value || def)) || cat.models[0]
  const valid = !value || cat.models.some((m) => m.id === value)
  return (
    <label className="flex items-center gap-1.5 text-[12px] text-ink-2" data-testid="model-picker" title={`${cur.label}: speed ${cur.speed}/3, intelligence ${cur.intelligence}/3, cost ${cur.cost}/3, ${fmt(cur.context)} token window`}>
      <Cpu className="h-3.5 w-3.5 text-ink-3" aria-hidden /><span className="sr-only">Model</span>
      <select value={valid ? value : ''} onChange={(e) => { onChange(e.target.value); saveModel(e.target.value) }} aria-label="Model"
        className="h-7 max-w-[120px] rounded-full border border-line bg-sunken px-2 text-[12px] font-semibold text-ink cursor-pointer focus-visible:outline-2">
        <option value="">{mode === 'auto' ? 'Auto' : (cat.models.find((m) => m.id === def) || cur).label}</option>
        {cat.models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
      </select>
    </label>
  )
}

/** A ring that fills as the conversation nears the model's context window; hover for the breakdown. */
export function ContextRing({ conversationId, model, refreshKey }: { conversationId: number | null; model: string; refreshKey: number }) {
  const { env } = useEnv()
  const q = useQuery({ queryKey: ['copilot-context', env, conversationId, model, refreshKey], queryFn: () => api<Ctx>(`/copilot/context?${conversationId ? `conversation_id=${conversationId}&` : ''}${model ? `model=${encodeURIComponent(model)}` : ''}`), staleTime: 15_000, enabled: !!env })
  const d = q.data
  if (!d) return null
  const r = 8, c = 2 * Math.PI * r, pct = Math.min(100, d.percent)
  const tone = d.percent >= 90 ? 'stroke-bad' : d.percent >= 80 ? 'stroke-warn' : 'stroke-brand-600'
  const tip = `Context ${d.percent}% full (about ${fmt(d.used)} of ${fmt(d.window)} tokens, an estimate). System ${fmt(d.breakdown.system || 0)} · history ${fmt(d.breakdown.history || 0)} · tool results ${fmt(d.breakdown.tool_results || 0)}.${d.near_full ? ' Start a new chat to continue cleanly.' : ''}`
  return (
    <span data-testid="context-ring" data-percent={d.percent} className="group relative inline-flex items-center gap-1.5 text-[12px] text-ink-2" title={tip} role="meter" aria-label="Context window used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct)}>
      <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden><circle cx="10" cy="10" r={r} fill="none" strokeWidth="3" className="stroke-line-strong" /><circle cx="10" cy="10" r={r} fill="none" strokeWidth="3" strokeLinecap="round" className={cn('transition-[stroke-dashoffset] duration-300', tone)} strokeDasharray={c} strokeDashoffset={c * (1 - pct / 100)} transform="rotate(-90 10 10)" /></svg>
      <span className="tabular">{Math.round(d.percent)}%</span>
      {d.near_full && <span data-testid="context-full" className="rounded-full bg-warn/10 px-2 py-0.5 text-[11px] font-medium text-warn">nearly full</span>}
    </span>
  )
}

type Tok = { connected: boolean; hint?: string; connected_at?: number; verified_at?: number; reason: string | null; expires_estimate_days?: number; expiry_warning?: boolean }
/** Whether your own Claude token is usable, at a glance: green connected, amber expiring soon, grey not connected. */
export function TokenDot() {
  const q = useQuery({ queryKey: ['claude-status'], queryFn: () => api<Tok>('/copilot/claude/status'), staleTime: 60_000 })
  const [, tick] = useState(0)
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 60_000); return () => clearInterval(t) }, [])
  const s = q.data
  if (!s) return null
  const state = !s.connected ? 'none' : s.expiry_warning ? 'warn' : 'ok'
  const added = s.connected_at ? new Date(s.connected_at * 1000).toLocaleDateString() : ''
  const tip = !s.connected ? 'No Claude token connected. Add yours in the Claude card below.'
    : `Your Claude token ${s.hint || ''} · added ${added}${s.expires_estimate_days != null ? ` · about ${Math.max(0, s.expires_estimate_days)} days left (estimate)` : ''}${s.expiry_warning ? '. Renew it soon with claude setup-token.' : ''}`
  return (
    <span data-testid="token-dot" data-state={state} className="inline-flex items-center gap-1.5 text-[12px] text-ink-2" title={tip}>
      <KeyRound className="h-3.5 w-3.5 text-ink-3" aria-hidden />
      <span aria-hidden className={cn('h-2 w-2 rounded-full', state === 'ok' ? 'bg-ok' : state === 'warn' ? 'bg-warn' : 'bg-line-strong')} />
      <span className="sr-only">{tip}</span>
      {state === 'warn' && <span className="text-warn">renew soon</span>}
    </span>
  )
}

/** Hover or focus an answer's footer chip for its token use, time, model and cost. */
export function UsageHover({ e, elapsed }: { e: { used: string; cost_usd?: number; model?: string; tokens?: Record<string, number | null | undefined>; mode?: { mode: string; asked?: string; why?: string } | null; elapsed_sec?: number }; elapsed?: number }) {
  const admin = !!useClaudeBudget().data?.is_admin                        // dollars are shown to administrators only
  if (e.used !== 'claude') return null
  const t = e.tokens || {}
  const rows: [string, string][] = [
    ['Mode', e.mode ? `${e.mode.mode}${e.mode.asked === 'auto' ? ' (auto)' : ''}` : '-'], ['Model', e.model || '-'],
    ['Input tokens', t.input_tokens != null ? fmt(Number(t.input_tokens)) : '-'], ['Output tokens', t.output_tokens != null ? fmt(Number(t.output_tokens)) : '-'],
    ['Cache write', t.cache_creation_input_tokens != null ? fmt(Number(t.cache_creation_input_tokens)) : '-'], ['Cache read', t.cache_read_input_tokens != null ? fmt(Number(t.cache_read_input_tokens)) : '-'],
    ['Total tokens', fmt(['input_tokens', 'output_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens'].reduce((n, k) => n + Number(t[k] || 0), 0))],
    ['Time', `${(elapsed ?? e.elapsed_sec ?? 0).toFixed(1)} s`], ...(admin && e.cost_usd != null ? [['Cost (admin)', `$${Number(e.cost_usd).toFixed(3)}`] as [string, string]] : []),
  ]
  return (
    <span className="group relative inline-block" data-testid="usage-hover">
      <button type="button" aria-label="Token use for this answer" className="rounded-full px-2 py-0.5 text-[11px] text-ink-3 hover:bg-hover hover:text-ink cursor-pointer focus-visible:outline-2">tokens</button>
      <span role="tooltip" className="pointer-events-none absolute bottom-full left-0 z-50 mb-2 w-60 rounded-xl border border-line bg-raised p-3 text-[12px] text-ink opacity-0 shadow-lift transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
        <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1">{rows.map(([k, v]) => <><dt key={k} className="text-ink-3">{k}</dt><dd key={k + v} className="text-right font-medium tabular">{v}</dd></>)}</dl>
      </span>
    </span>
  )
}
