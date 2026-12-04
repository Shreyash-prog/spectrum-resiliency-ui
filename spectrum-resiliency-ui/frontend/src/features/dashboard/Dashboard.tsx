import { Link, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowUpRight, Cloud, Code2, Columns3, Layers, Workflow, Plus, ScanSearch, ShieldCheck, Wand2 } from 'lucide-react'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { envTone, useEnv } from '@/lib/env'
import { timeAgo } from '@/lib/utils'
import { Badge, Button, Card, CardHeader, Skeleton } from '@/components/ui/core'
import { PageHeader } from '@/components/layout/Shell'
import { editHref, type ConfigSummary } from '@/features/configs/hooks'
import { HealthChips } from '@/features/configs/ConfigList'

type Overview = {
  env: string
  frameworks: Record<string, { total: number; active: number; errors: number; warnings: number }>
  recent: ConfigSummary[]
  last_scan?: { started_at: string; changes: number; applied: boolean; triggered_by: string } | null
  metadata_connections: string[]
}

function FrameworkTile({ fw, label, icon, data, to, from, toC }: { fw: string; label: string; icon: React.ReactNode; data?: { total: number; active: number; errors: number; warnings: number }; to: string; from: string; toC: string }) {
  const pct = data && data.total ? Math.round((data.active / data.total) * 100) : 0
  return (
    <Link to={to} className="card group relative block overflow-hidden p-5 transition-all hover:-translate-y-0.5 hover:shadow-lift" data-testid={`tile-${fw}`}
      style={{ backgroundImage: `linear-gradient(135deg, ${from}1f, ${toC}14 60%, transparent)` }}>
      <span className="absolute inset-x-0 top-0 h-1" style={{ background: `linear-gradient(90deg, ${from}, ${toC})` }} />
      <div className="flex items-center justify-between">
        <span className="grid h-11 w-11 place-items-center rounded-xl text-white shadow-lift" style={{ background: `linear-gradient(135deg, ${from}, ${toC})` }}>{icon}</span>
        <ArrowUpRight className="h-4 w-4 text-ink-3 transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5" />
      </div>
      <div className="mt-4 text-[13px] font-semibold text-ink-3">{label}</div>
      {data ? (<>
        <div className="mt-1 flex items-baseline gap-2"><span className="text-[34px] font-extrabold leading-none tabular">{data.total}</span><span className="text-[13px] text-ink-3">configs</span></div>
        <div className="mt-3 h-2 overflow-hidden rounded-full bg-surface/80"><div className="h-full rounded-full" style={{ width: `${pct}%`, background: `linear-gradient(90deg, ${from}, ${toC})` }} /></div>
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[12.5px] text-ink-3">
          <span><b className="text-ink tabular">{data.active}</b> active</span>
          <span className={data.errors ? 'font-semibold text-bad' : ''}><b className="tabular">{data.errors}</b> with errors</span>
          <span className={data.warnings ? 'text-warn' : ''}><b className="tabular">{data.warnings}</b> with warnings</span>
        </div>
      </>) : <Skeleton className="mt-3 h-16 w-full" />}
    </Link>
  )
}

export function DashboardPage() {
  const { user, can } = useAuth()
  const { env, envs } = useEnv()
  const nav = useNavigate()
  const { data, isLoading } = useQuery({ queryKey: ['overview', env], queryFn: () => api<Overview>('/studio/overview'), enabled: !!env, staleTime: 30_000 })
  const hour = new Date().getHours()
  const greet = hour < 12 ? 'Good morning' : hour < 17 ? 'Good afternoon' : 'Good evening'
  const attention = (data?.recent || []).filter((r) => r.lint?.error || r.lint?.warning)
  const canCreate = can('create', env)
  return (
    <div>
      <PageHeader title={`${greet}, ${(user?.name || '').split(' ')[0] || 'there'}`}
        description={<>You're working in <b className="text-ink">{envs[env]?.label || env}</b> as <b className="text-ink">{(user?.env_access?.[env] || 'viewer').toLowerCase()}</b>. Changing environment affects only your session.</>}
        actions={canCreate && <>
          <Button icon={<Plus className="h-4 w-4" />} onClick={() => nav('/configs/eh/new')}>New EH config</Button>
          <Button variant="primary" icon={<Plus className="h-4 w-4" />} onClick={() => nav('/configs/s3/new')}>New files export</Button>
        </>} />

      <div className="grid gap-5 lg:grid-cols-3">
        <FrameworkTile fw="eh" label="Exception handling" icon={<ShieldCheck className="h-5 w-5" />} data={data?.frameworks.eh} to="/configs/eh" from="#0073D1" toC="#06B6D4" />
        <FrameworkTile fw="s3" label="Charter files export" icon={<Cloud className="h-5 w-5" />} data={data?.frameworks.s3} to="/configs/s3" from="#B45309" toC="#F59E0B" />
        <Card className="p-5">
          <div className="text-[13px] font-semibold text-ink-3">Quick tools</div>
          <div className="mt-3 grid grid-cols-2 gap-2">
            {[
              { to: '/studio/pipeline', label: 'Pipeline builder', icon: <Workflow className="h-4 w-4" />, show: canCreate, c: 'from-sky-500 to-teal-500' },
              { to: '/studio/multi-create', label: 'Multi-create', icon: <Layers className="h-4 w-4" />, show: canCreate, c: 'from-brand-600 to-cyan-500' },
              { to: '/studio/sql', label: 'SQL studio', icon: <Code2 className="h-4 w-4" />, show: true, c: 'from-teal-500 to-emerald-500' },
              { to: '/studio/compare', label: 'Compare', icon: <Columns3 className="h-4 w-4" />, show: true, c: 'from-amber-500 to-orange-500' },
              { to: '/studio/bulk-update', label: 'Bulk update', icon: <Wand2 className="h-4 w-4" />, show: can('update', env), c: 'from-rose-500 to-pink-500' },
              { to: '/admin/registry', label: 'Field registry', icon: <ScanSearch className="h-4 w-4" />, show: true, c: 'from-slate-500 to-slate-700' },
            ].filter((x) => x.show).map((x) => (
              <Link key={x.to} to={x.to} className="group flex items-center gap-2 rounded-xl border border-line bg-surface px-2.5 py-2 text-[13px] font-semibold text-ink-2 transition-all hover:-translate-y-0.5 hover:border-transparent hover:shadow-lift"><span className={`grid h-7 w-7 place-items-center rounded-lg bg-gradient-to-br text-white ${x.c}`}>{x.icon}</span>{x.label}</Link>
            ))}
          </div>
          <div className="mt-4 rounded-xl bg-sunken px-3 py-2.5 text-[12.5px] text-ink-2">
            <div className="flex items-center gap-1.5 font-semibold text-ink"><ScanSearch className="h-3.5 w-3.5" />Config scanner</div>
            {data?.last_scan ? <>Last scan {timeAgo(data.last_scan.started_at)} - {data.last_scan.changes} change(s){data.last_scan.applied ? ' applied' : ' waiting for review'}.</> : 'No scan yet - runs daily at 02:30.'}
          </div>
        </Card>
      </div>

      <div className="mt-5 grid gap-5 lg:grid-cols-[1.4fr_1fr]">
        <Card>
          <CardHeader title="Recently changed" description="Across both frameworks" action={<span className={`chip ring-1 ring-inset ${envTone(env).chip}`}>{env}</span>} />
          <ul className="divide-y divide-line">
            {isLoading && Array.from({ length: 6 }).map((_, i) => <li key={i} className="px-5 py-3"><Skeleton className="h-9 w-full" /></li>)}
            {(data?.recent || []).slice(0, 8).map((r) => (
              <li key={r.workflow_nm + r.mapping_nm + r.job_nm}>
                <Link to={editHref(r)} className="flex items-center gap-3 px-5 py-3 hover:bg-sunken/60">
                  <Badge tone={r.framework === 'eh' ? 'brand' : 'info'}>{r.framework === 'eh' ? 'EH' : 'Export'}</Badge>
                  <div className="min-w-0 flex-1"><div className="truncate font-mono text-[12.5px] font-semibold">{r.mapping_nm}</div><div className="truncate text-[12px] text-ink-3">{r.target || r.source}</div></div>
                  <HealthChips lint={r.lint} />
                  <span className="w-20 text-right text-[12px] text-ink-3">{timeAgo(r.last_upd_dttm)}</span>
                </Link>
              </li>
            ))}
          </ul>
        </Card>
        <Card>
          <CardHeader title="Needs attention" description="Recently changed configs with lint findings" icon={<AlertTriangle className="h-4 w-4" />} />
          {attention.length === 0 ? <p className="px-5 pb-5 text-[13px] text-ink-3">Nothing flagged in the latest changes.</p> : (
            <ul className="space-y-1 px-3 pb-4">
              {attention.slice(0, 8).map((r) => (
                <li key={r.mapping_nm + r.job_nm}><Link to={editHref(r)} className="flex items-center gap-3 rounded-lg px-2 py-2 hover:bg-sunken"><span className="min-w-0 flex-1 truncate font-mono text-[12.5px]">{r.mapping_nm}</span><HealthChips lint={r.lint} /></Link></li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  )
}
