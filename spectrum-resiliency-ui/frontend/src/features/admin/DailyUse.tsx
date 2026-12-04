/* eslint-disable @typescript-eslint/no-explicit-any */
// "Is this person actually using the Studio?" - one day at a time.
// Daily use tab (everyone on one day) and the per-person day drawer.
import { useMemo, useState } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { CalendarDays, ChevronLeft, ChevronRight, Clock, MousePointerClick, PencilLine, ShieldAlert, XCircle } from 'lucide-react'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import { downloadCsv, downloadReport, slug, type Report, type Tone } from '@/lib/report'
import { cn } from '@/lib/utils'
import { Badge, Button, Card, EmptyState, Input, Skeleton } from '@/components/ui/core'
import { DownloadMenu } from '@/components/ui/download-menu'
import { Drawer } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'

const TZ = -new Date().getTimezoneOffset()
const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` }
const shift = (date: string, days: number) => { const d = new Date(`${date}T12:00:00`); d.setDate(d.getDate() + days); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` }
const nice = (date: string) => new Date(`${date}T12:00:00`).toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' })
const hm = (iso?: string | null) => (iso ? new Date(iso).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' }) : '-')
const mins = (m: number) => (m >= 60 ? `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m` : `${m}m`)

const LEVEL: Record<string, { cls: string; bar: string; dot: string }> = {
  engaged: { cls: 'bg-ok/12 text-ok ring-ok/30', bar: 'bg-ok', dot: 'bg-ok' },
  active: { cls: 'bg-brand-500/12 text-brand-600 ring-brand-500/30', bar: 'bg-brand-500', dot: 'bg-brand-500' },
  light: { cls: 'bg-warn/12 text-warn ring-warn/30', bar: 'bg-warn', dot: 'bg-warn' },
  none: { cls: 'bg-sunken text-ink-3 ring-line', bar: 'bg-line', dot: 'bg-ink-3/50' },
}

export function UsageBadge({ u }: { u: { level: string; label: string } }) {
  return <span className={cn('inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-[12px] font-semibold ring-1 ring-inset', LEVEL[u.level]?.cls)}><span className={cn('h-1.5 w-1.5 rounded-full', LEVEL[u.level]?.dot)} />{u.label}</span>
}

/** 24 little bars: activity per hour of the day. */
export function HourStrip({ hours, tall }: { hours: number[]; tall?: boolean }) {
  const max = Math.max(1, ...hours)
  return (
    <div className={cn('flex items-end gap-[2px]', tall ? 'h-16' : 'h-7')} aria-label="Activity by hour" role="img">
      {hours.map((v, h) => (
        <span key={h} title={`${String(h).padStart(2, '0')}:00 - ${v} active minute${v === 1 ? '' : 's'}`}
          className={cn('flex-1 rounded-sm', v ? 'bg-gradient-to-t from-brand-600 to-[rgb(var(--cyan))]' : 'bg-sunken')}
          style={{ height: `${v ? Math.max(12, (v / max) * 100) : 8}%` }} />
      ))}
    </div>
  )
}

function DayPicker({ date, onChange }: { date: string; onChange: (d: string) => void }) {
  return (
    <div className="flex items-center gap-1.5">
      <Button size="sm" variant="ghost" icon={<ChevronLeft className="h-4 w-4" />} onClick={() => onChange(shift(date, -1))} aria-label="Previous day" />
      <Input type="date" value={date} max={today()} onChange={(e) => e.target.value && onChange(e.target.value)} className="h-9 w-[160px]" aria-label="Day" data-testid="daily-date" />
      <Button size="sm" variant="ghost" icon={<ChevronRight className="h-4 w-4" />} disabled={date >= today()} onClick={() => onChange(shift(date, 1))} aria-label="Next day" />
      {date !== today() && <Button size="sm" variant="ghost" onClick={() => onChange(today())}>Today</Button>}
    </div>
  )
}

// ---------------------------------------------------------------- everyone, one day

export function DailyUse({ onPersonDay }: { onPersonDay: (email: string, date: string) => void }) {
  const [date, setDate] = useState(today())
  const { env } = useEnv()
  const { user } = useAuth()
  const q = useQuery({ queryKey: ['usage-day', date], queryFn: () => api<any>('/usage/day', { query: { date, tz: TZ } }), placeholderData: keepPreviousData })
  const d = q.data
  const cols: Column<any>[] = [
    { key: 'p', header: 'Person', sort: (r) => r.name, cell: (r) => <div><div className="text-[13.5px] font-semibold">{r.name}</div><div className="text-[12px] text-ink-3">{r.email}</div></div> },
    { key: 'u', header: 'Did they use it?', sort: (r) => ['none', 'light', 'active', 'engaged'].indexOf(r.usage.level), cell: (r) => <UsageBadge u={r.usage} /> },
    { key: 'h', header: 'When (00 to 23h)', cell: (r) => <div className="w-[210px]"><HourStrip hours={r.hours} /></div> },
    { key: 'm', header: 'Active time', sort: (r) => r.active_minutes, cell: (r) => <span className="font-semibold tabular">{r.active_minutes ? mins(r.active_minutes) : '-'}</span> },
    { key: 's', header: 'Sessions', sort: (r) => r.sessions, cell: (r) => <span className="tabular">{r.sessions || '-'}</span> },
    { key: 'w', header: 'Changes', sort: (r) => r.writes, cell: (r) => r.writes ? <Badge tone="brand"><PencilLine className="h-3 w-3" />{r.writes}</Badge> : <span className="text-ink-3">-</span> },
    { key: 't', header: 'First / last seen', cell: (r) => <span className="whitespace-nowrap text-[12.5px] tabular text-ink-2">{r.first_seen ? `${hm(r.first_seen)} - ${hm(r.last_seen)}` : '-'}</span> },
    { key: 'f', header: 'Mostly in', cell: (r) => <span className="text-[12.5px] text-ink-2">{r.features.slice(0, 2).join(', ') || '-'}</span> },
  ]
  const cards = d ? [
    { k: 'engaged', label: 'Worked in the Studio', n: d.summary.engaged, hint: '30+ active minutes or 3+ changes' },
    { k: 'active', label: 'Used it', n: d.summary.active, hint: 'At least one change or 5+ minutes' },
    { k: 'light', label: 'Looked in briefly', n: d.summary.light, hint: 'A few requests, no real work' },
    { k: 'none', label: "Didn't use it", n: d.summary.none, hint: 'No activity on this day' },
  ] : []
  return (
    <div className="space-y-5">
      <Card className="flex flex-wrap items-center gap-4 p-4">
        <div className="flex items-center gap-3"><span className="grid h-10 w-10 place-items-center rounded-xl bg-gradient-to-br from-amber-500 to-orange-500 text-white"><CalendarDays className="h-5 w-5" /></span>
          <div><div className="text-[15px] font-bold">{nice(date)}</div><div className="text-[12.5px] text-ink-3">Who actually used the Studio, measured from what they did - not from signing in.</div></div></div>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <DayPicker date={date} onChange={setDate} />
          {d && <DownloadMenu size="sm" label="Download" testId="daily-download" items={[
            { kind: 'report', label: 'Daily use report', hint: 'Everyone’s day with the verdict and hours', run: () => downloadReport(dailyReport(d, env, user?.email), `daily_use_${date}`) },
            { kind: 'csv', label: 'CSV', run: () => downloadCsv(`daily_use_${date}`, ['email', 'name', 'verdict', 'active_minutes', 'sessions', 'requests', 'writes', 'failures', 'first_seen', 'last_seen', 'features'], d.users.map((u: any) => [u.email, u.name, u.usage.label, u.active_minutes, u.sessions, u.requests, u.writes, u.failures, u.first_seen, u.last_seen, u.features.join('; ')])) },
          ]} />}
        </div>
      </Card>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4" data-testid="daily-summary">
        {cards.map((c) => (
          <div key={c.k} className={cn('relative overflow-hidden rounded-2xl p-4 ring-1 ring-inset', LEVEL[c.k].cls)}>
            <div className="text-[28px] font-extrabold leading-none tabular">{c.n}</div>
            <div className="mt-1 text-[13px] font-bold">{c.label}</div>
            <div className="text-[12px] opacity-80">{c.hint}</div>
          </div>
        ))}
      </div>
      <Card className="overflow-hidden">
        {q.isLoading ? <Skeleton className="m-4 h-48" /> : !d?.users.length ? <EmptyState title="Nobody to show" /> :
          <DataTable rows={d.users} columns={cols} rowKey={(r) => r.email} label="Daily use" onRowClick={(r) => onPersonDay(r.email, date)} />}
      </Card>
      <p className="flex items-center gap-2 text-[12.5px] text-ink-3"><MousePointerClick className="h-4 w-4" />Click a person to see their day minute by minute.</p>
    </div>
  )
}

// ---------------------------------------------------------------- one person, one day

export function PersonDayDrawer({ email, date, onClose, onDate }: { email: string | null; date: string; onClose: () => void; onDate: (d: string) => void }) {
  const { env } = useEnv()
  const { user } = useAuth()
  const q = useQuery({ queryKey: ['usage-person-day', email, date], queryFn: () => api<any>(`/usage/users/${encodeURIComponent(email!)}/day`, { query: { date, tz: TZ } }), enabled: !!email, placeholderData: keepPreviousData })
  const d = q.data
  const calMax = useMemo(() => Math.max(1, ...(d?.calendar || []).map((c: any) => c.active_minutes)), [d])
  return (
    <Drawer open={!!email} onClose={onClose} width="max-w-4xl" title={d?.user?.name || email || ''} description={`${email} · ${nice(date)}`}
      footer={d && <><DayPicker date={date} onChange={onDate} /><span className="mr-auto" />
        <DownloadMenu label="Download" testId="person-day-download" items={[
          { kind: 'report', label: 'Their day as a report', hint: 'Verdict, hours, sessions and every action', run: () => downloadReport(personDayReport(d, env, user?.email), `day_${slug(d.user.email)}_${date}`) },
          { kind: 'csv', label: 'Actions as CSV', run: () => downloadCsv(`day_${slug(d.user.email)}_${date}`, ['time', 'until', 'action', 'feature', 'env', 'count', 'change', 'failed', 'request'], d.events.map((e: any) => [e.ts, e.end, e.text, e.feature, e.env, e.count, e.write, e.failed, e.route])) },
        ]} /></>}>
      {q.error ? <EmptyState icon={<XCircle />} title="Couldn't load this day" body={(q.error as Error).message} /> : !d ? <Skeleton className="h-64 w-full" /> : (
        <div className="space-y-5" data-testid="person-day">
          <div className={cn('rounded-2xl p-4 ring-1 ring-inset', LEVEL[d.usage.level]?.cls)}>
            <UsageBadge u={d.usage} />
            <p className="mt-2 text-[15px] font-semibold text-ink">{d.verdict}</p>
          </div>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
            {[['Active time', d.summary.active_minutes ? mins(d.summary.active_minutes) : '-'], ['Sessions', d.summary.sessions], ['Actions', d.summary.actions], ['Changes', d.summary.writes], ['Errors', d.summary.failures]].map(([l, v]) => (
              <div key={l as string} className="rounded-xl border border-line bg-surface p-3"><div className="text-[12px] text-ink-3">{l}</div><div className="text-[20px] font-extrabold tabular">{v as any}</div></div>
            ))}
          </div>
          <div>
            <div className="mb-1.5 flex items-center justify-between text-[12.5px] font-semibold text-ink-2">Last 5 weeks <span className="font-normal text-ink-3">click a day</span></div>
            <div className="grid grid-cols-[repeat(35,minmax(0,1fr))] gap-1" data-testid="person-calendar">
              {d.calendar.map((c: any) => (
                <button key={c.date} onClick={() => onDate(c.date)} title={`${c.date}: ${c.active_minutes} active min, ${c.writes} changes`}
                  className={cn('aspect-square rounded-[4px] transition-transform hover:scale-125 cursor-pointer', c.date === date && 'ring-2 ring-brand-600 ring-offset-1 ring-offset-surface')}
                  style={{ background: c.active_minutes ? `rgb(var(--brand-500) / ${(0.2 + 0.8 * c.active_minutes / calMax).toFixed(2)})` : 'rgb(var(--sunken))' }} aria-label={`${c.date}, ${c.active_minutes} active minutes`} />
              ))}
            </div>
          </div>
          <div>
            <div className="mb-1.5 text-[12.5px] font-semibold text-ink-2">Hour by hour</div>
            <HourStrip hours={d.hours} tall />
            <div className="mt-1 flex justify-between text-[12px] text-ink-3"><span>00</span><span>06</span><span>12</span><span>18</span><span>23</span></div>
          </div>
          <div>
            <h3 className="mb-2 flex items-center gap-2 text-[14px] font-bold"><Clock className="h-4 w-4 text-brand-600" />What they did</h3>
            {!d.events.length ? <p className="text-[13px] text-ink-3">No actions on this day.</p> : (
              <ol className="relative space-y-0 border-l-2 border-line pl-5" data-testid="person-day-events">
                {d.events.map((e: any, i: number) => (
                  <li key={i} className="relative pb-3">
                    <span className={cn('absolute -left-[27px] top-1 h-3 w-3 rounded-full ring-4 ring-surface', e.failed ? 'bg-bad' : e.write ? 'bg-brand-500' : 'bg-ink-3/40')} />
                    <div className="flex flex-wrap items-baseline gap-x-2">
                      <span className="w-[150px] shrink-0 whitespace-nowrap font-mono text-[12px] tabular text-ink-3">{hm(e.ts)}{e.end && e.count > 1 ? `-${hm(e.end)}` : ''}</span>
                      <span className={cn('text-[13.5px]', e.write ? 'font-semibold text-ink' : 'text-ink-2', e.failed && 'text-bad')}>{e.text}{e.count > 1 && <span className="text-ink-3"> ×{e.count}</span>}</span>
                      <span className="text-[12px] text-ink-3">in {e.feature}{e.env ? ` · ${e.env}` : ''}</span>
                      {e.failed && <Badge tone="bad"><ShieldAlert className="h-3 w-3" />failed ({e.status})</Badge>}
                    </div>
                  </li>
                ))}
              </ol>
            )}
            {d.background.length > 0 && <p className="mt-2 text-[12px] text-ink-3">Also, done automatically by the pages they had open: {d.background.map((b: any) => `${b.text.toLowerCase()} ×${b.count}`).join(', ')}.</p>}
          </div>
          {d.audit.length > 0 && (
            <div>
              <h3 className="mb-2 text-[14px] font-bold">Audit entries</h3>
              <div className="space-y-1.5">{d.audit.map((a: any) => (
                <div key={a.id} className="flex flex-wrap items-center gap-2 rounded-lg border border-line px-3 py-2 text-[13px]"><span className="font-mono text-[12px] text-ink-3">{hm(a.ts)}</span><span className="font-semibold">{a.label}</span>{a.target_text && <span className="font-mono text-[12px] text-ink-2">{a.target_text}</span>}<Badge tone={a.outcome === 'failure' ? 'bad' : 'ok'} className="ml-auto">{a.outcome === 'failure' ? 'failed' : 'ok'}</Badge></div>
              ))}</div>
            </div>
          )}
        </div>
      )}
    </Drawer>
  )
}

// ---------------------------------------------------------------- reports

const toneOf = (level: string): Tone => (level === 'engaged' ? 'ok' : level === 'active' ? 'brand' : level === 'light' ? 'warn' : 'neutral')

function dailyReport(d: any, env?: string, author?: string): Report {
  return {
    title: `Daily use: ${nice(d.date)}`, kind: 'Daily use report', env, author,
    subtitle: 'Measured from what people did in the Studio, not from signing in.',
    verdict: { tone: d.summary.engaged + d.summary.active ? 'ok' : 'warn', label: `${d.summary.engaged + d.summary.active} of ${d.summary.people} people used the Studio`, headline: `${mins(d.summary.active_minutes)} of active time and ${d.summary.writes} changes` },
    kpis: [
      { label: 'Worked in the Studio', value: d.summary.engaged, tone: 'ok' }, { label: 'Used it', value: d.summary.active, tone: 'brand' },
      { label: 'Looked in briefly', value: d.summary.light, tone: 'warn' }, { label: "Didn't use it", value: d.summary.none, tone: 'neutral' },
    ],
    sections: [{ title: 'Everyone', blocks: [{ type: 'table', columns: ['Person', 'Verdict', 'Active time', 'Sessions', 'Changes', 'First - last seen', 'Mostly in'], numeric: [3, 4],
      rows: d.users.map((u: any) => [`${u.name} (${u.email})`, { text: u.usage.label, tone: toneOf(u.usage.level) }, u.active_minutes ? mins(u.active_minutes) : '-', u.sessions, u.writes, u.first_seen ? `${hm(u.first_seen)} - ${hm(u.last_seen)}` : '-', u.features.slice(0, 3).join(', ')]) }] }],
  }
}

function personDayReport(d: any, env?: string, author?: string): Report {
  return {
    title: `${d.user.name}: ${nice(d.date)}`, kind: 'Person day report', env, author, subtitle: d.user.email,
    verdict: { tone: toneOf(d.usage.level), label: d.usage.label, headline: d.verdict },
    kpis: [
      { label: 'Active time', value: d.summary.active_minutes ? mins(d.summary.active_minutes) : '-' }, { label: 'Sessions', value: d.summary.sessions },
      { label: 'Actions', value: d.summary.actions }, { label: 'Changes', value: d.summary.writes, tone: d.summary.writes ? 'brand' : 'neutral' }, { label: 'Errors', value: d.summary.failures, tone: d.summary.failures ? 'warn' : 'ok' },
    ],
    sections: [
      { title: 'Hour by hour', blocks: [{ type: 'chart', unit: ' min', points: d.hours.map((v: number, h: number) => ({ label: `${String(h).padStart(2, '0')}:00`, value: v, tone: 'brand' as Tone })) }] },
      { title: `What they did (${d.events.length})`, blocks: [{ type: 'table', columns: ['Time', 'Action', 'Where', 'Env', 'Times', 'Result'], numeric: [4],
        rows: d.events.map((e: any) => [`${hm(e.ts)}${e.end && e.count > 1 ? ` - ${hm(e.end)}` : ''}`, e.text, e.feature, e.env || '', e.count, e.failed ? { text: `failed (${e.status})`, tone: 'bad' as Tone } : e.write ? { text: 'change', tone: 'brand' as Tone } : { text: 'ok', tone: 'ok' as Tone }]) }] },
      ...(d.audit.length ? [{ title: 'Audit entries', blocks: [{ type: 'table' as const, columns: ['Time', 'What', 'Target', 'Outcome'], rows: d.audit.map((a: any) => [hm(a.ts), a.label, a.target_text || '-', { text: a.outcome, tone: (a.outcome === 'failure' ? 'bad' : 'ok') as Tone }]) }] }] : []),
    ],
  }
}
