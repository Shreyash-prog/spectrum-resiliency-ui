// Exception Handling as a flowing data network. Data moves along the lineage from inbound files, through
// loads, to deliveries; an exception breaks the flow at the product where it happens. The SVG is a picture
// of the same records listed in the table below it (the table is the accessible, exact view).
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { CircleAlert } from 'lucide-react'
import { DemoBadge, fmtN, StatusChip } from '@/features/so/common'
import { exceptionsOf, InvestigationPanel, ModuleHeader, SEV_STROKE, useLineage, useProducts, EvidenceNotice } from './shared'
import { Skeleton } from '@/components/ui/core'
import { cn } from '@/lib/utils'

const W = 1160, H = 520, PAD = 70

export function ExceptionFlowPage() {
  const prods = useProducts()
  const lin = useLineage()
  const [open, setOpen] = useState<string | null>(null)
  const [hover, setHover] = useState<string | null>(null)
  const layout = useMemo(() => {
    if (!lin.data || !prods.data) return null
    const byId = Object.fromEntries(prods.data.items.map((p) => [p.id, p]))
    const nodes = lin.data.nodes.filter((n) => n.kind !== 'consumer')
    const edges = lin.data.edges.filter((e) => !e.target.startsWith('consumer:'))
    const depth: Record<string, number> = {}
    const d = (id: string): number => {
      if (depth[id] != null) return depth[id]
      const n = nodes.find((x) => x.id === id)
      if (!n || n.kind === 'feed') return (depth[id] = 0)
      const ps = edges.filter((e) => e.target === id).map((e) => e.source)
      return (depth[id] = ps.length ? Math.max(...ps.map(d)) + 1 : 1)
    }
    nodes.forEach((n) => d(n.id))
    const maxD = Math.max(...Object.values(depth))
    const cols: Record<number, string[]> = {}
    nodes.forEach((n) => { (cols[depth[n.id]] ||= []).push(n.id) })
    const pos: Record<string, { x: number; y: number }> = {}
    Object.entries(cols).forEach(([c, ids]) => ids.forEach((id, i) => {
      pos[id] = { x: PAD + (Number(c) / Math.max(1, maxD)) * (W - PAD * 2 - 230), y: PAD + ((i + 0.5) / ids.length) * (H - PAD * 2) }
    }))
    return { nodes, edges, pos, byId, maxD }
  }, [lin.data, prods.data])
  const list = (prods.data?.items || []).flatMap((p) => exceptionsOf(p).map((x) => ({ ...x, p })))
  const labels = ['Inbound files', 'Loads', 'Downstream loads', 'Deliveries']
  return (
    <div className="space-y-6">
      <ModuleHeader n="M1" title="Exception flow" line="Where a load or delivery breaks, from inbound file to delivery."
        aside={prods.data?.source.startsWith('DEMO') ? <DemoBadge /> : undefined} />
      <EvidenceNotice q={prods} />
      <section className="so-panel relative overflow-hidden p-2" aria-label="Exception flow network">
        {prods.isError || lin.isError ? null : !layout ? <Skeleton className="h-[520px]" /> : (
          <div className="overflow-x-auto">
            <svg viewBox={`0 0 ${W} ${H}`} className="min-w-[860px] w-full" role="group" aria-label={`Exception flow network: ${list.length} exceptions across ${layout.nodes.length} flow nodes; details in the table below`}>
              <defs>
                <filter id="glow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="4" result="b" /><feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge></filter>
                <linearGradient id="edge" x1="0" x2="1"><stop offset="0" stopColor="#007BFF" stopOpacity=".25" /><stop offset="1" stopColor="#00D9FF" stopOpacity=".7" /></linearGradient>
              </defs>
              {Array.from({ length: layout.maxD + 1 }, (_, c) => (
                <text key={c} x={PAD + (c / Math.max(1, layout.maxD)) * (W - PAD * 2 - 230)} y={28} className="exc-col" fill="rgb(150 178 214)" fontSize="12" fontWeight="600">{labels[Math.min(c, labels.length - 1)]}</text>))}
              {layout.edges.map((e) => {
                const a = layout.pos[e.source], b = layout.pos[e.target]
                if (!a || !b) return null
                const srcBad = ['critical'].includes((layout.byId[e.source]?.severity) || (layout.nodes.find((n) => n.id === e.source)?.severity) || '')
                const path = `M${a.x},${a.y} C${(a.x + b.x) / 2},${a.y} ${(a.x + b.x) / 2},${b.y} ${b.x},${b.y}`
                const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2
                const lit = hover && (hover === e.source || hover === e.target)
                return (
                  <g key={e.source + e.target}>
                    <path d={path} fill="none" stroke={srcBad ? '#ff6374' : 'url(#edge)'} strokeOpacity={srcBad ? 0.45 : lit ? 1 : 0.7} strokeWidth={lit ? 2.4 : 1.6} />
                    {!srcBad && <path d={path} fill="none" stroke="#9feaff" strokeWidth="2.2" strokeLinecap="round" strokeDasharray="2 22" className="flow-dash" />}
                    {srcBad && <g transform={`translate(${mx},${my})`} aria-hidden><circle r="9" fill="#030B1D" stroke="#ff6374" strokeWidth="1.5" /><path d="M-4,-4 L4,4 M4,-4 L-4,4" stroke="#ff6374" strokeWidth="2" strokeLinecap="round" /></g>}
                  </g>)
              })}
              {layout.nodes.map((n) => {
                const p = layout.byId[n.id]
                const pos = layout.pos[n.id]
                const ex = p ? exceptionsOf(p) : []
                const sev = n.kind === 'feed' ? 'info' : (p?.dq_spike ? 'warning' : n.severity) || 'healthy'
                const c = SEV_STROKE[sev] || '#7aa9ff'
                const click = () => p && setOpen(n.id)
                return (
                  <g key={n.id}>
                  {ex.length > 0 && <circle cx={pos.x} cy={pos.y} r="22" fill="none" stroke={c} strokeWidth="1.5" className="exc-ring" pointerEvents="none" aria-hidden />}
                  <g transform={`translate(${pos.x},${pos.y})`} className={cn(p && 'cursor-pointer')} onClick={click} onMouseEnter={() => setHover(n.id)} onMouseLeave={() => setHover(null)}
                    role={p ? 'button' : undefined} tabIndex={p ? 0 : undefined} aria-label={p ? `${n.label}: ${p.status.toLowerCase()}${ex.length ? `, ${ex.map((x) => x.kind).join(', ')}` : ''}` : n.label}
                    onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); click() } }} data-sfx-hover="">
                    <circle r={n.kind === 'feed' ? 7 : 11} fill="#07152E" stroke={c} strokeWidth="2.5" filter="url(#glow)" />
                    <circle r={n.kind === 'feed' ? 2.5 : 4} fill={c} />
                    <text x="18" y="-4" className="exc-label" fill="#F4F8FF" fontSize="13" fontWeight="700">{n.label}</text>
                    <text x="18" y="12" className={ex.length ? `exc-sev-${sev}` : 'exc-sub'} fill={ex.length ? c : 'rgb(150 178 214)'} fontSize="11.5">{n.kind === 'feed' ? 'inbound file' : ex.length ? ex.map((x) => x.kind).join(' · ') : (p?.status || '').toLowerCase()}</text>
                    {ex.find((x) => x.count) && <g transform="translate(-10,-26)"><rect width="56" height="16" rx="8" fill={c} opacity=".18" /><text x="28" y="12" textAnchor="middle" className={`exc-sev-${sev}`} fill={c} fontSize="10.5" fontWeight="700">{fmtN(ex.find((x) => x.count)!.count)}</text></g>}
                  </g></g>)
              })}
            </svg>
          </div>)}
        <div className="flex flex-wrap gap-4 px-3 pb-2 text-[11.5px] text-ink-3">
          <span className="flex items-center gap-1.5"><span className="h-0.5 w-6 bg-[#00D9FF]" />data flowing</span>
          <span className="flex items-center gap-1.5"><span className="grid h-3.5 w-3.5 place-items-center rounded-full border border-[#ff6374] text-[9px] text-[#ff6374]">×</span>flow interrupted downstream of a failing product</span>
          <span className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-full border border-[#ffb547]" />pulsing ring = exception on that product</span>
        </div>
      </section>

      <section className="so-panel" aria-labelledby="exc-list">
        <div className="flex items-center justify-between border-b border-line px-4 py-3"><h2 id="exc-list" className="text-[14.5px] font-bold">Exception records</h2><span className="text-[12px] text-ink-3">{list.length} today</span></div>
        <div className="overflow-x-auto"><table className="w-full text-[13px]">
          <thead><tr className="text-left text-[12px]">{['Exception', 'Data product', 'Status', 'Detail', 'Count', ''].map((h) => <th key={h} scope="col" className="px-4 py-2 font-semibold">{h}</th>)}</tr></thead>
          <tbody>{list.map((x, i) => (
            <tr key={i} className="border-t border-line">
              <td className="px-4 py-2.5 font-semibold"><CircleAlert className="mr-1.5 inline h-4 w-4 st-warn" />{x.kind}</td>
              <td className="px-4 py-2.5"><Link className="hover:underline" to={`/products/${x.p.id}`}>{x.p.name}</Link><div className="font-mono text-[11px] text-ink-3">{x.p.target}</div></td>
              <td className="px-4 py-2.5"><StatusChip status={x.p.status} size="sm" /></td>
              <td className="px-4 py-2.5 text-[12.5px] text-ink-2">{x.detail}</td>
              <td className="px-4 py-2.5 tabular">{x.count != null ? fmtN(x.count) : '–'}</td>
              <td className="px-4 py-2.5"><button className="link cursor-pointer" onClick={() => setOpen(x.p.id)}>Investigate</button></td>
            </tr>))}</tbody></table></div>
      </section>
      <InvestigationPanel id={open} onClose={() => setOpen(null)} />
    </div>
  )
}
