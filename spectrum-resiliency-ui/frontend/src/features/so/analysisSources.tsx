// Insight Agent data sources: the database connection the user analyses (only what an administrator onboarded,
// always read-only) and the user's own Jira token (write-only from the browser: set, test, remove, never shown).
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Database, Gauge, KeyRound, Lock, PlugZap, Unplug } from 'lucide-react'
import { toast } from 'sonner'
import { Button, Input } from '@/components/ui/core'
import { SearchSelect } from '@/components/ui/select'
import { api, store } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { cn } from '@/lib/utils'

/** The short code for a connection, from its config key: SBEDW stays SBEDW, CHARTER_DEDW becomes DEDW, CHARTER_HR_DODS becomes HR_DODS. The full label is kept for the list and tooltips. */
export const shortConnName = (c?: { name?: string; label?: string } | null): string => {
  const key = String(c?.name || '').trim().toUpperCase().replace(/^CHARTER_(?=.)/, '')
  return key || String(c?.label || '').trim().split(/\s+/).slice(0, 2).join(' ')
}
export type DbConnection = { name: string; label: string; default: boolean; schemas: string[]; all_schemas?: boolean; schemas_note?: string | null; privileged_warning?: string | null }
/** What to show for the schemas of a connection: a service account ('*') reads every schema it can see. */
export const schemasLabel = (c?: Pick<DbConnection, 'schemas' | 'all_schemas'> | null, max = 6) => !c ? '' : c.all_schemas ? `All schemas this account can read (${c.schemas.length})` : c.schemas.length > max ? `${c.schemas.slice(0, max).join(', ')} +${c.schemas.length - max}` : c.schemas.join(', ')
type ConnResp = { env: string; items: DbConnection[]; read_only: boolean }
export type JiraStatus = { connected: boolean; hint?: string; account?: string; connected_at?: number; verified_at?: number; demo: boolean; configured: boolean; site: string | null; default_site?: string | null; auth: string | null; allowed_hosts?: string[]; read_only: boolean }

const key = (env: string) => `so_conn_${env || 'DEV'}`
const EVT = 'so-analysis-connection'

/** The connection this user chose for analysis in the current environment (null = the environment's default). */
export function useAnalysisConnection() {
  const { env } = useEnv()
  const q = useQuery({ queryKey: ['so-connections', env], queryFn: () => api<ConnResp>('/so/connections'), staleTime: 5 * 60_000, enabled: !!env })
  const [chosen, setChosen] = useState<string | null>(() => store.get(key(env)))
  useEffect(() => {          // every picker and the chat panel share one choice
    setChosen(store.get(key(env)))
    const on = () => setChosen(store.get(key(env)))
    window.addEventListener(EVT, on)
    return () => window.removeEventListener(EVT, on)
  }, [env])
  const items = q.data?.items || []
  const valid = chosen && items.some((c) => c.name === chosen && !c.default) ? chosen : null   // a stale choice falls back to the default
  const current = items.find((c) => (valid ? c.name === valid : c.default)) || null
  const set = (name: string) => {
    const pick = items.find((c) => c.name === name)
    const v = pick && !pick.default ? name : null
    store.set(key(env), v)
    setChosen(v)
    window.dispatchEvent(new Event(EVT))
  }
  return { items, connection: valid, current, set, loading: q.isLoading }
}

export function ConnectionPicker({ className, compact }: { className?: string; compact?: boolean }) {
  const { items, current, set } = useAnalysisConnection()
  if (items.length < 1) return null
  return (
    <div role="group" aria-label="Database for analysis" className={cn('flex min-w-0 items-center gap-1.5 text-[12px] text-ink-2', className)} title="Only connections an administrator onboarded. Every query is read-only.">
      <Database className="h-3.5 w-3.5 shrink-0 text-ink-3" aria-hidden />
      {!compact && <span className="shrink-0">Database</span>}
      <SearchSelect label="Database connection (read-only)" testId="connection-picker" className="w-56 max-w-full" triggerClassName="h-8 text-[12.5px]" searchFrom={5}
        value={current?.name || ''} onChange={set}
        options={items.map((c) => ({ value: c.name, label: c.label, short: shortConnName(c), hint: c.default ? 'default' : schemasLabel(c) }))} />
      <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-ok/10 px-2 py-0.5 text-[11px] font-semibold text-ok" data-testid="read-only-badge" title="Every query is read-only"><Lock className="h-3 w-3" aria-hidden />{compact ? <span className="sr-only">Read-only</span> : <>Read-only</>}</span>
    </div>
  )
}

export function useJiraStatus() {
  return useQuery({ queryKey: ['jira-status'], queryFn: () => api<JiraStatus>('/jira/status'), staleTime: 60_000 })
}

export function JiraCard() {
  const qc = useQueryClient()
  const st = useJiraStatus()
  const [open, setOpen] = useState(false)
  const [token, setToken] = useState('')
  const [email, setEmail] = useState('')
  const [site, setSite] = useState<string | null>(null)              // null = not edited yet: show the saved / default address
  const [auth, setAuth] = useState<'cloud' | 'server' | null>(null)
  const s = st.data
  const siteVal = site ?? (s && !s.demo ? s.site || s.default_site || '' : '')
  const guessed: 'cloud' | 'server' = /\.atlassian\.net(\/|$|:)/i.test(siteVal.replace(/^https?:\/\//, '')) ? 'cloud' : 'server'
  const mode = auth ?? guessed
  const needsEmail = !!s && !s.demo && mode === 'cloud'
  const save = useMutation({
    mutationFn: () => api<JiraStatus>('/jira/token', { method: 'PUT', body: { token, email: needsEmail ? email : undefined, ...(s?.demo ? {} : { site: siteVal, auth: mode }) } }),
    onSuccess: (d) => { qc.setQueryData(['jira-status'], d); setToken(''); setOpen(false); toast.success('Jira connected', { description: 'Your token is encrypted on the server and used only for your own read-only questions.' }) },
    onError: (e) => { setToken(''); toast.error('Jira refused that token', { description: (e as Error).message }) },
  })
  const test = useMutation({ mutationFn: () => api<{ ok: boolean; account: string }>('/jira/test', { method: 'POST' }),
    onSuccess: (d) => toast.success(`Jira answered as ${d.account || 'you'}`), onError: (e) => toast.error((e as Error).message) })
  const remove = useMutation({ mutationFn: () => api<JiraStatus>('/jira/token', { method: 'DELETE' }),
    onSuccess: (d) => { qc.setQueryData(['jira-status'], d); toast.message('Jira disconnected', { description: 'Your token was deleted from the server.' }) } })
  if (!s) return null
  return (
    <section className="so-panel relative z-40 flex h-full items-center px-4 py-3" data-testid="jira-card" aria-label="Jira connection">
      <div className="flex w-full min-w-0 items-start gap-3">
        <span className="clay-chip grid h-11 w-11 shrink-0 place-items-center text-brand-600"><KeyRound className="h-[18px] w-[18px]" aria-hidden /></span>
        <div className="grid min-w-0 flex-1 gap-1.5">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
            <h2 className="text-[14px] font-semibold text-ink">Jira</h2>
            {s.connected ? <span className="whitespace-nowrap rounded-full bg-ok/10 px-2 py-0.5 text-[11px] font-medium text-ok" data-testid="jira-connected">Connected</span> : <span className="whitespace-nowrap rounded-full bg-sunken px-2 py-0.5 text-[11px] font-medium text-ink-3">Not connected</span>}
            <span className="inline-flex items-center gap-1 rounded-full bg-ok/10 px-2 py-0.5 text-[11px] font-medium text-ok" title="Read-only, with your own token"><Lock className="h-3 w-3" aria-hidden /><span className="sr-only">Read-only</span></span>
            <div className="ml-auto flex shrink-0 items-center gap-1.5">
              {s.connected ? <>
                <Button size="sm" variant="ghost" aria-label="Test the Jira connection" title="Test" icon={<PlugZap className="h-4 w-4" />} loading={test.isPending} onClick={() => test.mutate()} />
                <Button size="sm" variant="ghost" aria-label="Disconnect Jira" title="Disconnect" icon={<Unplug className="h-4 w-4" />} loading={remove.isPending} onClick={() => remove.mutate()} data-testid="jira-disconnect" />
                <Button size="sm" variant="secondary" aria-label="Replace the Jira token" title="Replace token" icon={<KeyRound className="h-4 w-4" />} onClick={() => setOpen((o) => !o)} />
              </> : <Button size="sm" variant="primary" className="shrink-0" onClick={() => setOpen((o) => !o)} data-testid="jira-connect">Connect Jira</Button>}
            </div>
          </div>
          <p className="break-words text-[12px] leading-snug text-ink-3" title={s.connected ? undefined : s.demo ? 'Add a personal token to ask about tickets. In demo any token of 8 or more characters works.' : undefined}>
            {s.connected ? <>As {s.account || 'you'} · token {s.hint} · {s.site}</> : s.demo ? 'Add a personal token to ask about tickets.' : 'Add your Jira address and personal token.'}
          </p>
        </div>
      </div>
      {open && (
        <form className="clay-card absolute left-0 top-full z-40 mt-2 flex min-w-[min(520px,92vw)] flex-wrap items-end gap-2 p-4" onSubmit={(e) => { e.preventDefault(); if (token.trim().length >= 8) save.mutate() }} autoComplete="off">
          {!s.demo && <label className="grid min-w-[260px] flex-1 gap-1 text-[12px] text-ink-2">Jira address
            <Input value={siteVal} onChange={(e) => setSite(e.target.value)} className="h-9" placeholder="https://jira.corp.cox.com or https://yourcompany.atlassian.net" spellCheck={false} data-testid="jira-site" /></label>}
          {!s.demo && <label className="grid gap-1 text-[12px] text-ink-2">Sign-in
            <select value={mode} onChange={(e) => setAuth(e.target.value as 'cloud' | 'server')} className="input h-9 w-[220px]" data-testid="jira-auth">
              <option value="server">Jira Server / Data Center (personal access token)</option>
              <option value="cloud">Atlassian Cloud (email + API token)</option>
            </select></label>}
          {needsEmail && <label className="grid gap-1 text-[12px] text-ink-2">Atlassian email<Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} className="h-9 w-[220px]" required /></label>}
          <label className="grid min-w-[220px] flex-1 gap-1 text-[12px] text-ink-2">{mode === 'server' && !s.demo ? 'Personal access token' : 'API token'}
            <Input type="password" value={token} onChange={(e) => setToken(e.target.value)} className="h-9" autoComplete="new-password" spellCheck={false} data-testid="jira-token" placeholder="Paste your token" /></label>
          <Button type="submit" size="sm" variant="primary" loading={save.isPending} disabled={token.trim().length < 8 || (!s.demo && !siteVal.trim())} data-testid="jira-save">Verify and save</Button>
          <p className="w-full text-[11px] text-ink-3">The token is checked against your Jira, then encrypted on the server. It is never shown again, never shared with other users, and only used for search and issue reads.{!s.demo && s.allowed_hosts?.length ? ` Allowed Jira hosts: ${s.allowed_hosts.join(', ')}.` : ''}</p>
        </form>
      )}
    </section>
  )
}

/** Everyone gets tokens and a percent of their monthly allowance. The dollar fields are sent to administrators only (the server strips them for everyone else). */
export type TokenCounts = { input: number; output: number; cache_write: number; cache_read: number; total: number }
export type ClaudeBudgetResp = {
  month: string; scope: 'user' | 'org'; is_admin?: boolean; can_change: boolean
  budget_usd?: number; default_budget_usd?: number; max_budget_usd?: number; spent_usd?: number; remaining_usd?: number
  tokens?: TokenCounts
  percent: number; warn: boolean; blocked: boolean
  answers: Record<string, { answers: number; cost_usd?: number }>; without_claude_pct: number | null; provider: string; claude_available: boolean; claude_connected?: boolean; claude_reason: string | null; claude_engine?: string; insight_engine?: 'claude' | 'kiro'; kiro_available?: boolean
  /** what the answer settings can do now (Learn, documents, datasets, graded checks); absent on an older server */
  capabilities?: { engine_path?: string; memory_learn?: boolean; documents?: boolean; datasets?: boolean; dashboards?: boolean; critique?: boolean; skills_learn?: boolean; reason?: string | null }
  profile: { model: string; effort: string; max_turns: number; time_sec: number; cache_min: number; auto_escalate: boolean; reserve_usd?: number }
  by_user?: { actor: string; answers: number; claude_answers: number; cost_usd: number; limit_usd: number; has_own_limit: boolean; percent: number; tokens: TokenCounts }[]
}

/** The Insight Agent page reads usage in tokens only: the server sends it no dollar field, for anyone. `view: 'admin'` is the Claude allowance card in
 *  Control Room, where an administrator sets limits in dollars. */
export function useClaudeBudget(view: 'agent' | 'admin' = 'agent') {
  return useQuery({ queryKey: view === 'admin' ? ['copilot-budget', 'admin'] : ['copilot-budget'], queryFn: () => api<ClaudeBudgetResp>('/copilot/budget', view === 'admin' ? { query: { view: 'admin' } } : undefined), staleTime: 30_000 })
}

/** The four token categories on one line, for tooltips. */
export const tokenBreakdown = (t?: Partial<TokenCounts>) => t ? `${fmtTokens(t.input ?? 0)} input · ${fmtTokens(t.output ?? 0)} output · ${fmtTokens(t.cache_write ?? 0)} cache write · ${fmtTokens(t.cache_read ?? 0)} cache read` : ''
/** 1,234 -> 1.2k, 4,200,000 -> 4.2M: tokens are shown instead of money. */
export const fmtTokens = (n: number) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)}B` : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(n >= 1e4 ? 0 : 1)}k` : String(Math.round(n || 0)))

export function ClaudeBudget({ className }: { className?: string }) {
  const b = useClaudeBudget().data
  if (!b || b.insight_engine === 'kiro') return null          // the Insight Agent runs on each person's own Kiro account: there is no Claude budget to show
  const free = b.without_claude_pct
  const tip = `Claude is used only when the evidence engine cannot answer, or when you ask to go deeper. Profile: ${b.profile.model}, effort ${b.profile.effort || 'default'}, at most ${b.profile.max_turns} tool rounds, one pass; identical questions are reused for ${b.profile.cache_min} min. The monthly allowance is ${b.scope === 'org' ? 'shared by the team' : 'per person'}; the percentage is how much of it is used.`
  return (
    <div className={cn('flex min-w-0 flex-wrap items-center gap-2 text-[12px] text-ink-2', className)} data-testid="claude-budget">
      <span className="flex min-w-0 items-center gap-2" title={tip}>
        <Gauge className="h-3.5 w-3.5 shrink-0 text-ink-3" aria-hidden />
        {b.claude_available ? <>
          <span className="shrink-0 tabular font-semibold text-ink" title={`${tokenBreakdown(b.tokens)}. ${Math.round(b.percent)}% of your monthly allowance (priced by token type, so it is not tokens divided by a token limit).`}>{fmtTokens(b.tokens?.total ?? 0)} tokens<span className="font-normal text-ink-3"> · {Math.round(b.percent)}% of your monthly allowance</span></span>
          <span className="h-1.5 w-14 shrink-0 overflow-hidden rounded-full bg-sunken" role="meter" aria-label="Share of your monthly Claude allowance used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(100, b.percent)}>
            <span className={cn('block h-full rounded-full', b.blocked ? 'bg-bad' : b.warn ? 'bg-amber-500' : 'bg-ok')} style={{ width: `${Math.min(100, b.percent)}%` }} /></span>
        </> : b.claude_connected && b.blocked ? <span className="shrink-0 font-semibold text-bad" data-testid="claude-paused" title={b.claude_reason || 'The monthly allowance is used. New runs are paused.'}>Claude paused: allowance used</span>
        : <span className="shrink-0" title="Claude is not in use. The monthly allowance applies when it is.">Claude off</span>}
        {free != null && <span className="sr-only">· {free}% without Claude</span>}
      </span>
    </div>
  )
}

export function EngineBadge({ e }: { e: { used: string; cost_usd?: number; model?: string; ended?: string; estimated?: boolean; tokens?: Record<string, number | null | undefined>; credits?: { used_run?: number; remaining?: number; limit?: number } | null } }) {
  const tk = (e.tokens?.input_tokens || 0) + (e.tokens?.output_tokens || 0) + (e.tokens?.cache_creation_input_tokens || 0) + (e.tokens?.cache_read_input_tokens || 0)
  const kc = e.credits
  const kiroLabel = 'Kiro' + (kc && kc.used_run != null ? ` · ${kc.used_run.toLocaleString(undefined, { maximumFractionDigits: 2 })} credits` : '') + (kc && kc.remaining != null ? ` · ${kc.remaining.toLocaleString(undefined, { maximumFractionDigits: 1 })} left` : '')
  // a run that ended early still shows what it really used; when the CLI never reported usage, say so instead of "0 tokens"
  const how = e.ended === 'error' ? ' · ended in an error' : e.ended === 'stopped' || e.ended === 'cancelled' ? ' · stopped early' : ''
  // Most of a long run is the same context read again from the cache at each step, which counts at a small fraction of fresh input: say so, or the total misleads.
  const cached = e.tokens?.cache_read_input_tokens || 0
  const used = tk || !e.estimated ? `${fmtTokens(tk)} tokens` + (tk && cached / tk >= 0.5 ? ` (${fmtTokens(cached)} re-read from cache)` : '') : 'usage not reported (estimated)'
  const tip = e.used === 'claude' && tk ? `Fresh input ${fmtTokens(e.tokens?.input_tokens || 0)}, output ${fmtTokens(e.tokens?.output_tokens || 0)}, written to cache ${fmtTokens(e.tokens?.cache_creation_input_tokens || 0)}, re-read from cache ${fmtTokens(cached)}. The model reads the whole conversation again at every step; re-read tokens count at a small fraction of fresh ones towards your allowance. A new conversation starts small.` : undefined
  const label = e.used === 'claude' ? `Claude ${e.model || ''} · ${used}${how}` : e.used === 'kiro' ? kiroLabel : e.used === 'reused' ? 'Reused · 0 tokens' : 'Evidence engine · 0 tokens'
  return <span data-testid="engine-badge" title={tip} className={cn('rounded-full px-2 py-0.5 text-[11px] font-semibold', e.used === 'claude' || e.used === 'kiro' ? 'bg-[rgb(var(--ai)/.14)] text-ink' : 'bg-ok/10 text-ok')}>{label}</span>
}


// ---------------------------------------------------------------- Kiro: the person's own Kiro account (device sign-in; the token stays in their private folder on the server)
export type KiroStatus = { insight_engine?: 'claude' | 'kiro'; installed: boolean; demo: boolean; connected: boolean; account: string; connected_at?: number; start_url: string; region: string; reason: string | null; tools: string
  login: { state: 'none' | 'starting' | 'waiting' | 'done' | 'failed' | 'cancelled'; url?: string; code?: string; message?: string } }
export type KiroActivity = { today?: { credits: number; runs: number }; month?: { credits: number; runs: number }; last?: { at: number; credits: number | null } | null }
export type KiroModel = { id: string; label: string; credit_multiplier?: number | null; verified?: boolean }
export type KiroModels = { enabled: boolean; items: KiroModel[]; selected: string; auto: string; verified: boolean; note: string }
/** "Claude Sonnet 4.5 · 1.3x credits (unverified)", or "Auto · cheapest adequate model per question" for Auto. */
export function modelOptionLabel(m: KiroModel, auto = 'auto'): string {
  if (m.id === auto) return 'Auto · cheapest adequate model per question'
  const mult = typeof m.credit_multiplier === 'number' ? ` · ${m.credit_multiplier}x credits` : ''
  return `${m.label || m.id}${mult}${m.verified === false ? ' (unverified)' : ''}`
}
/** The optional model picker (server switch SO_KIRO_MODEL_PICK=1). Renders nothing while the server has it off. */
export function KiroModelPicker() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['kiro-models'], queryFn: () => api<KiroModels>('/copilot/kiro/models'), staleTime: 60_000 })
  const set = useMutation({ mutationFn: (model: string) => api<KiroModels>('/copilot/kiro/model', { method: 'PUT', body: { model } }),
    onSuccess: (d) => qc.setQueryData(['kiro-models'], d), onError: (e) => toast.error('Could not save the model', { description: (e as Error).message }) })
  const d = q.data
  if (!d?.enabled) return null
  return (
    <label className="mt-1 flex items-center gap-1.5 text-[11px] text-ink-3" data-testid="kiro-model-pick" title={d.note}>
      Model
      <select className="min-w-0 max-w-[210px] truncate rounded-md border border-line bg-surface px-1.5 py-0.5 text-[11px] text-ink" aria-label="Kiro model" value={d.selected} disabled={set.isPending}
        onChange={(e) => set.mutate(e.target.value)}>
        {d.items.map((m) => <option key={m.id} value={m.id}>{modelOptionLabel(m, d.auto)}</option>)}
      </select>
      {!d.verified && <span className="shrink-0" data-testid="kiro-model-unverified">list not verified</span>}
    </label>
  )
}
export type KiroCredits = { ok: boolean; reason?: string; used?: number; limit?: number; remaining?: number; percent?: number; resets_on?: string; plan?: string; checked_at?: number; spectrum?: KiroActivity }
const cr1 = (n: number | null | undefined) => (n == null ? '?' : n.toLocaleString(undefined, { maximumFractionDigits: 2 }))
/** The Usage drop-down for the Kiro engine: credits used and left of the maximum, what Spectrum used today and this month, and the run in progress (it moves as each step finishes). */
export function KiroUsage({ busy }: { busy: boolean }) {
  const b = useClaudeBudget().data
  const on = b?.insight_engine === 'kiro'
  const q = useQuery({ queryKey: ['kiro-usage'], queryFn: () => api<KiroCredits>('/copilot/kiro/usage'), enabled: on,
    staleTime: 30_000, refetchInterval: 30_000, refetchOnWindowFocus: true })
  const [since, setSince] = useState<number | null>(null)
  useEffect(() => { setSince(busy ? Date.now() / 1000 - 2 : null) }, [busy])
  const live = useQuery({ queryKey: ['kiro-run', since], queryFn: () => api<{ credits: number; turns: number; known: boolean }>(`/copilot/kiro/usage/run?since=${since}`),
    enabled: on && busy && since != null, refetchInterval: 4000 })
  if (!on) return null
  const d = q.data
  const sp = d?.spectrum
  const pct = Math.min(100, d?.percent ?? 0)
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-ink-2" data-testid="kiro-usage">
      <Gauge className="h-3.5 w-3.5 shrink-0 text-ink-3" aria-hidden />
      {d?.ok && d.limit ? <>
        <span className="shrink-0 tabular font-semibold text-ink" title={`${cr1(d.used)} of ${cr1(d.limit)} credits used this month${d.plan ? ` (${d.plan})` : ''}`}>
          {cr1(d.used)} of {cr1(d.limit)} credits used<span className="font-normal text-ink-3"> · {cr1(d.remaining)} left</span></span>
        <span className="h-1.5 w-20 shrink-0 overflow-hidden rounded-full bg-sunken" role="meter" aria-label="Kiro credits used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct)}>
          <span className={cn('block h-full rounded-full', pct >= 95 ? 'bg-bad' : pct >= 80 ? 'bg-amber-500' : 'bg-ok')} style={{ width: `${pct}%` }} /></span>
        {d.resets_on && <span className="text-ink-3">resets {d.resets_on}</span>}
      </> : <span className="text-ink-3">{q.isPending ? 'Reading your Kiro credits…' : `Kiro credits unavailable${d?.reason ? `: ${d.reason}` : ''}`}</span>}
      {busy && <span className="shrink-0 rounded-full bg-[rgb(var(--ai)/.14)] px-2 py-0.5 font-semibold text-ink" data-testid="kiro-live">
        this question so far: {live.data?.known ? `${cr1(live.data.credits)} credits` : 'working…'}</span>}
      {sp?.today && <span title="Credits used today">today {cr1(sp.today.credits)} · {sp.today.runs} {sp.today.runs === 1 ? 'question' : 'questions'}</span>}
      {sp?.month && <span title="Credits used this month" className="text-ink-3">month {cr1(sp.month.credits)} · {sp.month.runs}</span>}
      {sp?.last && !busy && <span className="text-ink-3" title="The last question's cost">last {sp.last.credits == null ? 'not recorded' : `${cr1(sp.last.credits)} credits`}</span>}
    </div>
  )
}
// ---------------------------------------------------------------- Claude: the person's own Claude Code token
export type ClaudeStatus = { connected: boolean; hint?: string; account?: string; connected_at?: number; verified_at?: number; installed: boolean; demo: boolean; read_only: boolean; how: string; reason: string | null; agent_tools?: boolean; engine?: 'daa' | 'spectrum' }
export function useClaudeStatus() {
  return useQuery({ queryKey: ['claude-status'], queryFn: () => api<ClaudeStatus>('/copilot/claude/status'), staleTime: 60_000 })
}
// The card itself (one card, a Claude | Kiro choice per person, the Kiro sign-in dialog) lives in aiEngine.tsx.
