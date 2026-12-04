// The living component library (our stand-in for Storybook): every building block of the dashboard design system on one page,
// drawn from the same components the app uses. Figures here are SYNTHETIC samples for illustration, labelled as such.
import { Activity, AlertTriangle, CheckCircle2, Database, Rows3 } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { ChartShell, Stat } from '@/components/ui/extras'
import { Badge } from '@/components/ui/core'
import { PageHeader } from '@/components/layout/Shell'
import { ChartFrame } from '@/components/charts/ChartFrame'
import { specFromRows } from '@/lib/chartSpec'

const days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const loads = days.map((d, i) => ({ d, rows: [41, 52, 47, 63, 58, 36, 44][i] * 1000, rejects: [310, 280, 450, 220, 260, 190, 240][i] }))
const rows = [
  { name: 'CUSTOMER_ACCOUNT', schema: 'CHARTER', status: 'ok', t: 'Loaded 06:12', n: '4.1M' },
  { name: 'BILLING_EVENTS', schema: 'DODS', status: 'warn', t: 'Late by 22 min', n: '12.8M' },
  { name: 'WORK_ORDERS', schema: 'ICOMS', status: 'bad', t: 'Failed 05:40', n: '0' },
  { name: 'NETWORK_TICKETS', schema: 'CSG', status: 'ok', t: 'Loaded 06:03', n: '980K' },
  { name: 'SERVICE_CALLS', schema: 'CHARTER', status: 'ok', t: 'Loaded 06:09', n: '2.2M' },
] as const
const tone = { ok: 'ok', warn: 'warn', bad: 'bad' } as const
const label = { ok: 'Healthy', warn: 'Late', bad: 'Failed' } as const

export default function DesignSystemPage() {
  const axis = { stroke: 'rgb(var(--ink-3))', fontSize: 11, tickLine: false, axisLine: false } as const
  return (
    <div className="space-y-6" data-testid="design-system">
      <PageHeader title="Design system" description="One accent, soft clay surfaces, scannable numbers. Sample figures below are synthetic." />

      <div className="grid-12" data-testid="kpi-row">
        <div className="span-3"><Stat label="Rows loaded" value="48.2M" delta={6.4} icon={<Rows3 className="h-4 w-4" />} hint="vs last week" /></div>
        <div className="span-3"><Stat label="Success rate" value="98.6%" delta={-0.8} tone="ok" icon={<CheckCircle2 className="h-4 w-4" />} hint="vs last week" /></div>
        <div className="span-3"><Stat label="Rejected rows" value="1,950" delta={-12.5} goodWhen="down" tone="warn" icon={<AlertTriangle className="h-4 w-4" />} hint="falling is good" /></div>
        <div className="span-3"><Stat label="Open incidents" value="3" delta={50} goodWhen="down" tone="bad" icon={<Activity className="h-4 w-4" />} hint="rising is bad" /></div>
      </div>

      <div className="grid-12">
        <div className="span-6">
          <ChartShell title="Rows loaded per day" subtitle="Last 7 days" action={<Badge tone="brand">Synthetic</Badge>}>
            <ChartFrame fill title="Rows loaded per day" spec={specFromRows('Rows loaded per day', loads, 'd', [{ key: 'rows', name: 'Rows' }], 'bar')}>
            <ResponsiveContainer width="100%" height="100%"><BarChart data={loads} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke="rgb(var(--line))" /><XAxis dataKey="d" {...axis} /><YAxis {...axis} width={44} tickFormatter={(v) => `${v / 1000}k`} />
              <Tooltip cursor={{ fill: 'rgb(var(--sunken))' }} contentStyle={{ borderRadius: 12, border: '1px solid rgb(var(--line))', background: 'rgb(var(--surface))', fontSize: 12 }} />
              <Bar dataKey="rows" fill="rgb(var(--brand-600))" radius={[8, 8, 0, 0]} maxBarSize={28} />
            </BarChart></ResponsiveContainer>
            </ChartFrame>
          </ChartShell>
        </div>
        <div className="span-6">
          <ChartShell title="Rejected rows" subtitle="Daily count">
            <ChartFrame fill title="Rejected rows" spec={specFromRows('Rejected rows', loads, 'd', [{ key: 'rejects', name: 'Rejected rows' }], 'line')}>
            <ResponsiveContainer width="100%" height="100%"><LineChart data={loads} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke="rgb(var(--line))" /><XAxis dataKey="d" {...axis} /><YAxis {...axis} width={44} />
              <Tooltip contentStyle={{ borderRadius: 12, border: '1px solid rgb(var(--line))', background: 'rgb(var(--surface))', fontSize: 12 }} />
              <Line type="monotone" dataKey="rejects" stroke="rgb(var(--brand-600))" strokeWidth={2.5} strokeLinecap="round" dot={false} activeDot={{ r: 5 }} />
            </LineChart></ResponsiveContainer>
            </ChartFrame>
          </ChartShell>
        </div>
        <div className="span-6"><ChartShell title="Loading state" subtitle="While data arrives" loading /></div>
        <div className="span-6"><ChartShell title="Empty state" subtitle="Nothing in range" empty emptyText="No loads in this window" /></div>
      </div>

      <section className="card p-5">
        <div className="mb-4 flex items-center justify-between"><h3 className="text-[18px] font-semibold text-ink">Pipelines</h3><span className="meta">Updated just now</span></div>
        <table className="w-full text-[13px]" data-testid="pill-table">
          <thead><tr className="text-left"><th className="py-2 pl-3">Table</th><th>Schema</th><th>Status</th><th>Last event</th><th className="pr-3 text-right">Rows</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.name}>
                <td className="py-3 pl-3 font-medium text-ink"><span className="inline-flex items-center gap-2"><Database className="h-4 w-4 text-ink-3" />{r.name}</span></td>
                <td className="text-ink-2">{r.schema}</td>
                <td><Badge tone={tone[r.status]} dot>{label[r.status]}</Badge></td>
                <td className="text-ink-3">{r.t}</td>
                <td className="pr-3 text-right tabular font-semibold text-ink">{r.n}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  )
}
