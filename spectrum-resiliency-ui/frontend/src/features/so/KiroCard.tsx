// The Analyst's AI provider choice (Claude or Kiro) and the Kiro connection: the person's own Kiro API key (write-only, encrypted on the server,
// never shown again), the model picker (Auto by default) and the Auto routing table. Sits beside the Claude card.
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { KeyRound, Lock, PlugZap, RefreshCw, Route, Unplug, Waypoints } from 'lucide-react'
import { toast } from 'sonner'
import { Button, Input } from '@/components/ui/core'
import { api } from '@/lib/api'
import { cn } from '@/lib/utils'
import { modelOptionLabel, routingLines, type KiroModel } from './kiroUtil'

type Models = { items: KiroModel[]; source: 'kiro-cli' | 'config'; selected: string; auto: string; note: string }
type KiroStatus = { connected: boolean; hint?: string; installed: boolean; demo: boolean; agent_tools: boolean; provider: 'claude' | 'kiro'; model: string; usage_unit: string; how: string; reason: string | null; models: Models }
type Provider = { provider: 'claude' | 'kiro'; effective: 'claude' | 'kiro'; claude_connected: boolean; kiro_connected: boolean; kiro_installed: boolean }
type Routing = { intent_tier: Record<string, string>; tiers: Record<string, { label?: string }>; long_input_chars: number; editable_in: string }
type Usage = { unit: string; total: number; runs: number; unreported_runs: number; note: string }

export function useAiProvider() {
  return useQuery({ queryKey: ['ai-provider'], queryFn: () => api<Provider>('/copilot/ai-provider'), staleTime: 60_000 })
}

export function KiroCard() {
  const qc = useQueryClient()
  const st = useQuery({ queryKey: ['kiro-status'], queryFn: () => api<KiroStatus>('/copilot/kiro/status'), staleTime: 60_000 })
  const prov = useAiProvider()
  const [open, setOpen] = useState(false)
  const [key, setKey] = useState('')
  const s = st.data
  const refresh = (d?: KiroStatus) => { if (d) qc.setQueryData(['kiro-status'], d); void qc.invalidateQueries({ queryKey: ['ai-provider'] }); void qc.invalidateQueries({ queryKey: ['copilot-budget'] }) }
  const routing = useQuery({ queryKey: ['kiro-routing'], queryFn: () => api<Routing>('/copilot/kiro/routing'), staleTime: 300_000, enabled: !!s?.connected })
  const usage = useQuery({ queryKey: ['kiro-usage'], queryFn: () => api<Usage>('/copilot/kiro/usage'), staleTime: 30_000, enabled: !!s?.connected })
  const save = useMutation({
    mutationFn: () => api<KiroStatus>('/copilot/kiro/token', { method: 'PUT', body: { token: key } }),
    onSuccess: (d) => { refresh(d); setKey(''); setOpen(false); toast.success('Kiro connected', { description: 'Your key is encrypted on the server. Switch the provider to Kiro to use it.' }) },
    onError: (e) => { setKey(''); toast.error('Kiro refused that key', { description: (e as Error).message }) },
  })
  const test = useMutation({ mutationFn: () => api<{ ok: boolean; model: string; usage?: { unit: string; amount: number | null } }>('/copilot/kiro/test', { method: 'POST' }),
    onSuccess: (d) => { toast.success('Kiro answered as you', { description: d.usage?.amount != null ? `${d.usage.amount} ${d.usage.unit} on ${d.model}` : `Model ${d.model}. Kiro did not report usage for this call.` }); void qc.invalidateQueries({ queryKey: ['kiro-usage'] }) },
    onError: (e) => toast.error((e as Error).message) })
  const remove = useMutation({ mutationFn: () => api<KiroStatus>('/copilot/kiro/token', { method: 'DELETE' }),
    onSuccess: (d) => { refresh(d); toast.message('Kiro disconnected', { description: 'Your key was deleted from the server. The Analyst uses Claude again.' }) } })
  const choose = useMutation({ mutationFn: (provider: 'claude' | 'kiro') => api<Provider>('/copilot/ai-provider', { method: 'PUT', body: { provider } }),
    onSuccess: (d) => { qc.setQueryData(['ai-provider'], d); void qc.invalidateQueries({ queryKey: ['kiro-status'] }); void qc.invalidateQueries({ queryKey: ['copilot-budget'] }) },
    onError: (e) => toast.error((e as Error).message) })
  const model = useMutation({ mutationFn: (m: string) => api<Models>('/copilot/kiro/model', { method: 'PUT', body: { model: m } }),
    onSuccess: (d) => { if (s) qc.setQueryData(['kiro-status'], { ...s, model: d.selected, models: d }) }, onError: (e) => toast.error((e as Error).message) })
  const reload = useMutation({ mutationFn: () => api<Models>('/copilot/kiro/models/refresh', { method: 'POST' }),
    onSuccess: (d) => { if (s) qc.setQueryData(['kiro-status'], { ...s, models: d }); toast.success('Model list refreshed from Kiro') }, onError: (e) => toast.error((e as Error).message) })
  if (!s || s.demo) return null
  const using = prov.data?.effective === 'kiro'
  const note = s.connected ? `Key ${s.hint || ''} · ${using ? 'answers as you, in Kiro credits' : 'connected, not in use'}`
    : !s.installed ? 'The Kiro CLI is not installed on this server yet.' : 'Add your own Kiro API key. Your Kiro plan pays, in credits.'
  const rt = routing.data
  const tip = rt ? `Auto picks the cheapest adequate model per question: ${routingLines(rt).join('; ')}. Inputs over ${rt.long_input_chars.toLocaleString()} characters use the large-context model. Edit ${rt.editable_in}.` : 'Auto picks the cheapest adequate model per question.'
  return (
    <section className="so-panel relative z-40 flex h-full items-center px-4 py-3" data-testid="kiro-card" aria-label="AI provider and Kiro connection">
      <div className="flex w-full min-w-0 items-center gap-3">
        <span className="clay-chip grid h-11 w-11 shrink-0 place-items-center text-brand-600"><Waypoints className="h-[18px] w-[18px]" aria-hidden /></span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[14px] font-semibold text-ink">
            <span id="ai-provider-label">AI provider</span>
            <div role="radiogroup" aria-labelledby="ai-provider-label" className="inline-flex overflow-hidden rounded-full border border-line text-[12px] font-medium" data-testid="provider-toggle">
              {(['claude', 'kiro'] as const).map((p) => {
                const on = (prov.data?.effective ?? 'claude') === p
                const blocked = p === 'kiro' && !s.connected
                return <button key={p} type="button" role="radio" aria-checked={on} disabled={blocked || choose.isPending} title={blocked ? 'Connect your Kiro key first' : undefined} data-testid={`provider-${p}`}
                  className={cn('cursor-pointer px-3 py-1 transition-colors disabled:cursor-not-allowed disabled:opacity-50', on ? 'bg-brand-600 text-white' : 'bg-transparent text-ink-2 hover:text-ink')}
                  onClick={() => { if (!on) choose.mutate(p) }}>{p === 'claude' ? 'Claude' : 'Kiro'}</button>
              })}
            </div>
            {s.connected ? <span className="rounded-full bg-ok/10 px-2 py-0.5 text-[11px] font-medium text-ok" data-testid="kiro-connected">Kiro connected</span> : <span className="rounded-full bg-sunken px-2 py-0.5 text-[11px] font-medium text-ink-3">Kiro not connected</span>}
            <span className="inline-flex items-center gap-1 rounded-full bg-ok/10 px-2 py-0.5 text-[11px] font-medium text-ok" title={s.agent_tools ? 'Read-only Spectrum tools only' : 'No tools: reasons over the gathered evidence only'}><Lock className="h-3 w-3" aria-hidden /><span className="sr-only">Read-only</span></span>
          </div>
          <p className="truncate text-[12px] text-ink-3" title={note}>{note}{usage.data && usage.data.runs > 0 ? ` · this month ${usage.data.total} ${usage.data.unit}${usage.data.unreported_runs ? ` (+${usage.data.unreported_runs} runs not reported)` : ''}` : ''}</p>
        </div>
        {s.connected ? <div className="flex shrink-0 items-center gap-1.5">
          <label className="flex items-center gap-1 text-[12px] text-ink-2" title={tip}><Route className="h-3.5 w-3.5 text-ink-3" aria-hidden /><span className="sr-only">Kiro model</span>
            <select value={s.models.selected} onChange={(e) => model.mutate(e.target.value)} className="h-8 max-w-[210px] rounded-md border border-line bg-surface px-2 text-[12px] text-ink" aria-label="Kiro model" data-testid="kiro-model">
              {s.models.items.map((m) => <option key={m.id} value={m.id}>{modelOptionLabel(m, s.models.auto)}</option>)}
            </select></label>
          <Button size="sm" variant="ghost" aria-label="Refresh the Kiro model list" title={s.models.note} icon={<RefreshCw className="h-4 w-4" />} loading={reload.isPending} onClick={() => reload.mutate()} />
          <Button size="sm" variant="ghost" aria-label="Test the Kiro connection" title="Test (one tiny question, uses a little of your credits)" icon={<PlugZap className="h-4 w-4" />} loading={test.isPending} onClick={() => test.mutate()} />
          <Button size="sm" variant="ghost" aria-label="Disconnect Kiro" title="Disconnect" icon={<Unplug className="h-4 w-4" />} loading={remove.isPending} onClick={() => remove.mutate()} data-testid="kiro-disconnect" />
          <Button size="sm" variant="secondary" aria-label="Replace the Kiro key" title="Replace key" icon={<KeyRound className="h-4 w-4" />} onClick={() => setOpen((o) => !o)} />
        </div> : s.installed && <Button size="sm" variant="primary" className="shrink-0" onClick={() => setOpen((o) => !o)} data-testid="kiro-connect">Connect Kiro</Button>}
      </div>
      {open && (
        <form className="clay-card absolute right-0 top-full z-40 mt-2 flex min-w-[min(520px,92vw)] flex-wrap items-end gap-2 p-4" onSubmit={(e) => { e.preventDefault(); if (key.trim().length >= 20) save.mutate() }} autoComplete="off">
          <p className="w-full text-[12px] text-ink-2">In the Kiro web portal, open Settings, API Keys, create a key and paste it here (it usually starts with <code className="font-mono text-[11.5px]">ksk_</code>). Your Kiro administrator must have allowed API keys, and your plan must include them.</p>
          <label className="grid min-w-[280px] flex-1 gap-1 text-[12px] text-ink-2">Kiro API key
            <Input type="password" value={key} onChange={(e) => setKey(e.target.value)} className="h-9" autoComplete="new-password" spellCheck={false} data-testid="kiro-key" placeholder="ksk_…" /></label>
          <Button type="submit" size="sm" variant="primary" loading={save.isPending} disabled={key.trim().length < 20} data-testid="kiro-save">Verify and save</Button>
          <p className="w-full text-[11px] text-ink-3">The key is checked by listing your Kiro models, then encrypted on the server. It is never shown again and never shared with other users. {s.agent_tools ? 'Kiro only gets Spectrum\'s read-only tools: every query is SELECT-only, row-capped, time-limited and logged as you.' : 'Kiro gets no tools: it reasons only over the evidence Spectrum has already gathered.'} Usage is shown in Kiro credits, not dollars.</p>
        </form>
      )}
    </section>
  )
}
