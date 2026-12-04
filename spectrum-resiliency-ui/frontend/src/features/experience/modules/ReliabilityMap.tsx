// AI Data Reliability map: dependencies, health and risk. Risk is a stated rule over real states, not a
// model score: High = the product is failing and it feeds a Tier 1 product or an external party;
// Elevated = the product or something upstream of it is failing or warning; Normal otherwise.
import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Background, Controls, MarkerType, ReactFlow, type Edge, type Node } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { Sparkles } from 'lucide-react'
import { api } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { Button, Skeleton } from '@/components/ui/core'
import { openCopilot } from '@/features/so/copilotBus'
import { whyAsk } from '@/features/so/common'
import { DemoBadge, type Incident, StatusChip } from '@/features/so/common'
import { InvestigationPanel, ModuleHeader, SEV_STROKE, useLineage, useProducts, EvidenceNotice } from './shared'
import { usePersistentState } from '@/lib/persistentState'

type Risk = 'High' | 'Elevated' | 'Normal'

export function ReliabilityMapPage() {
  const lin = useLineage()
  const prods = useProducts()
  const { env } = useEnv()
  const inc = useQuery({ queryKey: ['so-incidents', env], queryFn: () => api<{ items: Incident[] }>('/so/incidents') })
  const [sel, setSel] = usePersistentState<string | null>('relmap.sel', 'contact-dictionary')
  const [open, setOpen] = usePersistentState<string | null>('relmap.open', null)
  const model = useMemo(() => {
    if (!lin.data || !prods.data) return null
    const nodes = lin.data.nodes
    const edges = lin.data.edges
    const byId = Object.fromEntries(prods.data.items.map((p) => [p.id, p]))
    const up = (id: string, acc = new Set<string>()): Set<string> => { edges.filter((e) => e.target === id).forEach((e) => { if (!acc.has(e.source)) { acc.add(e.source); up(e.source, acc) } }); return acc }
    const down = (id: string, acc = new Set<string>()): Set<string> => { edges.filter((e) => e.source === id).forEach((e) => { if (!acc.has(e.target)) { acc.add(e.target); down(e.target, acc) } }); return acc }
    const bad = (id: string) => ['critical', 'warning'].includes(byId[id]?.severity) || !!byId[id]?.dq_spike
    const risk: Record<string, { r: Risk; why: string }> = {}
    for (const n of nodes) {
      if (!byId[n.id]) continue
      const ds = [...down(n.id)]
      const tier1 = ds.some((d) => byId[d]?.tier === 1)
      const external = ds.some((d) => d.startsWith('consumer:') && /external/i.test(d))
      const failing = byId[n.id].severity === 'critical'
      const upBad = [...up(n.id)].filter(bad)
      if (failing && (tier1 || external)) risk[n.id] = { r: 'High', why: `failing and feeds ${tier1 ? 'a Tier 1 product' : ''}${tier1 && external ? ' and ' : ''}${external ? 'an external party' : ''}` }
      else if (bad(n.id) || upBad.length) risk[n.id] = { r: 'Elevated', why: bad(n.id) ? `${byId[n.id].status.toLowerCase()}${byId[n.id].dq_spike ? ' with a DQ spike' : ''}` : `upstream problem: ${upBad.map((u) => byId[u]?.name || u).join(', ')}` }
      else risk[n.id] = { r: 'Normal', why: 'healthy, and nothing upstream is failing' }
    }
    const depth: Record<string, number> = {}
    const dep = (id: string): number => { if (depth[id] != null) return depth[id]; const n = nodes.find((x) => x.id === id); if (!n || n.kind === 'feed') return (depth[id] = 0); if (n.kind === 'consumer') return (depth[id] = 5); const ps = edges.filter((e) => e.target === id).map((e) => e.source); return (depth[id] = ps.length ? Math.max(...ps.map(dep)) + 1 : 1) }
    nodes.forEach((n) => dep(n.id))
    const ups = sel ? up(sel) : new Set<string>(), downs = sel ? down(sel) : new Set<string>()
    const rows: Record<number, number> = {}
    const rn: Node[] = nodes.map((n) => {
      const d = depth[n.id]; const r = (rows[d] = (rows[d] ?? -1) + 1)
      const p = byId[n.id]
      const sev = n.kind === 'feed' ? 'info' : p?.dq_spike ? 'warning' : n.severity || 'healthy'
      const inPath = !sel || n.id === sel || ups.has(n.id) || downs.has(n.id)
      const rk = risk[n.id]?.r
      return { id: n.id, position: { x: d * 240, y: r * 92 }, ariaLabel: `${n.label}${p ? `, ${p.status.toLowerCase()}, risk ${rk}` : ''}`,
        data: { label: (<div className="text-left"><div className="truncate text-[12px] font-bold">{n.label}</div>
          <div className="mt-0.5 flex items-center gap-1.5 text-[10.5px] opacity-80">{p ? <><span>{p.status.toLowerCase()}</span><span>·</span><span>risk {rk?.toLowerCase()}</span></> : n.kind === 'feed' ? 'inbound file' : 'consumer'}</div></div>) },
        style: { width: 200, borderRadius: 12, padding: 9, fontSize: 12, color: '#F4F8FF', background: n.kind === 'consumer' ? 'rgb(5 16 38 / .85)' : 'rgb(7 21 46 / .9)',
          border: `1.5px solid ${n.kind === 'consumer' ? 'rgb(102 190 255 / .25)' : SEV_STROKE[sev]}`, opacity: inPath ? 1 : 0.58,
          boxShadow: n.id === sel ? '0 0 0 3px rgb(0 217 255 / .45), 0 0 30px rgb(0 217 255 / .35)' : rk === 'High' ? '0 0 22px rgb(255 99 116 / .45)' : undefined } }
    })
    const re: Edge[] = edges.map((e) => {
      const onPath = sel && ((ups.has(e.source) || e.source === sel) && (ups.has(e.target) || e.target === sel) || (downs.has(e.target) && (downs.has(e.source) || e.source === sel)))
      const brk = bad(e.source)
      return { id: e.source + e.target, source: e.source, target: e.target, animated: !!onPath, markerEnd: { type: MarkerType.ArrowClosed, color: brk ? '#ff6374' : '#00D9FF' },
        style: { stroke: brk ? '#ff6374' : '#00D9FF', strokeWidth: onPath ? 2.4 : 1.2, opacity: !sel || onPath ? 0.9 : 0.15 } }
    })
    const path = sel ? [...ups].filter((u) => byId[u] && bad(u)).concat(bad(sel) ? [sel] : []) : []
    return { rn, re, risk, byId, ups, downs, path }
  }, [lin.data, prods.data, sel])
  const p = sel && model ? model.byId[sel] : null
  const myInc = (inc.data?.items || []).filter((i) => i.product_id === sel && i.state !== 'CLOSED')
  return (
    <div className="space-y-5">
      <ModuleHeader n="M4" title="Reliability map" line="Health and risk for every dependency."
        aside={prods.data?.source.startsWith('DEMO') ? <DemoBadge /> : undefined} />
      <EvidenceNotice q={prods} />
      <div className="grid gap-5 xl:grid-cols-[1fr_380px]">
        <section className="so-panel h-[620px] overflow-hidden" aria-label="Dependency map" data-testid="reliability-map">
          {prods.isError || lin.isError ? null : !model ? <Skeleton className="h-full" /> : <ReactFlow nodes={model.rn} edges={model.re} fitView fitViewOptions={{ padding: 0.12 }} minZoom={0.3} nodesDraggable={false}
            onNodeClick={(_, n) => { if (model.byId[n.id]) setSel(n.id) }} onPaneClick={() => setSel(null)} colorMode="dark">
            <Background gap={24} color="rgb(102 190 255 / .12)" /><Controls showInteractive={false} /></ReactFlow>}
        </section>
        <aside className="so-panel p-5" aria-live="polite">
          {!p || !model ? <p className="text-[13px] text-ink-3">Select a data product on the map.</p> : <div className="space-y-4">
            <div><h2 className="text-[18px] font-extrabold tracking-[-0.02em]">{p.name}</h2><div className="mt-1 flex items-center gap-2"><StatusChip status={p.status} size="sm" /><span className="text-[12px] text-ink-3">Tier {p.tier} · {p.owner}</span></div></div>
            <div className="rounded-xl border border-white/10 p-3">
              <div className="text-[12px] text-ink-3">Risk</div>
              <div className="my-1"><span data-testid="risk-pill" data-glow={model.risk[p.id]?.r === 'High' ? 'crit' : model.risk[p.id]?.r === 'Elevated' ? 'warn' : 'ok'} className="inline-block rounded-full px-4 py-1 text-[20px] font-extrabold">{model.risk[p.id]?.r}</span></div>
              <div className="text-[12.5px] text-ink-2">{model.risk[p.id]?.why}</div>
            </div>
            <div><div className="mb-1 text-[12px] font-semibold text-ink-2">Failure path (upstream → here)</div>
              {model.path.length ? <ol className="space-y-1">{model.path.map((id, i) => <li key={id} className="flex items-center gap-2 text-[13px]"><span className="font-mono text-[11px] text-[#00D9FF]">{i + 1}</span>{model.byId[id].name}<span className="ml-auto"><StatusChip status={model.byId[id].status} size="sm" /></span></li>)}</ol> : <p className="text-[12.5px] text-ink-3">No failing product on the path to here.</p>}</div>
            <div><div className="mb-1 text-[12px] font-semibold text-ink-2">Blast radius ({model.downs.size})</div>
              <div className="flex flex-wrap gap-1.5">{[...model.downs].map((d) => <span key={d} className="rounded-full bg-white/5 px-2 py-0.5 text-[12px] text-ink-2">{model.byId[d]?.name || d.replace('consumer:', '')}</span>)}</div></div>
            {myInc.length > 0 && <div className="text-[12.5px]">Open incident: <a className="link" href={`/incidents/${myInc[0].incident_id}`}>{myInc[0].incident_id}</a></div>}
            <div className="flex flex-wrap gap-2"><Button size="sm" variant="primary" icon={<Sparkles className="h-4 w-4" />} onClick={() => openCopilot(whyAsk({ id: p.id, name: p.name }, { status: p.status ?? 'COMPLETED', severity: p.severity ?? undefined }))}>Ask why</Button>
              <Button size="sm" variant="secondary" onClick={() => setOpen(p.id)}>Investigate</Button></div>
            <details className="text-[12px] text-ink-3"><summary className="cursor-pointer">How risk is decided</summary><p className="mt-1">High: the product is failing and feeds a Tier 1 product or an external party. Elevated: the product, or anything upstream of it, is failing or has a DQ spike. Normal: otherwise. It is a rule over the status engine's results, not a model score.</p></details>
          </div>}
        </aside>
      </div>
      <InvestigationPanel id={open} onClose={() => setOpen(null)} />
    </div>
  )
}
