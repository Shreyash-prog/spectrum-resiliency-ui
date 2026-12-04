// File transfers as data rows: one row per delivery with its framework, status, business date, each destination's parts and done file,
// and the rows delivered. A row opens into the individual files. Nothing here is drawn as a lineage path.
import { Fragment, useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, CheckCircle2, ChevronRight, CircleAlert, FileWarning } from 'lucide-react'
import { DemoBadge, fmtN, StatusChip } from '@/features/so/common'
import { Button, EmptyState, Skeleton } from '@/components/ui/core'
import { ListBar, ListPager, nice, PAGE_SIZE, textMatch, useListParams, usePage } from '@/features/so/listing'
import { PeriodBar, usePeriod } from '@/features/so/period'
import { usePipeline } from '@/features/so/PipelineOverview'
import { InvestigationPanel, ModuleHeader, type ProductRow, useProducts, EvidenceNotice } from './shared'

type Dest = NonNullable<NonNullable<ProductRow['delivery']>['destinations']>[number]

const when = (iso?: string) => (iso ? new Date(iso).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '–')

/** Which framework runs the pipeline: the EH load, the Ora2S3 export, or both (one pipeline that loads a table and then exports it). */
export function FrameworkBadge({ fw }: { fw?: string }) {
  if (!fw) return null
  const both = fw === 'EH + Ora2S3'
  return (
    <span className="inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11.5px] font-semibold ring-1 ring-inset ring-line text-ink-2" data-testid="framework-badge" data-framework={fw}
      title={both ? 'This pipeline loads a table with the EH framework and exports it to S3 with the Ora2S3 framework' : fw === 'EH' ? 'Loaded by the EH framework' : 'Exported by the Ora2S3 framework'}>
      <span className="h-1.5 w-1.5 rounded-full" style={{ background: `rgb(var(--${both ? 'brand-500' : fw === 'EH' ? 'teal' : 'signal'}))` }} aria-hidden />{fw}
    </span>
  )
}

function DestChip({ d }: { d: Dest }) {
  const ok = d.complete, bad = d.failed > 0
  const tone = ok ? 'ok' : bad ? 'bad' : 'warn'
  const Icon = ok ? CheckCircle2 : bad ? CircleAlert : AlertTriangle
  return (
    <span className="inline-flex items-center gap-1 whitespace-nowrap rounded-lg px-2 py-0.5 text-[12px] font-semibold ring-1 ring-inset" data-testid="dest-chip" data-complete={ok} data-glow={ok ? 'ok' : bad ? 'crit' : 'warn'}
      style={{ background: `rgb(var(--${tone}) / .10)`, ['--tw-ring-color' as string]: `rgb(var(--${tone}) / .35)`, color: `rgb(var(--${tone}))` }}
      title={`${d.parts} of ${d.expected_parts} parts, done file ${d.done_file ? 'written' : 'not written'}${d.failed ? `, ${d.failed} failed upload${d.failed > 1 ? 's' : ''}` : ''}`}>
      <Icon className="h-3.5 w-3.5" aria-hidden />{d.name}<span className="font-mono text-[11.5px] opacity-90">{d.parts}/{d.expected_parts}</span>{d.done_file ? <span>done</span> : <span>no done</span>}
    </span>
  )
}

export function ExportsPage() {
  const prods = useProducts()
  const { period } = usePeriod()
  const pipe = usePipeline()
  const [open, setOpen] = useState<string | null>(null)
  const [expanded, setExpanded] = useState<string | null>(null)
  const lp = useListParams()
  const text = lp.get('q'), status = lp.get('status'), domain = lp.get('domain'), fwf = lp.get('framework')
  const all = prods.data?.items || []
  const byId = new Map(all.map((p) => [p.id, p]))
  const allExports = all.filter((p) => p.kind === 'export')
  const exports = allExports.filter((p) => textMatch(text, p.name, p.target, p.owner, p.id, p.delivery?.bucket) && (!status || p.status === status) && (!domain || p.domain === domain) && (!fwf || p.framework === fwf))
  const opts = (f: (p: ProductRow) => string | undefined) => [...new Set(allExports.map(f).filter((v): v is string => !!v))].sort()
  const pg = usePage(exports, lp.page, (n) => lp.set('page', String(n)))
  const zero = allExports.filter((p) => !p.delivery?.files.length)
  const gaps = allExports.filter((p) => p.delivery?.files.length && p.delivery.destinations?.some((d) => !d.complete))
  return (
    <div className="space-y-5">
      <ModuleHeader n="M2" title="File transfers" line="One row per delivery: framework, destinations, done file."
        aside={<div className="flex items-center gap-2">{prods.data?.source.startsWith('DEMO') && <DemoBadge />}<Link to="/configs/s3" className="link text-[12.5px]">S3 export configurations</Link></div>} />
      <PeriodBar note={period.key === '24h' ? `Deliveries for ${prods.data?.items.find((p) => p.kind === 'export')?.business_dt || 'today'}` : undefined} />
      <EvidenceNotice q={prods} />
      {period.key !== '24h' && pipe.data && (() => {
        const ids = new Set(allExports.map((p) => p.id))
        const rows = pipe.data.products.filter((p) => ids.has(p.id))
        return rows.length > 0 && (
          <section className="so-panel overflow-hidden" data-testid="transfer-period">
            <header className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3"><h2 className="text-[15px] font-bold text-ink">Deliveries over the period</h2><span className="text-[12.5px] text-ink-3">{pipe.data.period.label}, worst compliance first</span></header>
            <div className="overflow-x-auto"><table className="w-full min-w-[760px] text-left text-[12.5px]">
              <thead><tr className="text-[11px] uppercase tracking-wide text-ink-3">{['Transfer', 'Framework', 'SLO', 'Days due', 'Compliance', 'Breached', 'Delayed', 'Rows delivered'].map((h) => <th key={h} className="px-3 py-2 font-semibold">{h}</th>)}</tr></thead>
              <tbody>{rows.map((p) => (
                <tr key={p.id} className="border-t border-line" data-testid={`transfer-period-${p.id}`}>
                  <td className="px-3 py-2.5 font-semibold text-ink">{p.name}</td><td className="px-3 py-2.5"><FrameworkBadge fw={p.framework} /></td><td className="px-3 py-2.5 text-ink-2">{p.slo_label}</td><td className="px-3 py-2.5 tabular">{p.days_due}</td>
                  <td className="px-3 py-2.5"><div className="flex items-center gap-2"><div className="h-2.5 w-24 overflow-hidden rounded-full bg-sunken ring-1 ring-line clay-track"><div className="h-full rounded-full" style={{ width: `${p.slo_pct}%`, background: `rgb(var(${p.slo_pct >= 98 ? '--ok' : p.slo_pct >= 90 ? '--warn' : '--bad'}))` }} /></div><span className="font-semibold tabular">{p.slo_pct}%</span></div></td>
                  <td className="px-3 py-2.5 tabular">{p.breached ? <span data-glow="crit" className="px-2 py-0.5 text-[11px]">{p.breached}</span> : '0'}</td>
                  <td className="px-3 py-2.5 tabular">{p.delayed ? <span data-glow="warn" className="px-2 py-0.5 text-[11px]">{p.delayed}</span> : '0'}</td>
                  <td className="px-3 py-2.5 tabular text-ink-2">{fmtN(p.records)}</td>
                </tr>))}</tbody></table></div>
          </section>)
      })()}
      {prods.data && allExports.length === 0 && (
        <div role="status" data-testid="no-transfers" className="so-panel flex items-start gap-3 p-4" style={{ background: 'rgb(var(--warn) / .10)', boxShadow: 'inset 0 0 0 1px rgb(var(--warn) / .45)' }}>
          <FileWarning className="mt-0.5 h-5 w-5 shrink-0" style={{ color: 'rgb(var(--warn))' }} aria-hidden />
          <div><p className="text-[14px] font-bold text-ink">0 file transfers</p>
            <p className="mt-0.5 text-[13px] text-ink-2">No exports in this environment, so nothing is being checked.</p></div>
        </div>)}
      {prods.data && allExports.length > 0 && (zero.length > 0 || gaps.length > 0) && (
        <div role="status" data-testid="transfer-warning" className="so-panel flex items-start gap-3 p-3.5" style={{ background: 'rgb(var(--warn) / .10)', boxShadow: 'inset 0 0 0 1px rgb(var(--warn) / .45)' }}>
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0" style={{ color: 'rgb(var(--warn))' }} aria-hidden />
          <p className="text-[13px] text-ink-2"><b className="text-ink">{zero.length ? `${zero.length} transfer${zero.length > 1 ? 's' : ''} with 0 files today` : ''}{zero.length && gaps.length ? ' and ' : ''}{gaps.length ? `${gaps.length} with a missing part or done file` : ''}.</b></p>
        </div>)}
      {prods.data && allExports.length > 0 && <div className="so-panel"><ListBar q={text} onQ={(v) => lp.set('q', v)} placeholder="Search by name, destination or owner" get={lp.get} set={lp.set} count={exports.length} total={allExports.length}
        filters={[{ key: 'status', label: 'Status', all: 'Any status', options: opts((p) => p.status), format: nice }, { key: 'framework', label: 'Framework', all: 'Any framework', options: opts((p) => p.framework) }, { key: 'domain', label: 'Domain', options: opts((p) => p.domain) }]} /></div>}
      {prods.isError ? null : !prods.data ? <Skeleton className="h-64" /> : exports.length === 0 && allExports.length > 0 ? <EmptyState title="No transfers match" body="Change the search or a filter." action={<Button onClick={() => lp.clear()}>Clear filters</Button>} /> : exports.length > 0 && (
        <div className="so-panel overflow-x-auto" data-testid="transfer-table">
          <table className="w-full min-w-[900px] text-left text-[13px]">
            <thead><tr className="text-[11.5px] uppercase tracking-wide text-ink-3">
              <th className="w-8 px-3 py-2.5" aria-label="Open" /><th className="px-3 py-2.5 font-semibold">Transfer</th><th className="px-3 py-2.5 font-semibold">Framework</th><th className="px-3 py-2.5 font-semibold">Status</th>
              <th className="px-3 py-2.5 font-semibold">Business date</th><th className="px-3 py-2.5 font-semibold">Destinations</th><th className="px-3 py-2.5 text-right font-semibold">Rows</th><th className="px-3 py-2.5 font-semibold">Last file</th>
            </tr></thead>
            <tbody>
              {pg.slice.map((p) => {
                const dv = p.delivery, files = dv?.files || [], none = !files.length
                const last = files.map((f) => f.at).sort().pop()
                const mate = p.framework_partner ? byId.get(p.framework_partner) : undefined
                const isOpen = expanded === p.id
                return (
                  <Fragment key={p.id}>
                    <tr data-testid={`transfer-${p.id}`} data-zero={none} className="border-t border-line align-top" style={none ? { background: 'rgb(var(--warn) / .08)' } : undefined}>
                      <td className="px-3 py-3"><button type="button" aria-expanded={isOpen} aria-label={`${isOpen ? 'Hide' : 'Show'} files of ${p.name}`} onClick={() => setExpanded(isOpen ? null : p.id)} disabled={none}
                        className="grid h-6 w-6 place-items-center rounded-md text-ink-3 hover:bg-hover disabled:opacity-30 cursor-pointer"><ChevronRight className={`h-4 w-4 transition-transform ${isOpen ? 'rotate-90' : ''}`} aria-hidden /></button></td>
                      <td className="px-3 py-3"><div className="font-semibold text-ink">{p.name}</div><div className="max-w-[300px] truncate font-mono text-[11.5px] text-ink-3" title={dv ? `${dv.bucket}/${dv.prefix}` : p.target}>{dv ? `${dv.bucket}/${dv.prefix}` : p.target}</div>
                        <button className="link mt-1 text-[12.5px] cursor-pointer" onClick={() => setOpen(p.id)}>Investigate</button></td>
                      <td className="px-3 py-3"><FrameworkBadge fw={p.framework} />
                        {mate && <div className="mt-1 text-[11.5px] text-ink-3">EH load: <StatusChip status={mate.status} size="sm" /></div>}</td>
                      <td className="px-3 py-3"><StatusChip status={p.status} size="sm" />
                        {none && <div className="mt-1 inline-flex items-center gap-1 text-[12px] font-semibold" style={{ color: 'rgb(var(--warn))' }}><AlertTriangle className="h-3.5 w-3.5" aria-hidden />0 files</div>}</td>
                      <td className="px-3 py-3 tabular text-ink-2">{p.business_dt || '–'}</td>
                      <td className="px-3 py-3"><div className="flex flex-wrap gap-1.5">{dv?.destinations?.length ? dv.destinations.map((d) => <DestChip key={d.name} d={d} />) : <span className="text-ink-3">{none ? 'nothing delivered' : '–'}</span>}</div>
                        {p.reasons.filter((r) => !/rows delivered/.test(r)).length > 0 && <p className="mt-1.5 max-w-[420px] text-[12px] text-ink-2">{p.reasons.filter((r) => !/rows delivered/.test(r)).join('. ')}</p>}</td>
                      <td className="px-3 py-3 text-right tabular font-semibold">{dv ? fmtN(dv.rows_excl_header) : '–'}{dv?.source_rows != null && <div className="text-[11.5px] font-normal text-ink-3">source {fmtN(dv.source_rows)}</div>}</td>
                      <td className="px-3 py-3 text-ink-2 whitespace-nowrap">{when(last)}</td>
                    </tr>
                    {isOpen && (
                      <tr className="border-t border-line bg-sunken" data-testid={`transfer-files-${p.id}`}><td /><td colSpan={7} className="px-3 py-3">
                        <table className="w-full text-[12.5px]"><thead><tr className="text-left text-[11.5px] uppercase tracking-wide text-ink-3"><th className="py-1 pr-3 font-semibold">Destination</th><th className="py-1 pr-3 font-semibold">File</th><th className="py-1 pr-3 font-semibold">Part</th><th className="py-1 pr-3 text-right font-semibold">Rows</th><th className="py-1 font-semibold">Delivered</th></tr></thead>
                          <tbody>{files.map((f, i) => (
                            <tr key={`${f.destination}-${f.key}-${i}`} className="border-t border-line/60">
                              <td className="py-1.5 pr-3">{f.destination || '–'}</td><td className="py-1.5 pr-3 font-mono text-[12px]">{f.key}</td>
                              <td className="py-1.5 pr-3">{f.done ? 'done file' : f.failed ? <span style={{ color: 'rgb(var(--bad))' }}>failed</span> : `part ${f.part}`}</td>
                              <td className="py-1.5 pr-3 text-right tabular">{f.done || f.failed ? '' : fmtN(f.rows)}{f.done && f.rows ? <span className="text-ink-3">total {fmtN(f.rows)}</span> : null}</td><td className="py-1.5 whitespace-nowrap">{when(f.at)}</td>
                            </tr>))}</tbody></table>
                      </td></tr>)}
                  </Fragment>)
              })}
            </tbody>
          </table>
        </div>)}
      {pg.total > PAGE_SIZE && <div className="so-panel"><ListPager page={pg.page} pages={pg.pages} total={pg.total} onPage={(n) => lp.set('page', String(n))} label="transfers" /></div>}
      <InvestigationPanel id={open} onClose={() => setOpen(null)} />
    </div>
  )
}
