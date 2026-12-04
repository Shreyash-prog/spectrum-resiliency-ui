/* eslint-disable @typescript-eslint/no-explicit-any */
// Audit log: usage analytics (activity-based, not sign-in based) + a detailed,
// filterable audit trail. Admins get the tabbed view; other roles keep the
// plain list of Studio config changes (GET /audit).
import { Fragment, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import '@/lib/chartMotion'
import {
  Activity, AlertTriangle, CalendarDays, CheckCircle2, ChevronDown, ChevronRight, Clock, Info, Lightbulb, MousePointerClick,
  PencilLine, Users as UsersIcon, XCircle, Zap,
} from 'lucide-react'
import { toast } from 'sonner'
import { api, apiBlob } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { envTone, useEnv } from '@/lib/env'
import { downloadCsv, downloadReport, slug } from '@/lib/report'
import { DownloadMenu } from '@/components/ui/download-menu'
import { DailyUse, PersonDayDrawer } from './DailyUse'
import { auditTrailReport, personReport, personRequestsCsv, usageReport } from './usageReport'
import { cn, downloadBlob, fmtDate, fmtNum, timeAgo } from '@/lib/utils'
import { Badge, Button, Card, CardHeader, EmptyState, Input, Segmented, Skeleton, Tabs } from '@/components/ui/core'
import { JsonDiff, Stat } from '@/components/ui/extras'
import { Drawer } from '@/components/ui/overlay'
import { MultiSelect } from '@/components/ui/select'
import { DataTable, Pagination, type Column } from '@/components/ui/table'
import { PageHeader } from '@/components/layout/Shell'
import { diffPaths } from '@/lib/paths'
import { ChartFrame } from '@/components/charts/ChartFrame'
import { specFromRows } from '@/lib/chartSpec'

const TZ = -new Date().getTimezoneOffset()
const todayLocal = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` }
type Win = '7' | '30' | '90'

// ------------------------------------------------------------------ small helpers

const fmtMin = (m?: number | null) => {
  if (!m) return '0m'
  const h = Math.floor(m / 60)
  return h ? `${h}h ${String(Math.round(m % 60)).padStart(2, '0')}m` : `${Math.round(m)}m`
}

const PRESENCE: Record<string, { label: string; tone: 'ok' | 'brand' | 'neutral' | 'warn'; dot: string }> = {
  now: { label: 'Active now', tone: 'ok', dot: 'bg-ok' },
  today: { label: 'Active today', tone: 'brand', dot: 'bg-brand-500' },
  week: { label: 'This week', tone: 'neutral', dot: 'bg-ink-3' },
  idle: { label: 'Idle 7d+', tone: 'warn', dot: 'bg-warn' },
  never: { label: 'Never used', tone: 'neutral', dot: 'bg-line-strong' },
}

function PresenceBadge({ p }: { p: string }) {
  const t = PRESENCE[p] || PRESENCE.never
  return <Badge tone={t.tone} dot>{t.label}</Badge>
}

const CATEGORY_TONE: Record<string, 'brand' | 'info' | 'ok' | 'bad' | 'navy' | 'warn' | 'neutral'> = {
  'Config change': 'brand', 'Bulk operation': 'info', 'Sign-in': 'ok', 'Failed sign-in': 'bad',
  'Failed request': 'bad', 'User admin': 'navy', Registry: 'warn', Scan: 'neutral', Account: 'neutral',
}

function Delta({ pct, invert }: { pct?: number | null; invert?: boolean }) {
  if (pct == null) return null
  const up = pct > 0
  const good = invert ? !up : up
  if (Math.abs(pct) < 1) return <span className="text-ink-3">no change</span>
  return <span className={cn('font-semibold', good ? 'text-ok' : 'text-warn')}>{up ? '+' : ''}{pct.toFixed(0)}% vs previous</span>
}

const SEV: Record<string, { box: string; icon: ReactNode; label: string }> = {
  critical: { box: 'border-bad/30 bg-bad/5', icon: <XCircle className="h-4 w-4 text-bad" />, label: 'Needs attention' },
  warning: { box: 'border-warn/30 bg-warn/5', icon: <AlertTriangle className="h-4 w-4 text-warn" />, label: 'Worth a look' },
  healthy: { box: 'border-ok/30 bg-ok/5', icon: <CheckCircle2 className="h-4 w-4 text-ok" />, label: 'Healthy' },
  info: { box: 'border-info/30 bg-info/5', icon: <Info className="h-4 w-4 text-info" />, label: 'Note' },
}

function InsightCard({ i }: { i: { severity: string; title: string; body: string } }) {
  const s = SEV[i.severity] || SEV.info
  return (
    <div className={cn('rounded-xl border px-3.5 py-2.5', s.box)}>
      <div className="flex items-start gap-2">
        <span className="mt-0.5 shrink-0" aria-label={s.label}>{s.icon}</span>
        <div className="min-w-0">
          <div className="text-[13px] font-bold text-ink">{i.title}</div>
          <div className="mt-0.5 text-[12.5px] text-ink-2">{i.body}</div>
        </div>
      </div>
    </div>
  )
}

function ChartTip({ active, payload, label, fmt }: { active?: boolean; payload?: any[]; label?: string; fmt?: (v: number) => string }) {
  if (!active || !payload?.length) return null
  return (
    <div className="rounded-xl border border-line bg-raised px-3 py-2 text-[12.5px] shadow-lift">
      <div className="mb-1 font-semibold text-ink">{label}</div>
      {payload.map((p) => (
        <div key={p.dataKey} className="flex items-center gap-2 text-ink-2">
          <span className="h-2 w-2 rounded-full" style={{ background: p.color || p.fill }} />
          <span>{p.name}</span><span className="ml-auto pl-4 font-semibold tabular text-ink">{fmt ? fmt(p.value) : Number(p.value).toLocaleString()}</span>
        </div>
      ))}
    </div>
  )
}

const axis = { stroke: 'rgb(var(--ink-3))', fontSize: 12, tickLine: false, axisLine: false } as const
const shortDay = (d: string) => new Date(`${d}T00:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })

// ------------------------------------------------------------------ page

export function AuditLogPage() {
  const { user } = useAuth()
  if (user?.role !== 'ADMIN') return <ConfigChangeLog />
  return <UsageAndAudit />
}

type Tab = 'overview' | 'daily' | 'people' | 'trail'

function UsageAndAudit() {
  const [sp, setSp] = useSearchParams()
  const tab = (['overview', 'daily', 'people', 'trail'].includes(sp.get('tab') || '') ? sp.get('tab') : 'overview') as Tab
  const setTab = (t: Tab) => { const n = new URLSearchParams(sp); n.set('tab', t); setSp(n, { replace: true }) }
  const [win, setWin] = useState<Win>('30')
  const [person, setPerson] = useState<string | null>(null)
  const [personDay, setPersonDay] = useState<{ email: string; date: string } | null>(null)
  const [detail, setDetail] = useState<any>(null)
  const [trailPreset, setTrailPreset] = useState<Partial<TrailFilters> | null>(null)
  const goTrail = (f: Partial<TrailFilters>) => { setTrailPreset(f); setTab('trail') }
  const { user } = useAuth()
  const env = useEnv().env
  return (
    <div>
      <PageHeader title="Audit log" description="Who uses the Studio, and what they change."
        actions={tab === 'overview' || tab === 'people' ? <div className="flex flex-wrap items-center gap-2"><Segmented ariaLabel="Time window" value={win} onChange={setWin} options={[{ value: '7', label: '7 days' }, { value: '30', label: '30 days' }, { value: '90', label: '90 days' }]} />
          <DownloadMenu label="Download report" testId="usage-download" items={[
            { kind: 'report', label: 'Usage report', hint: 'KPIs, insights, daily activity, heatmap, features, environments and people', run: async () => {
              const [o, u] = await Promise.all([api<any>('/usage/overview', { query: { days: win, tz: TZ } }), api<any>('/usage/users', { query: { days: win, tz: TZ } })])
              downloadReport(usageReport(o, u.users || [], win, env, user?.email), `usage_${win}d`)
            } },
            { kind: 'csv', label: 'People as CSV', hint: 'Last seen, active time, sessions, changes, error rate', run: async () => {
              const u = await api<any>('/usage/users', { query: { days: win, tz: TZ } })
              const cols = ['email', 'name', 'role', 'presence', 'last_seen', 'last_feature', 'active_minutes_7d', 'active_minutes_30d', 'sessions_30d', 'requests_30d', 'writes_30d', 'failures_30d', 'error_rate', 'top_feature', 'days_active_30d']
              downloadCsv(`usage_people_${win}d`, cols, (u.users || []).map((x: any) => cols.map((c) => x[c])))
            } },
            { kind: 'csv', label: 'Daily activity as CSV', run: async () => {
              const o = await api<any>('/usage/overview', { query: { days: win, tz: TZ } })
              const cols = ['date', 'users', 'active_minutes', 'sessions', 'requests', 'writes', 'failures']
              downloadCsv(`usage_daily_${win}d`, cols, (o.daily || []).map((x: any) => cols.map((c) => x[c])))
            } },
          ]} /></div> : undefined} />
      <Card className="mb-5">
        <Tabs value={tab} onChange={setTab} tabs={[{ value: 'overview', label: 'Overview' }, { value: 'daily', label: 'Daily use' }, { value: 'people', label: 'People' }, { value: 'trail', label: 'Audit trail' }]} />
      </Card>
      {tab === 'overview' && <Overview days={win} onPerson={setPerson} onEntry={setDetail} goTrail={goTrail} />}
      {tab === 'daily' && <DailyUse onPersonDay={(email, date) => setPersonDay({ email, date })} />}
      {tab === 'people' && <People days={win} onPerson={setPerson} />}
      {tab === 'trail' && <AuditTrail preset={trailPreset} onPerson={setPerson} />}
      <PersonDrawer email={person} days={win} onClose={() => setPerson(null)} onEntry={setDetail} onDay={(email) => { setPerson(null); setPersonDay({ email, date: todayLocal() }) }} />
      <PersonDayDrawer email={personDay?.email || null} date={personDay?.date || todayLocal()} onClose={() => setPersonDay(null)} onDate={(date) => setPersonDay((p) => (p ? { ...p, date } : p))} />
      <EntryDrawer entry={detail} onClose={() => setDetail(null)} />
    </div>
  )
}

// ================================================================== Overview

function Overview({ days, onPerson, onEntry, goTrail }: { days: Win; onPerson: (e: string) => void; onEntry: (e: any) => void; goTrail: (f: Partial<TrailFilters>) => void }) {
  const q = useQuery({ queryKey: ['usage-overview', days], queryFn: () => api<any>('/usage/overview', { query: { days, tz: TZ } }), placeholderData: keepPreviousData })
  const active = useQuery({ queryKey: ['usage-active'], queryFn: () => api<any>('/usage/active', { query: { tz: TZ } }) })
  const recent = useQuery({ queryKey: ['usage-recent-changes'], queryFn: () => api<any>('/usage/audit', { query: { category: 'Config change,Bulk operation', page_size: 6, tz: TZ } }) })
  const [metric, setMetric] = useState<'users' | 'active_minutes' | 'writes'>('users')
  if (q.error) return <Card><EmptyState icon={<XCircle />} title="Usage analytics unavailable" body={(q.error as Error).message} /></Card>
  if (!q.data) return <div className="space-y-5"><div className="grid grid-cols-2 gap-4 lg:grid-cols-3 xl:grid-cols-6">{Array.from({ length: 6 }, (_, i) => <Skeleton key={i} className="h-32" />)}</div><Skeleton className="h-72 w-full" /></div>
  const o = q.data
  const k = o.kpis
  const fr = k.failure_rate.value
  const metricLabel = { users: 'People active', active_minutes: 'Active time', writes: 'Writes' }[metric]
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
        <Stat label="Active now" value={k.active_now.value} tone={k.active_now.value ? 'ok' : 'brand'} icon={<Zap className="h-4 w-4" />}
          hint={<>Made a request in the last {o.definitions.active_now_minutes} minutes{k.active_now.users.length ? <>: <b className="text-ink-2">{k.active_now.users.map((u: string) => u.split('@')[0]).join(', ')}</b></> : ''}</>} />
        <Stat label="Active today" value={k.active_today.value} icon={<Activity className="h-4 w-4" />} hint="Did something in the Studio since midnight (your time)" />
        <Stat label="Weekly active people" value={<>{k.weekly_active.value}{k.weekly_active.of ? <span className="text-[15px] font-semibold text-ink-3"> / {k.weekly_active.of}</span> : null}</>} icon={<UsersIcon className="h-4 w-4" />}
          hint={k.weekly_active.of ? `${Math.round((100 * k.weekly_active.value) / k.weekly_active.of)}% of active accounts used it in the last 7 days` : 'Used it in the last 7 days'} />
        <Stat label="Active hours" value={fmtNum(k.active_hours.value)} icon={<Clock className="h-4 w-4" />}
          hint={<><Delta pct={k.active_hours.change_pct} /><div>{k.active_hours.sessions} sessions, {k.active_hours.avg_session_minutes} min on average. A session ends after {o.definitions.session_gap_minutes} idle minutes.</div></>} />
        <Stat label="Writes" value={fmtNum(k.writes.value)} icon={<PencilLine className="h-4 w-4" />}
          hint={<><Delta pct={k.writes.change_pct} /><div>Requests that changed something ({fmtNum(k.writes.config_rows_changed)} config rows), against {fmtNum(k.writes.reads)} reads.</div></>} />
        <Stat label="Failure rate" value={`${fr}%`} tone={fr >= 10 ? 'bad' : fr >= 5 ? 'warn' : 'ok'} icon={fr >= 5 ? <AlertTriangle className="h-4 w-4" /> : <CheckCircle2 className="h-4 w-4" />}
          hint={<><Delta pct={k.failure_rate.prev ? ((fr - k.failure_rate.prev) / k.failure_rate.prev) * 100 : null} invert /><div>{fmtNum(k.failure_rate.failures)} of {fmtNum(k.failure_rate.requests)} requests failed; {k.failure_rate.failed_sign_ins} failed sign-ins.</div></>} />
      </div>

      <div className="grid gap-5 xl:grid-cols-[1.4fr_1fr]">
        <Card>
          <CardHeader icon={<Lightbulb className="h-4 w-4" />} title="What the numbers say" description={`Last ${days} days compared with the ${days} days before`} />
          <div className="grid gap-2.5 px-5 pb-5 md:grid-cols-2">{o.insights.map((i: any) => <InsightCard key={i.title} i={i} />)}</div>
        </Card>
        <Card>
          <CardHeader icon={<Zap className="h-4 w-4" />} title="Who is active" description="Refreshes every 30 seconds" />
          <div className="px-5 pb-5">
            {!active.data ? <Skeleton className="h-24 w-full" /> : !active.data.today.length ? <p className="text-[13px] text-ink-3">Nobody has used the Studio today.</p> : (
              <ul className="divide-y divide-line">
                {active.data.today.map((r: any) => {
                  const isNow = active.data.now.some((n: any) => n.email === r.email)
                  return (
                    <li key={r.email}>
                      <button onClick={() => onPerson(r.email)} className="flex w-full cursor-pointer items-center gap-3 py-2 text-left hover:bg-sunken/50">
                        <span className={cn('h-2.5 w-2.5 shrink-0 rounded-full', isNow ? 'bg-ok' : 'bg-brand-500')} aria-hidden />
                        <span className="min-w-0 flex-1"><span className="block truncate text-[13.5px] font-semibold">{r.name}</span>
                          <span className="block truncate text-[12px] text-ink-3">{isNow ? 'Active now' : `Last seen ${timeAgo(r.last_seen)}`} · {r.feature || 'Studio'}</span></span>
                        {r.env && <span className={cn('chip ring-1 ring-inset', envTone(r.env).chip)}>{r.env}</span>}
                        <span className="w-16 text-right text-[12px] tabular text-ink-2">{fmtMin(r.minutes_today)}<span className="block text-[12px] text-ink-3">today</span></span>
                      </button>
                    </li>
                  )
                })}
              </ul>
            )}
          </div>
        </Card>
      </div>

      <div className="grid gap-5 xl:grid-cols-2">
        <Card>
          <CardHeader title="When people work" description={o.heatmap.peak ? `Active minutes by weekday and hour (your time). Busiest: ${o.heatmap.peak.day} ${String(o.heatmap.peak.hour).padStart(2, '0')}:00.` : 'Active minutes by weekday and hour (your time)'} />
          <Heatmap days={o.heatmap.days} matrix={o.heatmap.matrix} />
        </Card>
        <Card>
          <CardHeader title="Daily trend" description={metric === 'users' ? 'Distinct people who did something each day' : metric === 'active_minutes' ? 'Hours spent in working sessions each day' : 'Requests that changed something each day'}
            action={<Segmented size="sm" ariaLabel="Daily metric" value={metric} onChange={setMetric} options={[{ value: 'users', label: 'People' }, { value: 'active_minutes', label: 'Hours' }, { value: 'writes', label: 'Writes' }]} />} />
          <ChartFrame title="Daily trend" spec={specFromRows('Daily trend', o.daily.map((d: any) => ({ day: shortDay(d.date), v: metric === 'active_minutes' ? Math.round((d.active_minutes / 60) * 10) / 10 : d[metric] })), 'day', [{ key: 'v', name: metricLabel }], 'bar')}>
          <div className="h-[250px] px-2 pb-4">
            <ResponsiveContainer>
              <BarChart data={o.daily.map((d: any) => ({ ...d, day: shortDay(d.date), active_minutes: Math.round((d.active_minutes / 60) * 10) / 10 }))} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="rgb(var(--line))" vertical={false} />
                <XAxis dataKey="day" {...axis} minTickGap={20} />
                <YAxis {...axis} width={40} allowDecimals={metric === 'active_minutes'} />
                <Tooltip content={<ChartTip fmt={(v) => (metric === 'active_minutes' ? `${v} h` : v.toLocaleString())} />} cursor={{ fill: 'rgb(var(--sunken))' }} />
                <Bar dataKey={metric} name={metricLabel} fill="rgb(var(--brand-500))" radius={[4, 4, 0, 0]} maxBarSize={18} />
              </BarChart>
            </ResponsiveContainer>
          </div>
          </ChartFrame>
        </Card>
      </div>

      <div className="grid gap-5 xl:grid-cols-[1.3fr_1fr]">
        <Card>
          <CardHeader icon={<MousePointerClick className="h-4 w-4" />} title="Feature usage" description="Share of active time per area of the Studio; writes and failures alongside" />
          <div className="space-y-3 px-5 pb-5">
            {o.features.map((f: any) => (
              <div key={f.feature}>
                <div className="flex flex-wrap items-baseline justify-between gap-x-3 text-[12.5px]">
                  <span className="font-semibold text-ink">{f.feature}</span>
                  <span className="tabular text-ink-3">{f.share}% · {fmtMin(f.active_minutes)} · {f.users} {f.users === 1 ? 'person' : 'people'} · {fmtNum(f.writes)} writes{f.failures ? <> · <span className={cn(f.failures / Math.max(1, f.requests) >= 0.05 ? 'font-semibold text-bad' : 'text-ink-3')}>{f.failures} failed</span></> : null}</span>
                </div>
                <div className="mt-1 h-2 overflow-hidden rounded-full bg-sunken"><div className="h-full rounded-full bg-brand-500" style={{ width: `${Math.max(1, f.share)}%` }} /></div>
              </div>
            ))}
            {!o.features.length && <p className="text-[13px] text-ink-3">No activity in this window.</p>}
          </div>
        </Card>
        <Card>
          <CardHeader title="Environments" description="Where the work happens. PROD writes are listed in the Audit trail." />
          <div className="px-5 pb-5">
            {o.envs.length ? (<>
              <div className="flex h-3 gap-[2px] overflow-hidden rounded-full" role="img" aria-label={o.envs.map((e: any) => `${e.env} ${e.share}%`).join(', ')}>
                {o.envs.map((e: any) => <div key={e.env} className={cn('h-full', envTone(e.env).dot)} style={{ width: `${e.share}%` }} title={`${e.env}: ${e.share}%`} />)}
              </div>
              <table className="mt-4 w-full text-[13px]">
                <thead><tr className="text-left text-[12px] text-ink-3"><th className="pb-1.5 font-semibold">Environment</th><th className="pb-1.5 text-right font-semibold">Time</th><th className="pb-1.5 text-right font-semibold">People</th><th className="pb-1.5 text-right font-semibold">Writes</th><th className="pb-1.5 text-right font-semibold">Failed</th></tr></thead>
                <tbody>{o.envs.map((e: any) => (
                  <tr key={e.env} className="border-t border-line">
                    <td className="py-2"><span className="inline-flex items-center gap-2"><span className={cn('h-2.5 w-2.5 rounded-full', envTone(e.env).dot)} aria-hidden /><b>{e.env}</b><span className="text-ink-3">{e.share}%</span></span></td>
                    <td className="py-2 text-right tabular">{fmtMin(e.active_minutes)}</td>
                    <td className="py-2 text-right tabular">{e.users}</td>
                    <td className="py-2 text-right tabular">{e.writes ? <button className="link cursor-pointer" onClick={() => goTrail({ envs: [e.env] })}>{fmtNum(e.writes)}</button> : 0}</td>
                    <td className={cn('py-2 text-right tabular', e.failures && 'text-bad')}>{fmtNum(e.failures)}</td>
                  </tr>
                ))}</tbody>
              </table>
            </>) : <p className="text-[13px] text-ink-3">No activity in this window.</p>}
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader title="Latest config changes" description="Click a row to see exactly what changed" action={<Button size="sm" onClick={() => goTrail({})}>Open audit trail</Button>} />
        {!recent.data ? <div className="p-4"><Skeleton className="h-40 w-full" /></div> : (
          <div className="overflow-x-auto scroll-thin">
            <table className="w-full border-collapse text-left" aria-label="Entries">
              <thead><tr className="border-b border-line bg-sunken/60 text-[12px] text-ink-3"><th className="px-4 py-2.5 font-semibold">When</th><th className="px-3 py-2.5 font-semibold">Who</th><th className="px-3 py-2.5 font-semibold">What</th><th className="px-3 py-2.5 font-semibold">Config</th><th className="px-3 py-2.5 font-semibold">Env</th></tr></thead>
              <tbody>{recent.data.items.map((e: any) => (
                <tr key={e.id} onClick={() => onEntry(e)} className="cursor-pointer border-b border-line last:border-0 hover:bg-sunken/50">
                  <td className="whitespace-nowrap px-4 py-2.5 text-[12.5px]">{fmtDate(e.ts)}</td>
                  <td className="px-3 py-2.5 text-[13px]">{e.user}</td>
                  <td className="px-3 py-2.5"><Badge tone={CATEGORY_TONE[e.category] || 'neutral'}>{e.label}</Badge></td>
                  <td className="px-3 py-2.5"><span className="mono line-clamp-1">{e.target?.mapping_nm || e.target_text || '-'}</span></td>
                  <td className="px-3 py-2.5">{e.env ? <span className={cn('chip ring-1 ring-inset', envTone(e.env).chip)}>{e.env}</span> : <span className="text-ink-3">-</span>}</td>
                </tr>
              ))}</tbody>
            </table>
            {!recent.data.items.length && <div className="py-10 text-center text-[13px] text-ink-3">No config changes yet</div>}
          </div>
        )}
      </Card>
    </div>
  )
}

function Heatmap({ days, matrix }: { days: string[]; matrix: number[][] }) {
  const max = Math.max(1, ...matrix.flat())
  const level = (v: number) => (v === 0 ? 0 : Math.min(4, Math.ceil((v / max) * 4)))
  const alpha = [0, 0.18, 0.4, 0.65, 0.95]
  return (
    <div className="overflow-x-auto px-5 pb-5 scroll-thin">
      <table data-plain className="w-full min-w-[480px] table-fixed border-separate" style={{ borderSpacing: 2 }} aria-label="Active minutes by weekday and hour">
        <thead><tr><th className="w-9" />{Array.from({ length: 24 }, (_, h) => <th key={h} scope="col" className="text-center text-[12px] font-normal text-ink-3">{h % 3 === 0 ? String(h).padStart(2, '0') : ''}</th>)}</tr></thead>
        <tbody>{days.map((d, di) => (
          <tr key={d}>
            <th scope="row" className="pr-2 text-left text-[12px] font-semibold text-ink-3">{d}</th>
            {matrix[di].map((v, h) => (
              <td key={h} title={`${d} ${String(h).padStart(2, '0')}:00 - ${v} active minute${v === 1 ? '' : 's'}`}>
                <div className="h-[18px] w-full rounded-[4px]" style={{ background: v ? `rgb(var(--brand-500) / ${alpha[level(v)]})` : 'rgb(var(--sunken))' }} />
              </td>
            ))}
          </tr>
        ))}</tbody>
      </table>
      <div className="mt-2 flex items-center gap-1.5 text-[12px] text-ink-3">
        Less{alpha.map((a, i) => <span key={i} className="h-3 w-3 rounded-[3px]" style={{ background: a ? `rgb(var(--brand-500) / ${a})` : 'rgb(var(--sunken))' }} />)}More
        <span className="ml-2">(max {max} min in one hour)</span>
      </div>
    </div>
  )
}

// ================================================================== People

function People({ days, onPerson }: { days: Win; onPerson: (e: string) => void }) {
  const q = useQuery({ queryKey: ['usage-users', days], queryFn: () => api<any>('/usage/users', { query: { days, tz: TZ } }), placeholderData: keepPreviousData })
  const [find, setFind] = useState('')
  const [pres, setPres] = useState<string[]>([])
  const rows = (q.data?.users || []).filter((u: any) => (!find || `${u.email} ${u.name}`.toLowerCase().includes(find.toLowerCase())) && (!pres.length || pres.includes(u.presence)))
  const max30 = Math.max(1, ...(q.data?.users || []).map((u: any) => u.active_minutes_30d))
  const c = q.data?.counts || {}
  const cols: Column<any>[] = [
    { key: 'p', header: 'Person', sort: (u) => u.name, cell: (u) => (
      <div className="flex items-center gap-2.5"><span className={cn('h-2.5 w-2.5 shrink-0 rounded-full', PRESENCE[u.presence]?.dot)} aria-hidden />
        <div className="min-w-0"><div className="truncate font-semibold">{u.name}{u.role && <span className="ml-1.5 text-[12px] font-normal text-ink-3">{u.role}</span>}</div><div className="truncate text-[12px] text-ink-3">{u.email}</div></div></div>) },
    { key: 's', header: 'Status', sort: (u) => ['now', 'today', 'week', 'idle', 'never'].indexOf(u.presence), cell: (u) => <div className="flex flex-col items-start gap-1"><PresenceBadge p={u.presence} />{u.account_status && u.account_status !== 'active' && <Badge tone={u.account_status === 'disabled' ? 'bad' : 'warn'}>account {u.account_status}</Badge>}</div> },
    { key: 'l', header: 'Last seen', sort: (u) => u.last_seen || '', cell: (u) => <div className="text-[12.5px]"><div>{u.last_seen ? timeAgo(u.last_seen) : '-'}</div>{u.last_feature && <div className="text-ink-3">{u.last_feature}{u.last_env ? ` · ${u.last_env}` : ''}</div>}</div> },
    { key: 't7', header: 'Active 7d', sort: (u) => u.active_minutes_7d, cell: (u) => <span className="tabular">{fmtMin(u.active_minutes_7d)}</span> },
    { key: 't30', header: `Active ${days}d`, sort: (u) => u.active_minutes_30d, cell: (u) => (
      <div className="w-28"><div className="tabular text-[13px]">{fmtMin(u.active_minutes_30d)}</div><div className="mt-1 h-1.5 overflow-hidden rounded-full bg-sunken"><div className="h-full rounded-full bg-brand-500" style={{ width: `${(100 * u.active_minutes_30d) / max30}%` }} /></div></div>) },
    { key: 'se', header: 'Sessions', sort: (u) => u.sessions_30d, cell: (u) => <span className="tabular">{u.sessions_30d}<span className="ml-1 text-[12px] text-ink-3">on {u.days_active_30d}d</span></span> },
    { key: 'f', header: 'Top feature', sort: (u) => u.top_feature || '', cell: (u) => u.top_feature ? <Badge tone="brand">{u.top_feature}</Badge> : <span className="text-ink-3">-</span> },
    { key: 'w', header: 'Writes', sort: (u) => u.writes_30d, cell: (u) => <span className="tabular">{fmtNum(u.writes_30d)}</span> },
    { key: 'x', header: 'Failures', sort: (u) => u.error_rate, cell: (u) => u.failures_30d ? <Badge tone={u.error_rate >= 8 ? 'bad' : u.error_rate >= 4 ? 'warn' : 'neutral'}>{u.failures_30d} · {u.error_rate}%</Badge> : <span className="text-ink-3">0</span> },
  ]
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2 border-b border-line p-3">
        <Input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find people" className="max-w-xs" aria-label="Find people" />
        <MultiSelect className="w-56" label="Status" value={pres} onChange={setPres} options={Object.entries(PRESENCE).map(([v, t]) => ({ value: v, label: t.label, hint: String(c[v] || 0) }))} />
        <p className="ml-auto text-[12.5px] text-ink-3">Active time counts working sessions; a session ends after 30 idle minutes. Click a person for their timeline.</p>
      </div>
      {q.error ? <EmptyState icon={<XCircle />} title="People unavailable" body={(q.error as Error).message} /> : !q.data ? <div className="p-4"><Skeleton className="h-64 w-full" /></div>
        : <DataTable rows={rows} columns={cols} rowKey={(u) => u.email} label="People" resetKey={`${find}|${pres}`} onRowClick={(u) => onPerson(u.email)} />}
    </Card>
  )
}

function PersonDrawer({ email, days, onClose, onEntry, onDay }: { email: string | null; days: Win; onClose: () => void; onEntry: (e: any) => void; onDay: (email: string) => void }) {
  const q = useQuery({ queryKey: ['usage-user', email, days], queryFn: () => api<any>(`/usage/users/${encodeURIComponent(email!)}`, { query: { days, tz: TZ } }), enabled: !!email })
  const [tab, setTab] = useState<'sessions' | 'timeline' | 'changes'>('sessions')
  const { user: me } = useAuth()
  const env = useEnv().env
  useEffect(() => { setTab('sessions') }, [email])
  const d = q.data
  const u = d?.user
  return (
    <Drawer open={!!email} onClose={onClose} title={u?.name || email || ''} description={u ? <span className="inline-flex flex-wrap items-center gap-2">{u.email}<PresenceBadge p={u.presence} />{u.last_seen && <span>last seen {timeAgo(u.last_seen)}</span>}</span> : email} width="max-w-4xl"
      footer={d && <><Button icon={<CalendarDays className="h-4 w-4" />} onClick={() => onDay(u.email)} data-testid="person-see-day">See their day</Button><span className="mr-auto" /><DownloadMenu label="Download report" testId="person-download" items={[
        { kind: 'report', label: 'Activity and requests report', hint: 'Sessions, time per feature, failed and recent requests, audit entries', run: () => downloadReport(personReport(d, days, env, me?.email), `activity_${slug(u.email)}`) },
        { kind: 'csv', label: 'Requests as CSV', hint: 'Every recent request with route, status and timing', run: () => { const c = personRequestsCsv(d); downloadCsv(`requests_${slug(u.email)}`, c.columns, c.rows) } },
      ]} /></>}>
      {q.error ? <EmptyState icon={<XCircle />} title="Couldn't load this person" body={(q.error as Error).message} /> : !d ? <Skeleton className="h-64 w-full" /> : (
        <div className="space-y-5">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <MiniStat label={`Active ${days}d`} value={fmtMin(u.active_minutes_30d)} hint={`${fmtMin(u.active_minutes_7d)} in the last 7 days`} />
            <MiniStat label="Sessions" value={u.sessions_30d} hint={`on ${u.days_active_30d} different days`} />
            <MiniStat label="Writes" value={fmtNum(u.writes_30d)} hint={`of ${fmtNum(u.requests_30d)} requests`} />
            <MiniStat label="Failures" value={fmtNum(u.failures_30d)} hint={`${u.error_rate}% of requests`} tone={u.error_rate >= 8 ? 'bad' : u.error_rate >= 4 ? 'warn' : undefined} />
          </div>
          <div className="grid gap-5 md:grid-cols-[1.4fr_1fr]">
            <div>
              <h3 className="mb-1 text-[13px] font-bold">Active time per day</h3>
              <ChartFrame title="Active time per day" spec={specFromRows('Active time per day', d.daily.map((x: any) => ({ day: shortDay(x.date), m: x.active_minutes })), 'day', [{ key: 'm', name: 'Active minutes' }], 'bar')}>
              <div className="h-[140px]">
                <ResponsiveContainer>
                  <BarChart data={d.daily.map((x: any) => ({ ...x, day: shortDay(x.date) }))} margin={{ top: 4, right: 4, left: -16, bottom: 0 }}>
                    <XAxis dataKey="day" {...axis} minTickGap={24} />
                    <YAxis {...axis} width={40} />
                    <Tooltip content={<ChartTip fmt={(v) => fmtMin(v)} />} cursor={{ fill: 'rgb(var(--sunken))' }} />
                    <Bar dataKey="active_minutes" name="Active time" fill="rgb(var(--brand-500))" radius={[3, 3, 0, 0]} maxBarSize={12} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
              </ChartFrame>
            </div>
            <div>
              <h3 className="mb-2 text-[13px] font-bold">Where their time goes</h3>
              <div className="space-y-2">{d.features.slice(0, 6).map((f: any) => (
                <div key={f.feature}><div className="flex justify-between text-[12px]"><span className="font-semibold">{f.feature}</span><span className="tabular text-ink-3">{f.share}%</span></div>
                  <div className="mt-0.5 h-1.5 overflow-hidden rounded-full bg-sunken"><div className="h-full rounded-full bg-brand-500" style={{ width: `${f.share}%` }} /></div></div>
              ))}{!d.features.length && <p className="text-[12.5px] text-ink-3">No activity in this window.</p>}</div>
            </div>
          </div>
          <div className="rounded-xl border border-line">
            <Tabs value={tab} onChange={setTab} tabs={[{ value: 'sessions', label: 'Sessions', count: d.sessions.length }, { value: 'timeline', label: 'Recent requests', count: d.timeline.length }, { value: 'changes', label: 'Audit entries', count: d.audit.length }]} />
            {tab === 'sessions' && (
              <ul className="divide-y divide-line">
                {d.sessions.map((s: any) => (
                  <li key={s.start} className="flex flex-wrap items-start gap-x-4 gap-y-1.5 px-4 py-3">
                    <div className="w-44 shrink-0"><div className="text-[13px] font-semibold">{fmtDate(s.start)}</div><div className="text-[12px] text-ink-3">{fmtMin(s.minutes)} · {s.browser || 'unknown browser'}</div></div>
                    <div className="flex min-w-0 flex-1 flex-wrap gap-1">{s.features.slice(0, 4).map((f: string) => <Badge key={f} tone="brand">{f}</Badge>)}{s.envs.map((e: string) => <span key={e} className={cn('chip ring-1 ring-inset', envTone(e).chip)}>{e}</span>)}</div>
                    <div className="text-right text-[12px] tabular text-ink-2">{s.requests} requests · {s.writes} writes{s.failures ? <span className="text-bad"> · {s.failures} failed</span> : null}{s.ip && <div className="text-ink-3">{s.ip}</div>}</div>
                  </li>
                ))}
                {!d.sessions.length && <li className="px-4 py-8 text-center text-[13px] text-ink-3">No sessions in this window.</li>}
              </ul>
            )}
            {tab === 'timeline' && (
              <ul className="max-h-[420px] divide-y divide-line overflow-y-auto scroll-thin">
                {d.timeline.map((r: any, i: number) => (
                  <li key={`${r.ts}${i}`} className="flex items-center gap-3 px-4 py-2 text-[12.5px]">
                    <span className="w-32 shrink-0 text-ink-3">{fmtDate(r.ts)}</span>
                    <Badge tone={r.failed ? 'bad' : r.write ? 'warn' : 'neutral'}>{r.write ? 'write' : 'read'}</Badge>
                    <span className="min-w-0 flex-1 truncate"><span className="font-semibold">{r.feature}</span> <span className="mono text-ink-3">{r.method} {r.route}</span></span>
                    {r.env && <span className={cn('chip ring-1 ring-inset', envTone(r.env).chip)}>{r.env}</span>}
                    <span className={cn('w-10 text-right tabular font-semibold', r.failed ? 'text-bad' : 'text-ink-3')}>{r.status}</span>
                  </li>
                ))}
                {!d.timeline.length && <li className="px-4 py-8 text-center text-[13px] text-ink-3">No requests in this window.</li>}
              </ul>
            )}
            {tab === 'changes' && (
              <ul className="divide-y divide-line">
                {d.audit.map((e: any) => (
                  <li key={e.id}><button className="flex w-full cursor-pointer items-center gap-3 px-4 py-2 text-left text-[12.5px] hover:bg-sunken/50" onClick={() => onEntry(e)}>
                    <span className="w-32 shrink-0 text-ink-3">{fmtDate(e.ts)}</span><Badge tone={CATEGORY_TONE[e.category] || 'neutral'}>{e.label}</Badge>
                    <span className="mono min-w-0 flex-1 truncate text-ink-2">{e.target_text || e.details}</span>{e.outcome === 'failure' && <Badge tone="bad">failed</Badge>}</button></li>
                ))}
                {!d.audit.length && <li className="px-4 py-8 text-center text-[13px] text-ink-3">No audit entries for this person.</li>}
              </ul>
            )}
          </div>
        </div>
      )}
    </Drawer>
  )
}

function MiniStat({ label, value, hint, tone }: { label: string; value: ReactNode; hint?: string; tone?: 'bad' | 'warn' }) {
  return (
    <div className="rounded-xl border border-line px-3 py-2.5">
      <div className="text-[12px] font-semibold text-ink-3">{label}</div>
      <div className={cn('mt-1 text-[20px] font-extrabold tabular', tone === 'bad' ? 'text-bad' : tone === 'warn' ? 'text-warn' : 'text-ink')}>{value}</div>
      {hint && <div className="text-[12px] text-ink-3">{hint}</div>}
    </div>
  )
}

// ================================================================== Audit trail

type TrailFilters = { users: string[]; categories: string[]; actions: string[]; envs: string[]; q: string; outcome: '' | 'success' | 'failure'; start: string; end: string }
const EMPTY: TrailFilters = { users: [], categories: [], actions: [], envs: [], q: '', outcome: '', start: '', end: '' }

function useDebounced<T>(v: T, ms = 300) {
  const [d, setD] = useState(v)
  useEffect(() => { const t = setTimeout(() => setD(v), ms); return () => clearTimeout(t) }, [v, ms])
  return d
}

function AuditTrail({ preset, onPerson }: { preset: Partial<TrailFilters> | null; onPerson: (e: string) => void }) {
  const [f, setF] = useState<TrailFilters>({ ...EMPTY, ...(preset || {}) })
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(10)
  const [open, setOpen] = useState<Set<string>>(new Set())
  const qd = useDebounced(f.q)
  const set = <K extends keyof TrailFilters>(k: K, v: TrailFilters[K]) => { setF((x) => ({ ...x, [k]: v })); setPage(1) }
  const query = useMemo(() => ({
    user: f.users.join(','), category: f.categories.join(','), action: f.actions.join(','), env: f.envs.join(','),
    q: qd, outcome: f.outcome, start: f.start, end: f.end, tz: TZ,
  }), [f.users, f.categories, f.actions, f.envs, qd, f.outcome, f.start, f.end])
  const q = useQuery({ queryKey: ['usage-audit', query, page, size], queryFn: () => api<any>('/usage/audit', { query: { ...query, page, page_size: size } }), placeholderData: keepPreviousData })
  useEffect(() => { setPage(1) }, [qd])
  const facets = q.data?.facets
  const active = f.users.length + f.categories.length + f.actions.length + f.envs.length + (f.q ? 1 : 0) + (f.outcome ? 1 : 0) + (f.start || f.end ? 1 : 0)
  const { user: me } = useAuth()
  const env = useEnv().env
  const exportCsv = async () => {
    try { downloadBlob(`audit-trail-${new Date().toISOString().slice(0, 10)}.csv`, await apiBlob('/usage/audit.csv', { query })); toast.success('Audit trail exported') } catch (e) { toast.error((e as Error).message) }
  }
  const toggle = (id: string) => setOpen((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n })
  const opt = (rows?: { value: string; count: number; label?: string }[]) => (rows || []).map((r) => ({ value: r.value, label: r.label || r.value, hint: String(r.count) }))
  return (
    <Card>
      <div className="space-y-2 border-b border-line p-3">
        <div className="flex flex-wrap items-center gap-2">
          <Input value={f.q} onChange={(e) => set('q', e.target.value)} placeholder="Find by workflow, mapping, job or detail" className="max-w-sm" aria-label="Find audit entries" />
          <MultiSelect className="w-56" label="User" options={opt(facets?.users)} value={f.users} onChange={(v) => set('users', v)} testId="audit-filter-user" />
          <MultiSelect className="w-56" label="Category" options={opt(facets?.categories)} value={f.categories} onChange={(v) => set('categories', v)} testId="audit-filter-category" />
          <MultiSelect className="w-56" label="Action" options={opt(facets?.actions)} value={f.actions} onChange={(v) => set('actions', v)} testId="audit-filter-action" />
          <MultiSelect className="w-44" label="Env" options={opt(facets?.envs)} value={f.envs} onChange={(v) => set('envs', v)} testId="audit-filter-env" />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Segmented size="sm" ariaLabel="Outcome" value={f.outcome} onChange={(v) => set('outcome', v)} options={[{ value: '', label: 'Any outcome' }, { value: 'success', label: 'Succeeded' }, { value: 'failure', label: 'Failed' }]} />
          <label className="flex items-center gap-1.5 text-[12.5px] text-ink-3">From<Input type="date" value={f.start} max={f.end || undefined} onChange={(e) => set('start', e.target.value)} className="h-8 w-40" aria-label="From date" /></label>
          <label className="flex items-center gap-1.5 text-[12.5px] text-ink-3">To<Input type="date" value={f.end} min={f.start || undefined} onChange={(e) => set('end', e.target.value)} className="h-8 w-40" aria-label="To date" /></label>
          {active > 0 && <Button size="sm" variant="ghost" onClick={() => { setF(EMPTY); setPage(1) }}>Clear filters ({active})</Button>}
          <div className="ml-auto"><DownloadMenu size="sm" label="Download" testId="trail-download" disabled={!q.data?.total} items={[
            { kind: 'report', label: 'Audit trail report', hint: 'These filters: summary, failures and up to 600 entries', run: async () => {
              const all: any[] = []
              for (let pg = 1; pg <= 3; pg++) { const r = await api<any>('/usage/audit', { query: { ...query, page: pg, page_size: 200 } }); all.push(...r.items); if (pg >= r.pages) break }
              const desc = [f.users.length && `people: ${f.users.join(', ')}`, f.categories.length && `categories: ${f.categories.join(', ')}`, f.actions.length && `actions: ${f.actions.join(', ')}`, f.envs.length && `env: ${f.envs.join(', ')}`, f.outcome && `outcome: ${f.outcome}`, (f.start || f.end) && `dates: ${f.start || '…'} to ${f.end || '…'}`, f.q && `search: "${f.q}"`].filter(Boolean).join(' · ')
              downloadReport(auditTrailReport(all, q.data?.total || all.length, desc, env, me?.email), 'audit_trail')
            } },
            { kind: 'csv', label: 'CSV (all matching rows)', hint: 'Up to 50,000 rows with details', run: exportCsv },
          ]} /></div>
        </div>
        {q.data && (
          <div className="flex flex-wrap items-center gap-1.5 pt-1 text-[12.5px] text-ink-3">
            <span><b className="text-ink">{fmtNum(q.data.total)}</b> entries by {q.data.summary.users} {q.data.summary.users === 1 ? 'person' : 'people'}{q.data.summary.failures ? <>, <b className="text-bad">{fmtNum(q.data.summary.failures)} failed</b></> : null}</span>
            <span className="mx-1">·</span>
            {Object.entries(q.data.summary.by_category as Record<string, number>).map(([c, n]) => (
              <button key={c} onClick={() => set('categories', f.categories.includes(c) ? f.categories.filter((x) => x !== c) : [...f.categories, c])} className="cursor-pointer" aria-pressed={f.categories.includes(c)}>
                <Badge tone={CATEGORY_TONE[c] || 'neutral'} className={cn(f.categories.includes(c) && 'ring-2')}>{c} {fmtNum(n)}</Badge>
              </button>
            ))}
          </div>
        )}
      </div>
      {q.error ? <EmptyState icon={<XCircle />} title="Audit trail unavailable" body={(q.error as Error).message} /> : !q.data ? <div className="p-4"><Skeleton className="h-64 w-full" /></div> : (
        <>
          <div className={cn('overflow-x-auto scroll-thin transition-opacity', q.isFetching && 'opacity-60')}>
            <table className="w-full border-collapse text-left" aria-label="Entries">
              <thead><tr className="border-b border-line bg-sunken/60 text-[12px] text-ink-3">
                <th className="w-10 px-3 py-2.5"><span className="sr-only">Expand</span></th>
                <th className="px-3 py-2.5 font-semibold">When</th><th className="px-3 py-2.5 font-semibold">Who</th><th className="px-3 py-2.5 font-semibold">What</th>
                <th className="px-3 py-2.5 font-semibold">Target</th><th className="px-3 py-2.5 font-semibold">Env</th><th className="px-3 py-2.5 font-semibold">Outcome</th>
              </tr></thead>
              <tbody>
                {q.data.items.map((e: any) => {
                  const isOpen = open.has(e.id)
                  return (
                    <Fragment key={e.id}>
                      <tr onClick={() => toggle(e.id)} className={cn('cursor-pointer border-b border-line hover:bg-sunken/50', isOpen && 'bg-sunken/40')}>
                        <td className="px-3 py-2.5"><button aria-expanded={isOpen} aria-label={isOpen ? 'Hide details' : 'Show details'} className="grid h-6 w-6 cursor-pointer place-items-center rounded text-ink-3 hover:bg-sunken" onClick={(ev) => { ev.stopPropagation(); toggle(e.id) }}>{isOpen ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}</button></td>
                        <td className="whitespace-nowrap px-3 py-2.5 text-[12.5px]">{fmtDate(e.ts)}<div className="text-[12px] text-ink-3">{timeAgo(e.ts)}</div></td>
                        <td className="px-3 py-2.5 text-[13px]">{e.user ? <button className="link cursor-pointer text-left" onClick={(ev) => { ev.stopPropagation(); if (e.user.includes('@')) onPerson(e.user) }}>{e.user}</button> : <span className="text-ink-3">unknown</span>}</td>
                        <td className="px-3 py-2.5"><div className="flex flex-col items-start gap-1"><Badge tone={CATEGORY_TONE[e.category] || 'neutral'}>{e.category}</Badge><span className="text-[12.5px] text-ink-2">{e.label}{e.has_diff && <span className="ml-1.5 text-[12px] text-brand-600">diff</span>}</span></div></td>
                        <td className="max-w-[320px] px-3 py-2.5"><span className="mono line-clamp-2 text-[12px]" title={e.target_text}>{e.target?.mapping_nm || e.target_text || <span className="font-sans text-ink-3">{e.details ? e.details.slice(0, 60) : '-'}</span>}</span></td>
                        <td className="px-3 py-2.5">{e.env ? <span className={cn('chip ring-1 ring-inset', envTone(e.env).chip)}>{e.env}</span> : <span className="text-ink-3">-</span>}</td>
                        <td className="px-3 py-2.5">{e.outcome === 'failure' ? <Badge tone="bad" dot>Failed</Badge> : <Badge tone="ok" dot>Succeeded</Badge>}</td>
                      </tr>
                      {isOpen && <tr className="border-b border-line bg-sunken/30"><td /><td colSpan={6} className="px-3 py-3"><EntryDetail e={e} /></td></tr>}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
            {!q.data.items.length && <EmptyState icon={<CheckCircle2 />} title="No entries match" body="Widen the date range or clear some filters." />}
          </div>
          <Pagination page={q.data.page} pages={q.data.pages} total={q.data.total} pageSize={size} onPage={setPage} onPageSize={(n) => { setSize(n); setPage(1) }} label="entries" />
        </>
      )}
    </Card>
  )
}

function EntryDetail({ e }: { e: any }) {
  const before = e.before ?? {}
  const after = e.after ?? {}
  const paths = e.has_diff ? diffPaths(before || {}, after || {}) : []
  return (
    <div className="space-y-3">
      <dl className="grid grid-cols-1 gap-x-6 gap-y-1.5 text-[12.5px] sm:grid-cols-[max-content_1fr]">
        {e.target && Object.entries(e.target).map(([k, v]) => <Fragment key={k}><dt className="text-ink-3">{k.replace(/_nm$/, '').replace('_', ' ')}</dt><dd className="mono break-all">{String(v ?? '-')}</dd></Fragment>)}
        {e.details && <><dt className="text-ink-3">Details</dt><dd className="break-words">{e.details}</dd></>}
        <dt className="text-ink-3">Action code</dt><dd className="mono">{e.action}</dd>
        {e.ip && <><dt className="text-ink-3">IP address</dt><dd className="mono">{e.ip}</dd></>}
        <dt className="text-ink-3">Source</dt><dd>{({ studio: 'Studio change log', auth: 'Sign-in and account log', registry: 'Field registry', scan: 'Framework scanner', activity: 'Request activity' } as Record<string, string>)[e.source] || e.source}</dd>
      </dl>
      {e.has_diff && (<>
        <h4 className="text-[12.5px] font-bold">What changed {e.before == null && <span className="font-normal text-ink-3">(new config: every field is shown as added)</span>}</h4>
        <JsonDiff before={before || {}} after={after || {}} paths={paths} />
      </>)}
      {!e.has_diff && e.after && typeof e.after === 'object' && <pre className="mono overflow-x-auto rounded-lg bg-sunken p-2 text-[12px]">{JSON.stringify(e.after, null, 2)}</pre>}
    </div>
  )
}

function EntryDrawer({ entry, onClose }: { entry: any; onClose: () => void }) {
  return (
    <Drawer open={!!entry} onClose={onClose} title={entry?.label || entry?.action} description={entry ? `${entry.user || 'unknown'} · ${fmtDate(entry.ts)}` : undefined} width="max-w-4xl">
      {entry && <DetailLoader entry={entry} />}
    </Drawer>
  )
}

// Person-drawer audit rows come without diffs; fetch the full entry when needed.
function DetailLoader({ entry }: { entry: any }) {
  const needs = entry.has_diff && entry.before === undefined && entry.after === undefined
  const t = entry.target || {}
  const q = useQuery({
    queryKey: ['usage-audit-entry', entry.id],
    queryFn: () => api<any>('/usage/audit', { query: { user: entry.user, action: entry.action, q: t.mapping_nm || entry.target_text || '', page_size: 200, tz: TZ } }),
    enabled: needs,
  })
  if (!needs) return <EntryDetail e={entry} />
  if (!q.data) return <Skeleton className="h-40 w-full" />
  return <EntryDetail e={q.data.items.find((x: any) => x.id === entry.id) || entry} />
}

// ================================================================== non-admin view

function ConfigChangeLog() {
  const { data, isLoading, error } = useQuery({ queryKey: ['audit'], queryFn: () => api<{ items: any[] }>('/audit', { query: { limit: 1000 } }) })
  const [actions, setActions] = useState<string[]>([])
  const [users, setUsers] = useState<string[]>([])
  const [q, setQ] = useState('')
  const [open, setOpen] = useState<any>(null)
  const items = data?.items || []
  const rows = items.filter((e) => (!actions.length || actions.includes(e.action)) && (!users.length || users.includes(e.user)) && (!q || JSON.stringify(e.key).toLowerCase().includes(q.toLowerCase())))
  const opt = (k: string) => [...new Set(items.map((e) => e[k]))].filter(Boolean).map((v) => ({ value: String(v) }))
  const before = open?.before?.config_json ?? open?.before
  const after = open?.after?.config_json ?? open?.after
  return (
    <div>
      <PageHeader title="Audit log" description="Every create, update and delete, with who and when." />
      <Card>
        <div className="flex flex-wrap gap-2 border-b border-line p-3">
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find by workflow, mapping or job" className="max-w-sm" aria-label="Find audit entries" />
          <MultiSelect className="w-56" label="Action" options={opt('action')} value={actions} onChange={setActions} />
          <MultiSelect className="w-64" label="User" options={opt('user')} value={users} onChange={setUsers} />
        </div>
        {error ? <EmptyState icon={<XCircle />} title="Audit log unavailable" body={(error as Error).message} /> : isLoading ? <div className="p-4"><Skeleton className="h-64 w-full" /></div> :
          <DataTable rows={rows} label="Entries" resetKey={`${q}|${actions}|${users}`} onRowClick={setOpen} rowKey={(e) => `${e.ts}${e.action}${JSON.stringify(e.key)}`} columns={[
            { key: 't', header: 'When', sort: (e) => e.ts, cell: (e) => <span className="whitespace-nowrap text-[12.5px]">{fmtDate(e.ts)}</span> },
            { key: 'a', header: 'Action', sort: (e) => e.action, cell: (e) => <Badge tone={/DELETE/.test(e.action) ? 'bad' : /CREATE|INSERT/.test(e.action) ? 'ok' : 'brand'}>{e.action}</Badge> },
            { key: 'u', header: 'User', sort: (e) => e.user, cell: (e) => <span className="text-[13px]">{e.user}</span> },
            { key: 'k', header: 'Config', cell: (e) => <span className="mono line-clamp-1">{e.key?.mapping_nm}</span> },
            { key: 'env', header: 'Env', cell: (e) => e.extra?.env ? <span className={cn('chip ring-1 ring-inset', envTone(e.extra.env).chip)}>{e.extra.env}</span> : <span className="text-ink-3">-</span> },
          ]} />}
      </Card>
      <Drawer open={!!open} onClose={() => setOpen(null)} title={open?.action} description={`${open?.user} · ${fmtDate(open?.ts)}`} width="max-w-4xl">
        {open && <><p className="mb-3 font-mono text-[12.5px]">{open.key?.workflow_nm} / {open.key?.mapping_nm} / {open.key?.job_nm}</p><JsonDiff before={before || {}} after={after || {}} paths={diffPaths(before || {}, after || {})} /></>}
      </Drawer>
    </div>
  )
}
