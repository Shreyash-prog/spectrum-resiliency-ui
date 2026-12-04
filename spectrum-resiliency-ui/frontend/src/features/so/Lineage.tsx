import { useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Background, Controls, MarkerType, MiniMap, ReactFlow, type Edge, type Node } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { PageHeader } from '@/components/layout/Shell'
import { Skeleton } from '@/components/ui/core'
import { api } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { statusTone } from './common'

type LNode = { id: string; label: string; kind: string; status: string | null; severity: string | null; tier?: number; target?: string; domain?: string }

const COL: Record<string, number> = { feed: 0, table: 1, export: 3, consumer: 4 }

export function LineagePage() {
  const { env } = useEnv()
  const nav = useNavigate()
  const [sp] = useSearchParams()
  const focus = sp.get('focus')
  const [consumers, setConsumers] = useState(!!focus)
  const q = useQuery({ queryKey: ['so-lineage', env], queryFn: () => api<{ nodes: LNode[]; edges: { source: string; target: string }[] }>('/so/lineage') })
  const { nodes, edges } = useMemo(() => {
    if (!q.data) return { nodes: [] as Node[], edges: [] as Edge[] }
    const depth: Record<string, number> = {}
    const ups = (id: string): number => {
      if (depth[id] != null) return depth[id]
      const n = q.data.nodes.find((x) => x.id === id)
      if (!n) return 0
      if (n.kind === 'feed') return (depth[id] = 0)
      const parents = q.data.edges.filter((e) => e.target === id).map((e) => e.source)
      depth[id] = parents.length ? Math.max(...parents.map(ups)) + 1 : 1
      return depth[id]
    }
    // focus: highlight the node plus everything up- and downstream of it
    const related = new Set<string>()
    if (focus) {
      const walk = (id: string, dir: 'up' | 'down') => { if (related.has(id + dir)) return; related.add(id + dir); related.add(id)
        q.data.edges.filter((e) => (dir === 'down' ? e.source === id : e.target === id)).forEach((e) => walk(dir === 'down' ? e.target : e.source, dir)) }
      walk(focus, 'up'); walk(focus, 'down')
    }
    const byCol: Record<number, number> = {}
    const keep = (id: string) => !id.startsWith('consumer:') || consumers && (!focus || related.has(id))
    const ns: Node[] = q.data.nodes.filter((n) => keep(n.id)).map((n) => {
      const col = n.kind === 'consumer' ? 5 : n.kind === 'feed' ? 0 : Math.min(4, ups(n.id))
      const row = (byCol[col] = (byCol[col] ?? -1) + 1)
      const tone = n.status ? statusTone(n.status) : 'idle'
      const dim = focus && !related.has(n.id)
      return {
        id: n.id, position: { x: col * 250, y: row * 86 }, data: { label: (
          <div className="text-left">
            <div className="truncate text-[12px] font-bold">{n.label}</div>
            <div className="truncate text-[10.5px] opacity-75">{n.kind === 'consumer' ? 'consumer' : n.kind === 'feed' ? 'inbound file' : `${n.status?.toLowerCase()} · tier ${n.tier}`}</div>
          </div>) },
        style: { width: 210, borderRadius: 10, fontSize: 12, padding: 8, opacity: dim ? 0.3 : 1, background: n.kind === 'consumer' ? 'rgb(var(--sunken))' : 'rgb(var(--surface))', color: 'rgb(var(--ink))',
          border: `1.5px solid rgb(var(--st-${tone}) / ${n.kind === 'consumer' || n.kind === 'feed' ? 0.35 : 0.9})`, boxShadow: n.id === focus ? '0 0 0 4px rgb(var(--signal) / .35)' : undefined },
        ariaLabel: `${n.label}${n.status ? `, ${n.status}` : ''}`,
      }
    })
    const es: Edge[] = q.data.edges.filter((e) => keep(e.target)).map((e) => {
      const src = q.data.nodes.find((n) => n.id === e.source)
      const bad = src?.severity === 'critical'
      return { id: `${e.source}->${e.target}`, source: e.source, target: e.target, animated: bad, markerEnd: { type: MarkerType.ArrowClosed },
        style: { stroke: bad ? 'rgb(var(--st-crit))' : 'rgb(var(--line-strong))', strokeWidth: bad ? 2 : 1.2, opacity: focus && !(related.has(e.source) && related.has(e.target)) ? 0.2 : 1 } }
    })
    void COL
    return { nodes: ns, edges: es }
  }, [q.data, focus, consumers])
  return (
    <div className="space-y-4">
      <PageHeader title="Lineage and impact" description="How files, products and deliveries connect. Red edges carry a critical problem downstream." />
      <label className="flex w-fit items-center gap-2 rounded-lg bg-surface px-3 py-1.5 text-[13px] ring-1 ring-line"><input type="checkbox" checked={consumers} onChange={(e) => setConsumers(e.target.checked)} />Show consumers (dashboards, models, partners)</label>
      <div className="so-panel h-[calc(100vh-270px)] min-h-[520px] overflow-hidden" data-testid="lineage">
        {q.isLoading ? <Skeleton className="h-full w-full" /> :
          <ReactFlow nodes={nodes} edges={edges} fitView fitViewOptions={{ padding: 0.12 }} minZoom={0.3} nodesDraggable={false} onNodeClick={(_, n) => { if (!n.id.startsWith('consumer:') && !n.id.startsWith('feed-')) nav(`/products/${n.id}`) }}>
            <Background gap={22} color="rgb(var(--line))" />
            <MiniMap pannable zoomable nodeColor={(n) => String((n.style as { border?: string })?.border || '').replace('1.5px solid ', '')} />
            <Controls showInteractive={false} />
          </ReactFlow>}
      </div>
      <p className="text-[12px] text-ink-3">The node/edge model maps to OpenLineage datasets and jobs, so lineage from Informatica or the scheduler can be ingested later without changing this view.</p>
    </div>
  )
}
