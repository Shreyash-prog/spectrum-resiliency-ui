/* eslint-disable @typescript-eslint/no-explicit-any */
// Pipeline builder: draft EH loads, Ora2S3 exports and S3 copies together, see
// how they connect (table -> EH -> table -> export -> S3 -> copy) as a live flow
// diagram, then insert every new config across frameworks in one transaction.
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { motion, useReducedMotion } from 'framer-motion'
import {
  CheckCircle2, Cloud, Info, MousePointerClick, Pencil, CloudUpload, Copy, Database, Download, ExternalLink, FileJson, FlaskConical, GitBranch, Plus, Rocket, ShieldCheck,
  Sparkles, Table2, Trash2, Workflow, AlertTriangle, X,
} from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import { getPath, setPath } from '@/lib/paths'
import { applyDerivations, detectFramework, seedConfig, type Fw, type Identity, type Registry } from '@/lib/registry'
import { script } from '@/lib/sqlgen'
import { cn, downloadText, stamp } from '@/lib/utils'
import { Badge, Button, Card, EmptyState, Select, Switch, Textarea, Tip } from '@/components/ui/core'
import { CodeEditor } from '@/components/ui/extras'
import { ConfirmDialog, Drawer, Modal } from '@/components/ui/overlay'
import { PageHeader } from '@/components/layout/Shell'
import { ConfigPicker } from './ConfigPicker'
import { ConfigFormDrawer } from './ConfigForm'
import { BatchTestDrawer, InsertGateBanner, TestRunDrawer, useInsertGate } from './TestRun'
import { editHref, useConfigList, useRegistry, type DqParse, type FullConfig } from './hooks'

type Kind = 'eh' | 't2s3' | 's2s'
type PNode = { id: string; kind: Kind; origin: 'new' | 'existing'; ident: Identity; cfg: any; connection?: string; inserted?: boolean }
const fwOf = (k: Kind): Fw => (k === 'eh' ? 'eh' : 's3')
const KIND: Record<Kind, { label: string; short: string; icon: ReactNode; tone: string; dot: string }> = {
  eh: { label: 'EH load', short: 'EH', icon: <ShieldCheck className="h-4 w-4" />, tone: 'text-brand-700 bg-brand-50 ring-brand-500/30 dark:text-brand-400', dot: '#1A8BEA' },
  t2s3: { label: 'Files export', short: 'Ora2S3', icon: <CloudUpload className="h-4 w-4" />, tone: 'text-teal-800 bg-teal-500/10 ring-teal-500/30 dark:text-teal-300', dot: '#14B8A6' },
  s2s: { label: 'S3 copy', short: 'S3→S3', icon: <Copy className="h-4 w-4" />, tone: 'text-sky-700 bg-sky-500/10 ring-sky-500/30 dark:text-sky-300', dot: '#0E9AA7' },
}
const ANCHOR: Record<Kind, string> = { eh: 'target.table', t2s3: 'table_to_s3_config.source.table', s2s: 's3_to_s3_config.source_s3.s3_path' }

// --------------------------------------------------------------------------- drafting

function draft(reg: Registry, kind: Kind, anchor: string, loadType: string, extra?: (cfg: any) => any): { cfg: any; ident: Identity } {
  const fw = reg.frameworks[fwOf(kind)]
  const preset = fw.presets.find((p) => p.id === (kind === 'eh' ? (loadType === 'M' ? 'eh_hist' : 'eh_inc') : kind === 't2s3' ? 'txt_bi' : 's3_copy'))
  let cfg = seedConfig(fw, reg, preset)
  if (kind === 's2s') cfg.mode = 'S3_TO_S3'
  cfg = setPath(cfg, kind === 'eh' ? 'load.type' : kind === 't2s3' ? 'table_to_s3_config.load.type' : 's3_to_s3_config.load.type', kind === 's2s' ? 'M' : loadType)
  if (anchor) cfg = setPath(cfg, ANCHOR[kind], anchor)
  if (extra) cfg = extra(cfg)
  const d = applyDerivations(fw, reg, cfg, { workflow_nm: '', mapping_nm: '', job_nm: '', subject_area: 'CHARTER', is_active: 'Y' }, new Set())
  return { cfg: d.cfg, ident: Object.assign({ workflow_nm: '', mapping_nm: '', job_nm: '', subject_area: 'CHARTER', is_active: 'Y' }, d.identity) as Identity }
}

async function suggestDq(cfg: any): Promise<string | undefined> {
  try {
    const s = await api<{ suggestions: any[] }>('/metadata/recommendations', { query: { schema: cfg.source?.schema, table: cfg.source?.table } })
    const rules = s.suggestions.filter((x) => x.confidence >= 0.7).map((x) => ({ rule_id: x.rule_id, column: x.column, columns: x.columns, values: x.values }))
    if (!rules.length) return undefined
    const b = await api<{ dq_sql: string; parse: DqParse }>('/studio/dq/build', { body: { structure: { source_schema: cfg.source.schema, source_table: cfg.source.table, src_alias: 'A', window_column: cfg.target?.partition_key || 'SNAPSHOT_DT' }, rules } })
    return b.dq_sql
  } catch { return undefined }
}

// --------------------------------------------------------------------------- graph

type GNode = { id: string; col: number; label: string; sub?: string; kind: Kind | 'table' | 'dest'; job?: PNode }
type GEdge = { from: string; to: string }
const COLS = ['Source tables', 'EH loads', 'Warehouse tables', 'Files exports', 'S3 destinations', 'S3 copies', 'Copy targets']
const COL_HELP = [
  'Staging tables (usually *_INT) that the EH load reads from.',
  'Exception-handling jobs: run DQ checks, send bad rows to an error table, load good rows.',
  'Tables the EH load writes - and that a files export can read from.',
  'Ora2S3 jobs: extract a table to a file, compress/encrypt it, upload it.',
  'S3 buckets/folders the files land in.',
  'S3-to-S3 jobs that copy files on to another bucket.',
  'Where the copies end up.',
]

function chainOf(id: string, edges: GEdge[]): Set<string> {
  const out = new Set([id])
  const walk = (dir: 'up' | 'down', from: string) => {
    for (const e of edges) {
      const [a, b] = dir === 'down' ? [e.from, e.to] : [e.to, e.from]
      if (a === from && !out.has(b)) { out.add(b); walk(dir, b) }
    }
  }
  walk('down', id); walk('up', id)
  return out
}

function fqTable(schema?: string, table?: string) { return schema && table ? `${schema}.${table}`.toUpperCase() : table ? String(table).toUpperCase() : '' }
const normS3 = (p?: string) => String(p || '').replace(/\/+$/, '').toLowerCase()
/** "cx-prod · account" from s3://bucket/data/bi/account/incremental */
const destLabel = (name: string | undefined, path: string) => {
  const segs = String(path).replace(/^s3:\/\//, '').split('/').filter(Boolean)
  const ent = [...segs].reverse().find((x) => !/^(incremental|history|hist|inc|daily|data|bi|prd|prod)$/i.test(x) && x !== segs[0])
  return ent ? `${name || 'S3'} · ${ent}` : name || 'S3'
}

function buildGraph(nodes: PNode[]) {
  const g = new Map<string, GNode>()
  const edges: GEdge[] = []
  const add = (n: GNode) => { if (!g.has(n.id)) g.set(n.id, n); return n.id }
  const edge = (a: string, b: string) => { if (!edges.some((e) => e.from === a && e.to === b)) edges.push({ from: a, to: b }) }
  const order = [...nodes].sort((a, b) => ({ eh: 0, t2s3: 1, s2s: 2 }[a.kind] - { eh: 0, t2s3: 1, s2s: 2 }[b.kind]))
  for (const n of order) {
    const c = n.cfg
    if (n.kind === 'eh') {
      const src = fqTable(getPath(c, 'source.schema'), getPath(c, 'source.table'))
      const tgt = fqTable(getPath(c, 'target.schema'), getPath(c, 'target.table'))
      const j = add({ id: n.id, col: 1, label: n.ident.mapping_nm || 'New EH load', sub: n.ident.job_nm, kind: 'eh', job: n })
      if (src) edge(add({ id: `t:${src}`, col: 0, label: src.split('.').pop()!, sub: src, kind: 'table' }), j)
      if (tgt) edge(j, add({ id: `t:${tgt}`, col: 2, label: tgt.split('.').pop()!, sub: tgt, kind: 'table' }))
    } else if (n.kind === 't2s3') {
      const src = String(getPath(c, 'table_to_s3_config.source.table') || '').toUpperCase()
      const j = add({ id: n.id, col: 3, label: n.ident.mapping_nm || 'New export', sub: n.ident.job_nm, kind: 't2s3', job: n })
      if (src) edge(add({ id: `t:${src}`, col: 2, label: src.split('.').pop()!, sub: src, kind: 'table' }), j)
      for (const d of getPath(c, 'table_to_s3_config.target.destinations') || []) {
        if (!d?.s3_path) continue
        edge(j, add({ id: `d:${normS3(d.s3_path)}`, col: 4, label: destLabel(d.name, d.s3_path), sub: d.s3_path, kind: 'dest' }))
      }
    } else {
      const src = getPath(c, 's3_to_s3_config.source_s3.s3_path')
      const j = add({ id: n.id, col: 5, label: n.ident.mapping_nm || 'New S3 copy', sub: n.ident.job_nm, kind: 's2s', job: n })
      if (src) edge(add({ id: `d:${normS3(src)}`, col: 4, label: destLabel(getPath(c, 's3_to_s3_config.source_s3.aws_profile'), src), sub: src, kind: 'dest' }), j)
      for (const d of getPath(c, 's3_to_s3_config.target.destinations') || []) {
        if (!d?.s3_path) continue
        edge(j, add({ id: `c:${normS3(d.s3_path)}`, col: 6, label: destLabel(d.name, d.s3_path), sub: d.s3_path, kind: 'dest' }))
      }
    }
  }
  return { nodes: [...g.values()], edges }
}

const W = 176, H = 66, GX = 40, GY = 16, PAD = 20, HEAD = 34

function layout(nodes: GNode[]) {
  const used = [...new Set(nodes.map((n) => n.col))].sort((a, b) => a - b)
  const colX = new Map(used.map((c, i) => [c, PAD + i * (W + GX)]))
  const pos = new Map<string, { x: number; y: number }>()
  let maxRows = 0
  for (const c of used) {
    const inCol = nodes.filter((n) => n.col === c)
    maxRows = Math.max(maxRows, inCol.length)
    inCol.forEach((n, i) => pos.set(n.id, { x: colX.get(c)!, y: HEAD + PAD + i * (H + GY) }))
  }
  return { used, colX, pos, width: PAD * 2 + used.length * W + Math.max(0, used.length - 1) * GX, height: HEAD + PAD * 2 + maxRows * (H + GY) - GY }
}

function FlowCanvas({ nodes, edges, status, selected, onSelect, flowing, onQuickAdd, onRemove }: {
  nodes: GNode[]; edges: GEdge[]; status: (n: GNode) => 'ok' | 'bad' | 'pending' | 'exists' | 'done' | null
  selected?: string; onSelect: (n: GNode) => void; flowing: boolean; onQuickAdd: (n: GNode) => void; onRemove: (id: string) => void
}) {
  const reduce = useReducedMotion()
  const L = layout(nodes)
  const [hover, setHover] = useState<string | null>(null)
  const focus = hover || selected || null
  const chain = useMemo(() => (focus ? chainOf(focus, edges) : null), [focus, edges])
  const lit = (id: string) => !chain || chain.has(id)
  const path = (e: GEdge) => {
    const a = L.pos.get(e.from), b = L.pos.get(e.to)
    if (!a || !b) return ''
    const x1 = a.x + W, y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2, mx = (x1 + x2) / 2
    return `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`
  }
  return (
    <div className="overflow-x-auto scroll-thin" data-testid="pipeline-canvas">
      <div className="relative" style={{ width: L.width, height: L.height, minWidth: '100%' }}>
        {L.used.map((c) => (
          <div key={c} className="absolute flex items-center gap-1 text-[12px] font-semibold text-ink-2" style={{ left: L.colX.get(c), top: PAD - 6, width: W }}>
            <span className="h-1.5 w-1.5 rounded-full bg-gradient-to-r from-brand-500 to-sky-500" />{COLS[c]}
            <Tip text={COL_HELP[c]}><Info className="h-3.5 w-3.5 text-ink-3" aria-label={COL_HELP[c]} /></Tip>
          </div>
        ))}
        <svg className="pointer-events-none absolute inset-0" width={L.width} height={L.height} aria-hidden>
          <defs>
            <linearGradient id="flow" x1="0" x2="1"><stop offset="0" stopColor="#1A8BEA" /><stop offset="1" stopColor="#14B8A6" /></linearGradient>
            <filter id="glow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="2.5" result="b" /><feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge></filter>
          </defs>
          {edges.map((e, i) => {
            const d = path(e)
            if (!d) return null
            return (
              <g key={`${e.from}>${e.to}`} opacity={chain && !(chain.has(e.from) && chain.has(e.to)) ? 0.15 : 1} style={{ transition: 'opacity .2s' }}>
                <path d={d} fill="none" strokeWidth="2" className="stroke-line" />
                <path d={d} fill="none" stroke="url(#flow)" strokeWidth="2.5" strokeLinecap="round" strokeDasharray="7 11" opacity={0.9} filter="url(#glow)"
                  style={reduce ? undefined : { animation: `dash-flow ${flowing ? 0.6 : 1.6}s linear infinite` }} />
                {!reduce && [0, 1].map((k) => (
                  <circle key={k} r="3.2" fill="#38BDF8" filter="url(#glow)">
                    <animateMotion dur={`${flowing ? 1.1 : 2.8}s`} repeatCount="indefinite" path={d} begin={`${(i * 0.37 + k * (flowing ? 0.55 : 1.4)) % 2.8}s`} />
                  </circle>
                ))}
              </g>
            )
          })}
        </svg>
        {nodes.map((n, i) => {
          const p = L.pos.get(n.id)!
          const st = status(n)
          const job = n.kind === 'eh' || n.kind === 't2s3' || n.kind === 's2s'
          const meta = job ? KIND[n.kind as Kind] : null
          return (
            <motion.div key={n.id} className="absolute" style={{ left: p.x, top: p.y, width: W, height: H }}
              initial={reduce ? false : { opacity: 0, y: 8 }} animate={{ opacity: lit(n.id) ? 1 : 0.3, y: 0 }}
              transition={{ duration: 0.25, delay: chain ? 0 : Math.min(i * 0.03, 0.3), ease: [0.2, 0.8, 0.2, 1] }}
              onMouseEnter={() => setHover(n.id)} onMouseLeave={() => setHover(null)}>
            <button type="button" onClick={() => onSelect(n)} data-testid={`pnode-${n.kind}`}
              className={cn('relative flex h-full w-full items-center gap-2.5 rounded-xl border bg-surface px-3 text-left shadow-card transition-all hover:-translate-y-0.5 hover:shadow-lift cursor-pointer',
                selected === n.id ? 'border-brand-500 ring-4 ring-brand-500/20' : st === 'bad' ? 'border-bad/50' : st === 'done' ? 'border-ok/50' : 'border-line',
                !job && 'bg-sunken/70')}>
              <span className={cn('grid h-9 w-9 shrink-0 place-items-center rounded-lg ring-1 ring-inset', meta ? meta.tone : n.kind === 'table' ? 'bg-surface text-ink-2 ring-line' : 'bg-amber-500/10 text-amber-600 ring-amber-500/30')}>
                {meta ? meta.icon : n.kind === 'table' ? <Table2 className="h-4 w-4" /> : <Cloud className="h-4 w-4" />}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate font-mono text-[12px] font-semibold" title={n.label}>{n.label}</span>
                <span className="block truncate text-[12px] text-ink-3" title={n.sub}>{n.sub || (meta ? meta.label : '')}</span>
              </span>
              {st && (
                <span className={cn('absolute -right-1.5 -top-1.5 grid h-5 w-5 place-items-center rounded-full ring-2 ring-surface',
                  st === 'ok' ? 'bg-ok text-white' : st === 'bad' ? 'bg-bad text-white' : st === 'done' ? 'bg-ok text-white' : st === 'exists' ? 'bg-ink-3 text-white' : 'bg-sunken text-ink-3')}
                  title={{ ok: 'Valid - ready to insert', bad: 'Has errors', pending: 'Checking…', exists: 'Already in the database', done: 'Inserted' }[st]}>
                  {st === 'bad' ? <AlertTriangle className="h-3 w-3" /> : st === 'exists' ? <Database className="h-2.5 w-2.5" /> : st === 'pending' ? <span className="h-1.5 w-1.5 rounded-full bg-ink-3" /> : <CheckCircle2 className="h-3 w-3" />}
                </span>
              )}
            </button>
            {n.job?.origin === 'new' && !n.job.inserted && (
              <button type="button" onClick={() => onRemove(n.id)} title="Remove this draft" aria-label={`Remove ${n.label}`} data-testid="pnode-remove"
                className="absolute -left-1.5 -top-1.5 z-10 grid h-6 w-6 place-items-center rounded-full border border-line bg-surface text-ink-2 shadow-card hover:bg-bad hover:text-white cursor-pointer">
                <X className="h-3.5 w-3.5" />
              </button>
            )}
            {(n.col === 2 || n.col === 4) && (
              <button type="button" onClick={() => onQuickAdd(n)} title={n.col === 2 ? 'Add a files export for this table' : 'Add an S3 copy from here'} aria-label={n.col === 2 ? `Add a files export for ${n.label}` : `Add an S3 copy from ${n.label}`}
                data-testid={`quick-add-${n.col === 2 ? 'export' : 'copy'}`}
                className="absolute -right-3 top-1/2 z-10 grid h-6 w-6 -translate-y-1/2 place-items-center rounded-full bg-gradient-to-br from-sky-500 to-teal-500 text-white shadow-lift transition-transform hover:scale-110 cursor-pointer">
                <Plus className="h-3.5 w-3.5" />
              </button>
            )}
            </motion.div>
          )
        })}
      </div>
    </div>
  )
}

// --------------------------------------------------------------------------- page

export function PipelinePage() {
  const nav = useNavigate()
  const qc = useQueryClient()
  const { env, metadataConnections } = useEnv()
  const { can } = useAuth()
  const { data: reg } = useRegistry()
  const { data: list } = useConfigList('all')
  const [nodes, setNodes] = useState<PNode[]>([])
  const [tables, setTables] = useState('')
  const [withEh, setWithEh] = useState(true)
  const [withExport, setWithExport] = useState(true)
  const [withCopy, setWithCopy] = useState(false)
  const [loadType, setLoadType] = useState('A')
  const [suggest, setSuggest] = useState(true)
  const [building, setBuilding] = useState(false)
  const [picking, setPicking] = useState(false)
  const [sel, setSel] = useState<string | undefined>()
  const [json, setJson] = useState<{ id: string; text: string; err?: string } | null>(null)
  const [testing, setTesting] = useState<PNode | null>(null)
  const [testAll, setTestAll] = useState(false)
  const [formNode, setFormNode] = useState<PNode | null>(null)
  const formValue = useMemo(() => (formNode ? { cfg: formNode.cfg, ident: formNode.ident, pins: new Set<string>(['@workflow_nm', '@mapping_nm', '@job_nm'].filter(() => formNode.origin === 'existing')) } : null), [formNode])
  const [confirm, setConfirm] = useState(false)
  const [inserting, setInserting] = useState(false)
  const [conn, setConn] = useState('')
  useEffect(() => { setConn(reg?.metadata_connections[0] || '') }, [reg])

  const fresh = nodes.filter((n) => n.origin === 'new' && !n.inserted)
  const gateItems = useMemo(() => fresh.map((n) => ({ key: n.id, config: n.cfg, framework: fwOf(n.kind), row: { ...n.ident } })), [fresh])
  const gate = useInsertGate(gateItems)
  const taken = useMemo(() => new Set((list?.items || []).map((i) => `${i.workflow_nm}|${i.mapping_nm}|${i.job_nm}`)), [list])
  const graph = useMemo(() => buildGraph(nodes), [nodes])
  const counts = { eh: nodes.filter((n) => n.kind === 'eh').length, t2s3: nodes.filter((n) => n.kind === 't2s3').length, s2s: nodes.filter((n) => n.kind === 's2s').length }
  const selected = nodes.find((n) => n.id === sel)
  const seqRef = useRef(0)
  const nid = () => `n${Date.now().toString(36)}${++seqRef.current}`

  const build = async () => {
    if (!reg) return
    const names = [...new Set(tables.split(/[\s,;]+/).map((t) => t.trim().toUpperCase()).filter(Boolean))]
    if (!names.length) return toast.error('Add at least one table')
    if (!withEh && !withExport) return toast.error('Pick at least EH or a files export')
    setBuilding(true)
    try {
      const out: PNode[] = []
      for (const raw of names) {
        const [schema, table] = raw.includes('.') ? raw.split('.') : ['CHARTER', raw]
        let fq = `${schema}.${table}`
        if (withEh) {
          const d = draft(reg, 'eh', table, loadType, (c) => setPath(c, 'target.schema', schema))
          if (suggest) { const sql = await suggestDq(d.cfg); if (sql) d.cfg.dq_sql = sql }
          fq = fqTable(getPath(d.cfg, 'target.schema'), getPath(d.cfg, 'target.table'))
          out.push({ id: nid(), kind: 'eh', origin: 'new', ...d })
        }
        let dests: any[] = []
        if (withExport) {
          const d = draft(reg, 't2s3', fq, loadType)
          dests = getPath(d.cfg, 'table_to_s3_config.target.destinations') || []
          out.push({ id: nid(), kind: 't2s3', origin: 'new', ...d })
        }
        if (withCopy) {
          const from = dests[0]
          const d = draft(reg, 's2s', from?.s3_path || '', loadType, (c) => from ? setPath(setPath(c, 's3_to_s3_config.source_s3.aws_profile', from.aws_profile || from.name), 's3_to_s3_config.source_s3.key_template', from.key_template || '{filename}') : c)
          out.push({ id: nid(), kind: 's2s', origin: 'new', ...d })
        }
      }
      setNodes((ns) => [...ns, ...out])
      toast.success(`Drafted ${out.length} configs for ${names.length} table${names.length > 1 ? 's' : ''}`)
      setTables('')
    } finally { setBuilding(false) }
  }

  const addBlank = (kind: Kind) => {
    if (!reg) return
    const d = draft(reg, kind, '', loadType)
    const id = nid()
    setNodes((ns) => [...ns, { id, kind, origin: 'new', ...d }])
    setSel(id)
  }

  const addExisting = async (keys: { workflow_nm: string; mapping_nm: string; job_nm: string; connection?: string }[]) => {
    setPicking(false)
    try {
      const r = await api<{ items: FullConfig[] }>('/studio/configs/fetch', { body: { keys } })
      setNodes((ns) => [...ns, ...r.items.filter((f) => !ns.some((n) => n.origin === 'existing' && n.ident.mapping_nm === f.row.mapping_nm && n.ident.job_nm === f.row.job_nm)).map((f) => {
        const fw = detectFramework(f.config, f.row)
        const kind: Kind = fw === 'eh' ? 'eh' : String(f.config.mode).toUpperCase() === 'S3_TO_S3' ? 's2s' : 't2s3'
        return { id: nid(), kind, origin: 'existing' as const, cfg: f.config, connection: f.row.connection, ident: { workflow_nm: f.row.workflow_nm, mapping_nm: f.row.mapping_nm, job_nm: f.row.job_nm, subject_area: f.row.subject_area, is_active: f.row.is_active, start_time: f.row.start_time, end_time: f.row.end_time } }
      })])
    } catch (e) { toast.error((e as Error).message) }
  }

  const quickAdd = (g: GNode) => {
    if (!reg) return
    if (g.col === 2) {
      const d = draft(reg, 't2s3', g.sub || g.label, loadType)
      const id = nid(); setNodes((ns) => [...ns, { id, kind: 't2s3', origin: 'new', ...d }]); setSel(id)
      toast.success(`Added a files export for ${g.label}`)
    } else if (g.col === 4) {
      const d = draft(reg, 's2s', g.sub || '', loadType)
      const id = nid(); setNodes((ns) => [...ns, { id, kind: 's2s', origin: 'new', ...d }]); setSel(id)
      toast.success('Added an S3 copy - set where it copies to in Edit')
    }
  }
  const tryExample = async () => {
    const items = list?.items?.length ? list.items : ((await api<{ items: any[] }>('/studio/configs', { query: { lint: false } }).catch(() => ({ items: [] }))).items || [])
    const exported = new Set(items.filter((i) => i.framework === 's3' && i.source).map((i) => String(i.source).toUpperCase()))
    const eh = items.find((i) => i.framework === 'eh' && i.target && !exported.has(String(i.target).toUpperCase())) || items.find((i) => i.framework === 'eh' && i.target)
    if (!eh) { setTables('ACCOUNT'); toast.message('No EH configs here yet - type a table name and choose Draft pipeline'); return }
    await addExisting([{ workflow_nm: eh.workflow_nm, mapping_nm: eh.mapping_nm, job_nm: eh.job_nm, connection: eh.connection }])
    if (reg && eh.target) {
      const d = draft(reg, 't2s3', String(eh.target).toUpperCase(), loadType)
      const id = nid(); setNodes((ns) => [...ns, { id, kind: 't2s3', origin: 'new', ...d }]); setSel(id)
    }
    toast.success('Example ready: an existing EH load plus a new files export for its table')
  }

  const update = (id: string, patch: Partial<PNode>) => setNodes((ns) => ns.map((n) => (n.id === id ? { ...n, ...patch } : n)))


  const status = (g: GNode) => {
    if (!g.job) return null
    if (g.job.inserted) return 'done' as const
    if (g.job.origin === 'existing') return 'exists' as const
    const l = gate.results[g.job.id]
    if (!l) return 'pending' as const
    return l.counts.error || taken.has(`${g.job.ident.workflow_nm}|${g.job.ident.mapping_nm}|${g.job.ident.job_nm}`) ? 'bad' as const : 'ok' as const
  }
  const clashes = fresh.filter((n) => taken.has(`${n.ident.workflow_nm}|${n.ident.mapping_nm}|${n.ident.job_nm}`))
  const canInsert = fresh.length > 0 && gate.ok && !clashes.length && can('create', env)

  const items = () => fresh.map((n) => ({ ...n.ident, config: n.cfg, framework: fwOf(n.kind), connection: conn || undefined }))
  const insert = async () => {
    setInserting(true)
    try {
      const dry = await api<{ results: { ok: boolean; error?: string }[] }>('/studio/configs/bulk', { body: { op: 'create', items: items(), dry_run: true, connection: conn || undefined } })
      const bad = dry.results.map((r, i) => ({ r, n: fresh[i] })).filter((x) => !x.r.ok)
      if (bad.length) { setConfirm(false); toast.error(`${bad[0].n.ident.mapping_nm}: ${bad[0].r.error}`); return }
      const res = await api<{ applied: boolean; results: { ok: boolean; error?: string }[]; summary: { applied: number } }>('/studio/configs/bulk', { body: { op: 'create', items: items(), dry_run: false, atomic: true, connection: conn || undefined } })
      if (!res.applied) throw new Error(res.results.find((r) => !r.ok)?.error || 'Nothing was inserted')
      const ids = fresh.map((n) => n.id)
      setConfirm(false)
      for (const [i, id] of ids.entries()) setTimeout(() => update(id, { inserted: true }), 180 * i)
      qc.invalidateQueries({ queryKey: ['studio-configs'] })
      toast.success(`Inserted ${res.summary.applied} configs across ${new Set(fresh.map((n) => fwOf(n.kind))).size} framework(s)`)
    } catch (e) { toast.error((e as Error).message) } finally { setInserting(false) }
  }
  const sql = () => script('insert', fresh.map((n) => ({ ...n.ident, config: n.cfg })), { table: 'CHARTER.INFA_PROCESS_METADATA_CFG', chunkSize: reg?.sql_chunk_size || 3999, header: `Pipeline builder: ${counts.eh} EH, ${counts.t2s3} export, ${counts.s2s} copy for ${env}` })

  const story = (n: PNode): string[] => {
    const c = n.cfg
    if (n.kind === 'eh') {
      const dq = String(c.dq_sql || '')
      const k = (dq.match(/CASE\s+WHEN/gi) || []).length
      return [
        `Reads ${getPath(c, 'source.schema')}.${getPath(c, 'source.table')} ${getPath(c, 'load.type') === 'M' ? 'for a history window' : 'one day at a time (incremental)'}.`,
        dq ? `Checks every row with ${k} DQ rule${k === 1 ? '' : 's'}; rows that fail go to ${getPath(c, 'error.schema')}.${getPath(c, 'error.table')} with their error codes.` : 'Has no DQ checks yet - add them in Edit, otherwise every row loads as is.',
        `Loads the clean rows into ${getPath(c, 'target.schema')}.${getPath(c, 'target.table')}, partitioned by ${getPath(c, 'target.partition_key') || '-'}.`,
        getPath(c, 'email.to') ? `Emails ${String(getPath(c, 'email.to')).split(',').length} recipient(s) when checks fail.` : 'Nobody is emailed when checks fail - set Alerts in Edit.',
      ]
    }
    if (n.kind === 't2s3') {
      const b = c.table_to_s3_config || {}
      const dests = (getPath(b, 'target.destinations') || []).map((d: any) => d.name).filter(Boolean)
      return [
        `Extracts ${getPath(b, 'source.table') || '(no table yet)'} ${getPath(b, 'load.type') === 'M' ? 'for a history window' : 'each day'}${getPath(b, 'source.watermark_column') ? `, filtered on ${getPath(b, 'source.watermark_column')}` : ''}.`,
        `Writes ${getPath(b, 'file.name_template') || 'a file'} (delimiter "${getPath(b, 'file.format.delimiter') || ','}")${getPath(b, 'compression.enabled') ? ', gzips it' : ''}${getPath(b, 'encryption.enabled') ? ' and encrypts it with GPG' : ''}.`,
        dests.length ? `Uploads it to ${dests.join(' and ')}${getPath(b, 'done_file.enabled') ? ', followed by a .done marker' : ''}.` : 'Has no S3 destination yet - add one in Edit.',
      ]
    }
    const b = c.s3_to_s3_config || {}
    const dests = (getPath(b, 'target.destinations') || []).map((d: any) => d.name).filter(Boolean)
    return [`Copies files from ${getPath(b, 'source_s3.s3_path') || '(no source yet)'}${dests.length ? ` to ${dests.join(' and ')}` : ''}.`, ...(dests.length ? [] : ['Has no destination yet - add one in Edit.'])]
  }
  const stage = !nodes.length ? 1 : fresh.length && !gate.ok ? 2 : fresh.length ? 3 : nodes.some((n) => n.inserted) ? 4 : 2

  if (!can('create', env)) return <EmptyState icon={<Workflow />} title="The pipeline builder needs editor access" body={`Your role in ${env} doesn't allow creating configs.`} />

  return (
    <div className="pb-24">
      <PageHeader title="Pipeline builder" description="Plan a load and its S3 export in one go." />
      <ol className="mb-5 grid gap-2 sm:grid-cols-4" data-testid="pipeline-steps">
        {[['Add tables or stages', 'Type table names, add a stage, or start from an example'], ['Fix anything red', 'Click a box to see what it does and edit it in a form'], ['Check the flow', 'Hover a box to light up its chain; Test all simulates every job'], ['Insert', 'Every new config is written in one transaction']].map(([t, d], i) => (
          <li key={t} className={cn('rounded-2xl border px-4 py-3 transition-colors', stage === i + 1 ? 'border-sky-500/40 bg-gradient-to-r from-sky-500/12 to-teal-500/10 shadow-card' : stage > i + 1 ? 'border-ok/30 bg-ok/5' : 'border-line bg-surface')} aria-current={stage === i + 1 ? 'step' : undefined}>
            <div className="flex items-center gap-2"><span className={cn('grid h-6 w-6 place-items-center rounded-full text-[12px] font-bold', stage > i + 1 ? 'bg-ok text-white' : stage === i + 1 ? 'bg-sky-600 text-white' : 'bg-sunken text-ink-3')}>{stage > i + 1 ? <CheckCircle2 className="h-3.5 w-3.5" /> : i + 1}</span><span className="text-[13.5px] font-bold">{t}</span></div>
            <p className="mt-1 text-[12px] text-ink-3">{d}</p>
          </li>
        ))}
      </ol>
      <div className="space-y-5">
        <div className="grid gap-4 lg:grid-cols-3">
          <Card className="p-5">
            <h2 className="flex items-center gap-2 text-[15px] font-bold"><Sparkles className="h-4 w-4 text-brand-600" />Start from tables</h2>
            <p className="mt-1 text-[12.5px] text-ink-3">Each table gets the stages you tick, already linked to each other.</p>
            <Textarea className="mt-3 font-mono text-[13px]" rows={3} value={tables} onChange={(e) => setTables(e.target.value)} placeholder={'ACCOUNT\nCHARTER.PREMISES'} aria-label="Tables" data-testid="pipeline-tables" />
            <div className="mt-3 grid gap-2">
              <Switch checked={withEh} onChange={setWithEh} label="EH load with DQ checks" />
              <Switch checked={withExport} onChange={setWithExport} label="Files export to S3 (Ora2S3)" />
              <Switch checked={withCopy} onChange={setWithCopy} label="S3 to S3 copy" />
              {withEh && <Switch checked={suggest} onChange={setSuggest} label="Suggest DQ checks from metadata" />}
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Select value={loadType} onChange={(e) => setLoadType(e.target.value)} className="min-w-[11rem] flex-1" aria-label="Load type"><option value="A">Incremental (A)</option><option value="M">History (M)</option></Select>
              <Button variant="primary" className="min-w-[11rem] flex-1 shrink-0 justify-center whitespace-nowrap" loading={building} icon={<GitBranch className="h-4 w-4" />} onClick={build} data-testid="pipeline-build">Draft pipeline</Button>
            </div>
          </Card>
          <Card className="p-5">
            <h2 className="text-[15px] font-bold">Add a stage</h2>
            <div className="mt-3 grid grid-cols-3 gap-2">
              {(['eh', 't2s3', 's2s'] as Kind[]).map((k) => (
                <button key={k} onClick={() => addBlank(k)} className={cn('flex flex-col items-center gap-1.5 rounded-xl px-2 py-3 text-[12px] font-semibold ring-1 ring-inset transition-colors hover:brightness-95 cursor-pointer', KIND[k].tone)} data-testid={`add-${k}`}>
                  {KIND[k].icon}{KIND[k].label}
                </button>
              ))}
            </div>
            <Button className="mt-3 w-full justify-center" icon={<Plus className="h-4 w-4" />} onClick={() => setPicking(true)}>Add existing configs</Button>
            <p className="mt-2 text-[12px] text-ink-3">Existing configs show how new stages connect to what’s already running. They are never changed here.</p>
          </Card>
          {nodes.length > 0 && (
            <Card className="p-5">
              <h2 className="text-[15px] font-bold">In this pipeline</h2>
              <div className="mt-3 grid grid-cols-3 gap-2 text-center">
                {(['eh', 't2s3', 's2s'] as Kind[]).map((k) => <div key={k} className="rounded-xl bg-sunken py-2"><div className="text-[20px] font-extrabold tabular">{counts[k]}</div><div className="text-[12px] text-ink-3">{KIND[k].label}</div></div>)}
              </div>
              <ul className="mt-3 space-y-1.5 text-[12.5px]">
                <li className="flex items-center gap-2"><span className="h-2.5 w-2.5 rounded-full bg-ok" />Valid, ready to insert</li>
                <li className="flex items-center gap-2"><span className="h-2.5 w-2.5 rounded-full bg-bad" />Has errors or the name is taken</li>
                <li className="flex items-center gap-2"><span className="h-2.5 w-2.5 rounded-full bg-ink-3" />Already in the database</li>
                <li className="flex items-center gap-2"><span className="h-0.5 w-5 rounded bg-gradient-to-r from-brand-500 to-teal-500" />Data flows this way</li>
              </ul>
            </Card>
          )}
        </div>

        <div className="min-w-0 space-y-4">
          <Card className="overflow-hidden">
            {!nodes.length ? (
              <div className="relative grid min-h-[420px] place-items-center overflow-hidden p-8 text-center">
                <IdleFlow />
                <div className="relative">
                  <Workflow className="mx-auto h-9 w-9 text-brand-500" />
                  <p className="mt-3 text-[16px] font-bold">Your pipeline appears here</p>
                  <p className="mx-auto mt-1 max-w-md text-[13px] text-ink-3">Type a table name above and choose <b>Draft pipeline</b>, add stages one at a time, or see how it works with an example built from one of your existing configs.</p>
                  <Button className="mt-4" variant="primary" icon={<Sparkles className="h-4 w-4" />} onClick={tryExample} data-testid="pipeline-example">Try an example</Button>
                </div>
              </div>
            ) : (
              <div className="p-3">
                <FlowCanvas nodes={graph.nodes} edges={graph.edges} status={status} selected={sel} onSelect={(g) => setSel(g.job ? g.id : undefined)} flowing={inserting} onQuickAdd={quickAdd} onRemove={(id) => { setNodes((ns) => ns.filter((n) => n.id !== id)); if (sel === id) setSel(undefined) }} />
              </div>
            )}
          </Card>
          {selected && (
            <Card className="overflow-hidden" data-testid="pipeline-story">
              <div className="flex flex-wrap items-start gap-4 p-5">
                <span className={cn('grid h-11 w-11 shrink-0 place-items-center rounded-xl ring-1 ring-inset', KIND[selected.kind].tone)}>{KIND[selected.kind].icon}</span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="font-mono text-[14px] font-bold">{selected.ident.mapping_nm || `New ${KIND[selected.kind].label.toLowerCase()}`}</h3>
                    <Badge tone={selected.origin === 'existing' ? 'neutral' : selected.inserted ? 'ok' : gate.results[selected.id]?.counts.error ? 'bad' : 'brand'}>
                      {selected.origin === 'existing' ? 'already in the database' : selected.inserted ? 'inserted' : gate.results[selected.id]?.counts.error ? `${gate.results[selected.id].counts.error} to fix` : 'new'}
                    </Badge>
                  </div>
                  <p className="mt-0.5 text-[12.5px] text-ink-3">What this {KIND[selected.kind].label.toLowerCase()} will do</p>
                  <ol className="mt-3 space-y-1.5">{story(selected).map((t, i) => (
                    <li key={i} className="flex gap-2.5 text-[13.5px] text-ink-2"><span className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full bg-gradient-to-br from-sky-500 to-teal-500 text-[12px] font-bold text-white">{i + 1}</span>{t}</li>
                  ))}</ol>
                  {selected.origin === 'new' && !selected.inserted && gate.results[selected.id]?.issues.filter((i) => i.severity === 'error').slice(0, 4).map((i) => (
                    <p key={i.path} className="mt-2 rounded-lg bg-bad/10 px-3 py-1.5 text-[12.5px] text-bad"><span className="font-mono">{i.path}</span> {i.message}</p>
                  ))}
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button variant="primary" icon={<Pencil className="h-4 w-4" />} onClick={() => setFormNode(selected)} data-testid="pipeline-edit">{selected.origin === 'existing' || selected.inserted ? 'View settings' : 'Edit in a form'}</Button>
                  <Button icon={<FlaskConical className="h-4 w-4" />} onClick={() => setTesting(selected)}>Test run</Button>
                  {selected.origin === 'existing' ? <Button icon={<ExternalLink className="h-4 w-4" />} onClick={() => nav(editHref({ ...selected.ident, framework: fwOf(selected.kind), connection: selected.connection }))}>Open in editor</Button>
                    : !selected.inserted && <Button variant="ghost" icon={<Trash2 className="h-4 w-4" />} onClick={() => { setNodes((ns) => ns.filter((n) => n.id !== selected.id)); setSel(undefined) }}>Remove</Button>}
                  <Button variant="ghost" icon={<FileJson className="h-4 w-4" />} onClick={() => setJson({ id: selected.id, text: JSON.stringify(selected.cfg, null, 2) })}>JSON</Button>
                </div>
              </div>
            </Card>
          )}
          {nodes.length > 0 && !selected && <p className="flex items-center gap-2 text-[12.5px] text-ink-3"><MousePointerClick className="h-4 w-4 text-sky-500" />Click any job box to see what it does and edit it. Use the <span className="inline-grid h-4 w-4 place-items-center rounded-full bg-sky-500 text-white"><Plus className="h-3 w-3" /></span> buttons to add an export for a table or a copy for an S3 folder.</p>}
          {gate.blocked.length > 0 && <InsertGateBanner blocked={gate.blocked} results={gate.results} names={(k) => nodes.find((n) => n.id === k)?.ident.mapping_nm || k} onFix={(k) => { setSel(k); const n = nodes.find((x) => x.id === k); if (n) setFormNode(n) }} onRemove={(k) => setNodes((ns) => ns.filter((n) => n.id !== k))} />}
          {clashes.length > 0 && <p className="rounded-xl bg-bad/10 px-4 py-2.5 text-[13px] text-bad">{clashes.length} name{clashes.length > 1 ? 's are' : ' is'} already used in {env}: {clashes.map((c) => c.ident.mapping_nm).join(', ')}. Rename them with Edit in a form.</p>}
        </div>
      </div>

      {fresh.length > 0 && (
        <div className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-surface/90 backdrop-blur-md lg:left-[var(--sb,256px)]">
          <div className="mx-auto flex max-w-[1480px] flex-wrap items-center gap-3 px-4 py-3 sm:px-6 lg:px-8">
            <span className="text-[13px] text-ink-2"><b>{fresh.length}</b> new config{fresh.length > 1 ? 's' : ''} · {gate.loading ? 'checking…' : canInsert ? <span className="font-semibold text-ok">all valid</span> : <span className="font-semibold text-bad">fix the red stages first</span>}</span>
            <div className="ml-auto flex flex-wrap gap-2">
              {metadataConnections.length > 1 && <Select value={conn} onChange={(e) => setConn(e.target.value)} className="w-52" aria-label="Metadata DB">{metadataConnections.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</Select>}
              <Button icon={<FlaskConical className="h-4 w-4" />} onClick={() => setTestAll(true)} data-testid="pipeline-test-all">Test all</Button>
              <Button icon={<FileJson className="h-4 w-4" />} onClick={() => downloadText(`pipeline_${stamp()}.json`, JSON.stringify(fresh.map((n) => ({ ...n.ident, config_json: n.cfg })), null, 2), 'application/json')}>JSON</Button>
              <Button icon={<Download className="h-4 w-4" />} disabled={!gate.ok} onClick={() => downloadText(`pipeline_insert_${fresh.length}_${stamp()}.sql`, sql())} data-testid="pipeline-sql">INSERT SQL</Button>
              <Button variant="primary" icon={<Rocket className="h-4 w-4" />} disabled={!canInsert} onClick={() => setConfirm(true)} data-testid="pipeline-insert">Insert {fresh.length} config{fresh.length > 1 ? 's' : ''}</Button>
            </div>
          </div>
        </div>
      )}

      <ConfigFormDrawer open={!!formNode} onClose={() => setFormNode(null)} fw={formNode ? fwOf(formNode.kind) : 'eh'} value={formValue}
        readOnly={formNode?.origin === 'existing' || formNode?.inserted} title={formNode ? `${KIND[formNode.kind].label}${formNode.origin === 'existing' ? ' (existing - read only)' : ''}` : ''}
        onApply={(v) => formNode && update(formNode.id, { cfg: v.cfg, ident: v.ident })} />
      <Modal open={picking} onClose={() => setPicking(false)} size="xl" title="Add existing configs" description="They appear in the diagram so you can see where new stages connect.">
        <ConfigPicker actionLabel="Add to pipeline" onPick={(r) => addExisting(r.map((x) => ({ workflow_nm: x.workflow_nm, mapping_nm: x.mapping_nm, job_nm: x.job_nm, connection: x.connection })))} />
      </Modal>
      <Drawer open={!!json} onClose={() => setJson(null)} title="Stage JSON" width="max-w-3xl"
        footer={json && nodes.find((n) => n.id === json.id)?.origin === 'new' ? <><Button onClick={() => setJson(null)}>Cancel</Button><Button variant="primary" disabled={!!json.err} onClick={() => { update(json.id, { cfg: JSON.parse(json.text) }); setJson(null) }}>Apply</Button></> : undefined}>
        {json && <><CodeEditor value={json.text} height="70vh" label="stage-json" onChange={(t) => { try { JSON.parse(t); setJson({ ...json, text: t, err: undefined }) } catch (e) { setJson({ ...json, text: t, err: (e as Error).message }) } }} />{json.err && <p className="mt-2 text-[12px] text-bad">{json.err}</p>}</>}
      </Drawer>
      <BatchTestDrawer open={testAll} onClose={() => setTestAll(false)} title={`Test the pipeline (${nodes.length} stages)`} items={nodes.map((n) => ({ key: n.id, name: n.ident.mapping_nm || KIND[n.kind].label, config: n.cfg, row: { ...n.ident }, framework: fwOf(n.kind), connection: n.connection }))} />
      {testing && <TestRunDrawer open onClose={() => setTesting(null)} config={testing.cfg} row={testing.ident} framework={fwOf(testing.kind)} title={<>Test run <span className="font-mono text-[14px] font-medium text-ink-3">{testing.ident.mapping_nm}</span></>} />}
      <ConfirmDialog open={confirm} onClose={() => setConfirm(false)} onConfirm={insert} loading={inserting} tone="primary" confirmLabel={`Insert ${fresh.length} configs`}
        title={`Insert ${fresh.length} configs into ${env}?`}
        body={`${fresh.filter((n) => n.kind === 'eh').length} EH, ${fresh.filter((n) => n.kind === 't2s3').length} files export and ${fresh.filter((n) => n.kind === 's2s').length} S3 copy config(s), written in one transaction. If any one fails, none are inserted.`} />
    </div>
  )
}

/** Quiet background motion for the empty canvas: three dashed lanes drifting left to right. */
function IdleFlow() {
  const reduce = useReducedMotion()
  return (
    <svg className="absolute inset-0 h-full w-full opacity-60" preserveAspectRatio="none" viewBox="0 0 800 420" aria-hidden>
      {[110, 210, 310].map((y, i) => (
        <path key={y} d={`M-20 ${y} C 200 ${y - 40}, 600 ${y + 40}, 820 ${y}`} fill="none" stroke="url(#idle)" strokeWidth="2" strokeDasharray="7 11"
          style={reduce ? undefined : { animation: `dash-flow ${2.2 + i * 0.6}s linear infinite` }} />
      ))}
      <defs><linearGradient id="idle" x1="0" x2="1"><stop offset="0" stopColor="#1A8BEA" stopOpacity="0" /><stop offset=".5" stopColor="#1A8BEA" stopOpacity=".5" /><stop offset="1" stopColor="#14B8A6" stopOpacity="0" /></linearGradient></defs>
    </svg>
  )
}
