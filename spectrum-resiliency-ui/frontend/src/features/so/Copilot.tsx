// Resiliency Copilot: one assistant, server-side conversations (owner-isolated), streamed runs that
// survive reloads (re-attach from the last sequence number), cancel, evidence with query provenance.
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { Link } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Area, Bar, CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import '@/lib/chartMotion'
import { AlertCircle, BarChart3, ChevronDown, ChevronUp, Gauge, Pencil, Sparkles, CheckCircle2, Database, Download, FileText, LineChart, Loader2, MessageSquarePlus, Send, Square, Trash2, Waves, Wrench } from 'lucide-react'
import { toast } from 'sonner'
import { Markdown } from '@/features/ai/chat/Markdown'
import { Button } from '@/components/ui/core'
import { SearchSelect } from '@/components/ui/select'
import { api, csrfToken, store } from '@/lib/api'
import { cn } from '@/lib/utils'
import { AiMark, fmtN } from './common'
import type { CopilotContext } from './copilotBus'
import { EvidencePanel } from './evidence'
import { AnswerCopy } from './AnswerCopy'
import { QuestionCard } from './QuestionCard'
import { AnswerExport, ExportCards, exportAnswer, guessFormat, hasExportable, type ExportCard } from './AnswerExport'
import { useChartPalette } from '@/lib/chartPalettes'
import { AnswerFeedback } from './AnswerFeedback'
import { copyAnswer } from './copyAnswer'
import { TrustText } from './trust'
import { ContextRing, ModeSwitch, ModelPicker, readModel } from './composerControls'
import { AgentAvatar } from './AgentAvatar'
import { avatarState, reactionEndsIn } from './agentAvatarState'
import { setPrefs, useAgentPrefs } from './agentPrefs'
import { DbLinks } from './dblinks'
import { EtlRepo } from './etlRepo'
import { FocusBar, FocusSettings, FocusToggle, useFocusBoot, useFocusLayer } from './FocusMode'
import { useAutoGrow } from './autoGrow'
import { canRetry, draftAfterSend, isLongDraft, questionLength } from './questionLimit'
import { setDrawer, showJump, useFocusMode } from './focusMode'
import { useAuth } from '@/lib/auth'
import { AgentLibrary, AgentPanel, applyMention, DepthSwitch, FollowupButtons, mentionMatches, SLASH, slashMatches, SuggestMenu, useAgentSettings, useSkillSlash, type Followup } from './agentSpace'
import { UsageDetailsButton } from './usageDetails'
import { ClaudeBudget, EngineBadge, ConnectionPicker, JiraCard, KiroUsage, useAnalysisConnection, useClaudeBudget } from './analysisSources'
import { AiEngineCard } from './aiEngine'
import { canLearn, effectiveMemory, FlowDock, learnOffReason, MemorySwitch } from './AnalystWorkspace'
import { closeOpenSteps, fileCardNote } from './runFlowState'
import { ChatRail } from './ChatRail'
import { ChatSwitcher, isSwitcherShortcut } from './ChatSwitcher'
import { clearDraft, draftKeys, loadDraft, saveDraft } from './chatDrafts'
import { chatsForEnv, chatTitle, nextUnread, type Conv } from './chatList'
import { useEnv } from '@/lib/env'
import { AttachButton, filesFromPaste, PendingRow, SentAttachments, useAttachments, type Att } from './attachments'
import { AgentChart, ChartBoundary, needsAgentChart } from './AgentChart'
import { ChartFrame, type ChartCtx } from '@/components/charts/ChartFrame'
import { DaaChart, DaaDiagram, DaaVisualFrame, DatasetCard, isDaaChart, type DaaDataset, type DaaVisual } from './DaaArtifacts'

type Ev = { type: string; seq?: number; [k: string]: unknown }
type ToolStep = { id: string; name: string; purpose: string; detail?: string; ok?: boolean; ms?: number; error?: string; interrupted?: boolean; summary?: string; query?: QueryOut | null }
export type Finding = { critic?: string; severity: 'info' | 'warn' | 'block' | string; code?: string; text: string; fixed?: boolean }
type QueryOut = { query_id: string; sql: string; columns: string[]; rows: unknown[][]; row_count: number; truncated: boolean; elapsed_ms: number; env: string; source: string; tables: string[]; retrieved_at: number; purpose: string }
// every list the page reads, present even when an engine (Claude-only Jira answers, old stored turns) left it out
const LISTS = ['facts', 'causes', 'recommendations', 'uncertainty', 'provenance', 'how', 'assumptions', 'suggestions', 'charts', 'tables'] as const
export function safeAnswer<T extends Partial<Answer> | undefined | null>(a: T): T {
  if (!a) return a
  const out: Record<string, unknown> = { ...a }
  for (const k of LISTS) if (!Array.isArray(out[k])) out[k] = []
  return out as T
}
type ChartSpec = { kind: string; title: string; x: string[]; series: { name: string; data: number[]; line?: boolean }[]; band?: { lower?: number; upper?: number; expected?: number } | null; annotations?: { x: string; label: string }[]; unit?: string; stacked?: boolean; x_label?: string; y_label?: string; note?: string; y_labels?: string[]; matrix?: (number | null)[][] }
type Answer = {
  product_id?: string; env: string; facts: { text: string; query_ids: string[] }[]; causes: { text: string; confidence: string; rule: string; query_ids: string[] }[]
  recommendations: { text: string; action_kind: string; risk: string; incident_id: string | null; requires_approval: boolean }[]; uncertainty: string[]
  provenance: { query_id: string; tables: string[]; env: string; purpose: string; rows: number; elapsed_ms: number; retrieved_at: number; source: string; sql: string }[]
  how: string[]; assumptions: string[]; suggestions: string[]; provider: string; data_source: string; generated_at: string
  charts: ChartSpec[]; tables: { title: string; query_id: string; columns: string[]; rows: unknown[][] }[]
  engine?: { used: 'local' | 'claude' | 'reused'; cost_usd?: number; model?: string; memory?: string; saved_tokens?: number; reason: string; claude_skipped?: string | null; tokens?: Record<string, number | null | undefined>; mode?: { mode: string; asked?: string; why?: string } | null; elapsed_sec?: number }
}
/** 74.3 -> '1 min 14 s', 8.2 -> '8 s' (the time the answer took, shown under it) */
function fmtTook(sec: number): string {
  const s = Math.round(sec)
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`
}

type Turn = { role: 'user' | 'assistant'; text: string; noRetry?: boolean; questions?: unknown; feedback?: number; followups?: Followup[]; notices?: { code: string; level: string; text: string }[]; message_id?: number; attachments?: Att[]; plan?: { steps: string[]; assumptions: string[]; intent?: string; provider?: string; primary?: string }; tools: ToolStep[]
  route?: { intent: string; build_document: boolean }; status?: string; answer?: Answer | null; charts: ChartSpec[]; datasets: DaaDataset[]; visuals: DaaVisual[]; diagrams: { code: string; title?: string }[]; tables: Answer['tables']; files: { report_id: string; title: string; url: string; format: string; origin?: string; warnings?: string[] }[]; streaming?: boolean; cancelled?: boolean; error?: string; failed?: boolean; elapsed?: number
  findings?: { items: Finding[]; summary?: string; engine?: string; repaired?: boolean } }

/** The interactive lineage view inside the chat. The page comes from /files/<id>/view, which the server marks as a sandboxed document: it runs with an origin of
 *  its own (no access to this app), so it is safe to frame. The same file is offered as a download next to it. */
function LineageInline({ title, viewUrl, downloadUrl, caption }: { title: string; viewUrl: string; downloadUrl: string; caption?: string }) {
  const [big, setBig] = useState(false)
  useEffect(() => {
    if (!big) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setBig(false) }
    window.addEventListener('keydown', onKey)
    const prev = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => { window.removeEventListener('keydown', onKey); document.body.style.overflow = prev }
  }, [big])
  const pill = 'inline-flex h-9 min-w-[44px] items-center justify-center gap-1.5 rounded-full px-3.5 text-[12.5px] font-semibold cursor-pointer'
  const view = (
    <>
      {big && <div className="fixed inset-0 z-[90] bg-ink/40" aria-hidden onClick={() => setBig(false)} />}
      <figure className={big ? 'clay-card fixed inset-2 z-[100] flex flex-col p-3 sm:inset-4' : 'clay-card p-3'} data-testid="lineage-inline" role={big ? 'dialog' : undefined} aria-modal={big || undefined} aria-label={big ? title : undefined}>
        <figcaption className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[13.5px] font-semibold text-ink">{title}</span>
            {caption && <span className="block text-[12px] text-ink-2" data-testid="lineage-inline-caption">{caption}</span>}
          </span>
          <a href={downloadUrl} download className={cn(pill, 'clay-btn text-ink-2')}><Download className="h-3.5 w-3.5" aria-hidden />Download HTML</a>
          <button type="button" onClick={() => setBig(!big)} className={cn(pill, 'clay-btn-primary text-white')} data-testid="lineage-inline-expand">{big ? 'Close full screen' : 'Full screen'}</button>
        </figcaption>
        {/* #embed: in the chat column the view opens with its details closed, so the graph has the room; in full screen everything is one click away */}
        <iframe key={big ? 'full' : 'inline'} title={title} src={big ? viewUrl : `${viewUrl}#embed`} loading={big ? undefined : 'lazy'} className={cn('w-full rounded-2xl border border-line bg-surface', big && 'min-h-0 flex-1')} style={big ? undefined : { height: 'clamp(420px, 68vh, 640px)' }} data-testid="lineage-inline-frame" />
        {!big && <p className="mt-1.5 text-[12px] text-ink-3">Drag to move, scroll to zoom, click an object to light up its chain. Full screen shows the details beside the graph.</p>}
      </figure>
    </>)
  // full screen is drawn on the page itself, not inside the chat card: a card that is transformed or clipped would otherwise hold a "fixed" box inside it
  return big ? createPortal(view, document.body) : view
}

const blank = (role: Turn['role'], text = ''): Turn => ({ role, text, tools: [], charts: [], datasets: [], visuals: [], diagrams: [], tables: [], files: [] })

/** Apply one stream event to the last turn. A run can still be going when the page opens, so an event may arrive before any turn exists: make an assistant turn for it. */
export function applyStreamEvent(turns: Turn[], e: Ev): Turn[] {
  const c = [...turns]
  if (!c.length || c[c.length - 1].role !== 'assistant') c.push({ ...blank('assistant'), streaming: true })
  c[c.length - 1] = reduce(c[c.length - 1], e)
  return c
}

function reduce(t: Turn, e: Ev): Turn {
  switch (e.type) {
    case 'plan': return { ...t, plan: { steps: e.steps as string[], assumptions: e.assumptions as string[], intent: e.intent as string, provider: e.provider as string, primary: e.primary as string | undefined } }
    case 'status': return { ...t, status: e.text as string }
    case 'route': return { ...t, route: { intent: String(e.intent || ''), build_document: e.build_document === true } }
    case 'questions': return { ...t, questions: e.questions }
    case 'followups': return { ...t, followups: (e.items as Followup[]) || [] }
    case 'notice': return { ...t, notices: [...(t.notices || []).filter((n) => n.code !== e.code), { code: String(e.code || ''), level: String(e.level || 'warn'), text: String(e.text || '') }] }
    case 'tool_start': return { ...t, status: e.purpose as string, tools: [...t.tools, { id: e.id as string, name: e.name as string, purpose: e.purpose as string, detail: e.detail as string | undefined }] }
    case 'tool_result': return { ...t, tools: t.tools.map((s) => (s.id === e.id ? { ...s, ok: e.ok as boolean, ms: e.ms as number, error: e.error as string, interrupted: e.interrupted === true ? true : undefined, summary: e.summary as string, query: e.query as QueryOut } : s)) }
    case 'dataset': return { ...t, datasets: [...t.datasets, e.dataset as DaaDataset] }
    case 'visual': return { ...t, visuals: [...t.visuals, e.visual as DaaVisual] }
    case 'diagram': return { ...t, diagrams: [...t.diagrams, e.diagram as { code: string; title?: string }] }
    case 'replace_text': return { ...t, text: (e.text as string) || t.text }
    case 'text': return { ...t, text: t.text + (e.delta as string), status: undefined }
    case 'chart': return { ...t, charts: [...t.charts, e.spec as ChartSpec] }
    case 'table': return { ...t, tables: [...t.tables, e.table as Answer['tables'][number]] }
    case 'file': {   // a rebuild of the same file replaces the earlier card (one card per file name)
      const f = e.file as Turn['files'][number]
      const gone = e.replaces as string | undefined
      return { ...t, files: [...(gone ? t.files.filter((x) => (x as { report_id?: string }).report_id !== gone) : t.files), f] }
    }
    case 'file_removed': return { ...t, files: t.files.filter((x) => x.report_id !== (e.report_id as string)) }      // a trial or superseded file of this run is not a deliverable
    case 'findings': return { ...t, findings: { items: (e.items as Finding[]) || [], summary: e.summary as string | undefined, engine: e.engine as string | undefined, repaired: e.repaired === true } }
    case 'answer': return { ...t, answer: safeAnswer(e.answer as Answer) }
    // Terminal events: the run is over for this turn's steps, so any step still without a result is closed as interrupted (nothing keeps spinning).
    case 'cancelled': return { ...t, cancelled: true, tools: closeOpenSteps(t.tools), status: undefined }
    // the engine stopped with an error that is already written once in the answer text: mark the run failed without printing the message again
    case 'stopped': return { ...t, failed: true, tools: closeOpenSteps(t.tools), status: undefined }
    // `terminal` (the run itself crashed: no `done` or `end` follows) also ends the stream state, so the run flow stops instead of spinning for ever
    case 'error': return { ...t, error: (e.text as string) || 'The run failed', tools: closeOpenSteps(t.tools), status: undefined, ...(e.terminal === true ? { streaming: false } : {}) }
    case 'done': return { ...t, message_id: e.message_id as number, elapsed: e.elapsed_sec as number, streaming: false, status: undefined, tools: closeOpenSteps(t.tools) }
    case 'end': return { ...t, streaming: false, status: undefined, tools: closeOpenSteps(t.tools) }
    default: return t
  }
}

async function* sse(res: Response): AsyncGenerator<Ev> {
  const reader = res.body!.getReader()
  const dec = new TextDecoder()
  let buf = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) return
    buf += dec.decode(value, { stream: true })
    let i
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i + 2)
      const line = chunk.split('\n').find((l) => l.startsWith('data: '))
      if (line) { try { yield JSON.parse(line.slice(6)) } catch { /* partial */ } }
    }
  }
}

function headers(): Record<string, string> {
  return { 'Content-Type': 'application/json', 'X-SO-Client': 'web', 'X-CSRF-Token': csrfToken(), 'X-EH-Env': store.env() || 'DEV', Accept: 'text/event-stream' }
}

export function CopilotPanel({ context, initial, onConversation, compact, workspace }: { context?: CopilotContext; initial?: { question?: string; autoSend?: boolean; nonce?: number }; onConversation?: (id: number) => void; compact?: boolean; workspace?: boolean }) {
  const qc = useQueryClient()
  const db = useAnalysisConnection()
  const { env: curEnv } = useEnv()
  const claude = useClaudeBudget()
  // context ring and budget meter stay out of the way until asked for (a dot on the button warns when the budget is nearly used)
  const [usageOpen, setUsageOpen] = useState(() => { try { return localStorage.getItem('agent-usage-open') === '1' } catch { return false } })
  const toggleUsage = () => setUsageOpen((v) => { try { localStorage.setItem('agent-usage-open', v ? '0' : '1') } catch { /* private window */ } return !v })
  const [cid, setCid] = useState<number | null>(null)
  const { mode, depth, memory, setMode, setDepth, setMemory } = useAgentPrefs()
  const [model, setModel] = useState<string>(readModel)
  const [ctxKey, setCtxKey] = useState(0)
  const settings = useAgentSettings()
  const [queue, setQueue] = useState<string[]>([])
  const [editing, setEditing] = useState<{ i: number; text: string } | null>(null)
  const [dragging, setDragging] = useState(false)
  const [turns, setTurns] = useState<Turn[]>([])
  const [draft, setDraft] = useState(() => { try { const q = sessionStorage.getItem('s2tm-ask'); if (q) { sessionStorage.removeItem('s2tm-ask'); return q } } catch { /* private window */ } return '' })
  const [busy, setBusy] = useState(false)
  const [reconnecting, setReconnecting] = useState(false)
  // why the page is re-attaching: a chat that was opened while its run is still going ('open') is not a dropped connection, and must not be shown as one
  const [reattachWhy, setReattachWhy] = useState<'drop' | 'open'>('drop')
  const attach = useAttachments(cid, (id) => { setCid(id); onConversation?.(id) })
  const seqRef = useRef(0)
  const scroller = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const [boxBig, setBoxBig] = useState(false)                             // the question box expanded to all the room the panel has
  useAutoGrow(inputRef, draft, { scroller, expanded: boxBig })
  const qlen = questionLength(draft)
  const longDraft = isLongDraft(draft)
  useEffect(() => { if (!longDraft) setBoxBig(false) }, [longDraft])
  const layerRef = useRef<HTMLDivElement>(null)
  const { user: me } = useAuth()
  const fm = useFocusMode()
  const focusOn = !!workspace && fm.phase !== 'off'
  useFocusBoot(me?.email, !!workspace)
  const focusMsg = useFocusLayer(layerRef, focusOn, !!workspace)
  const [jump, setJump] = useState(false)
  const watchRef = useRef<Set<number>>(new Set())                      // chats left while their answer was still being written: watched until they finish
  // the list polls (quicker while an answer is being written somewhere) so a chat running in the background shows its Running dot and its New answer dot
  const convs = useQuery({ queryKey: ['copilot-convs'], queryFn: () => api<{ items: Conv[] }>('/copilot/conversations'), refetchInterval: (q) => (q.state.data?.items.some((c) => c.running) || watchRef.current.size ? 2500 : 15000) })
  const who = me?.email || 'anon'
  // switching chats: each chat keeps its own run on the server; the screen follows whichever chat is open. genRef changes on every switch, so a stream still arriving for the chat
  // you left stops writing into the chat you are in (the answer is still saved, and coming back re-attaches to it)
  const genRef = useRef(0)
  const [drafts, setDrafts] = useState<ReadonlySet<string>>(() => draftKeys(who))
  const skillSlash = useSkillSlash()
  const [unread, setUnread] = useState<ReadonlySet<number>>(new Set())
  const runningRef = useRef<ReadonlySet<number>>(new Set())
  const prevChat = useRef<{ id: number | null; title: string } | null>(null)
  const [previous, setPrevious] = useState<{ id: number | null; title: string } | null>(null)
  const [switcher, setSwitcher] = useState(false)
  useEffect(() => {
    const items = convs.data?.items
    if (!items) return
    const n = nextUnread(runningRef.current, items, cid, unread)
    runningRef.current = n.running
    watchRef.current = new Set([...watchRef.current].filter((id) => n.running.has(id)))
    if (n.unread.size !== unread.size || [...n.unread].some((x) => !unread.has(x))) setUnread(n.unread)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [convs.data, cid])
  useEffect(() => { const on = (e: KeyboardEvent) => { if (workspace && isSwitcherShortcut(e)) { e.preventDefault(); setSwitcher((v) => !v) } }; window.addEventListener('keydown', on); return () => window.removeEventListener('keydown', on) }, [workspace])

  useEffect(() => { scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: 'smooth' }) }, [turns])

  const consume = useCallback(async (res: Response, gen: number = genRef.current) => {
    if (!res.ok) {
      let msg = `${res.status}`
      try { msg = (await res.json()).detail || msg } catch { /* not json */ }
      if (gen !== genRef.current) return
      setTurns((t) => { const c = [...t]; if (!c.length) c.push(blank('assistant')); c[c.length - 1] = { ...c[c.length - 1], streaming: false, error: msg, noRetry: !canRetry(res.status) }; return c })
      return
    }
    for await (const e of sse(res)) {
      if (gen !== genRef.current) break                                       // you moved to another chat: stop writing here (the run itself carries on)
      if (typeof e.seq === 'number' && e.type !== 'ping') seqRef.current = e.seq
      if (e.type === 'run' && e.conversation_id) { setCid(e.conversation_id as number); onConversation?.(e.conversation_id as number) }
      if (e.type === 'conversation') {
        setCid(e.conversation_id as number); onConversation?.(e.conversation_id as number)
        if (e.user_message_id) setTurns((t) => { const c = [...t]; for (let k = c.length - 1; k >= 0; k--) if (c[k].role === 'user') { c[k] = { ...c[k], message_id: e.user_message_id as number }; break } return c })
      }
      // events can arrive before a turn exists (a run still going when the page opens): make an assistant turn for them instead of failing
      setTurns((t) => applyStreamEvent(t, e))
    }
    // The server closed the stream: the run is over whatever its last event was. A turn still marked as streaming is ended here, so its run flow and
    // steps stop (a dropped connection throws instead and is re-attached, so it never reaches this line).
    if (gen === genRef.current) setTurns((t) => (t.length && t[t.length - 1].role === 'assistant' && t[t.length - 1].streaming ? applyStreamEvent(t, { type: 'end' } as Ev) : t))
  }, [onConversation])

  const send = useCallback(async (question: string, opts: { deep?: boolean; chip?: boolean; attachments?: Att[] } = {}) => {
    const atts = opts.attachments ?? attach.ready
    const q = question.trim() || (atts.length ? 'Analyse the attached file' + (atts.length > 1 ? 's' : '') : '')
    if (!q || (opts.attachments === undefined && attach.working)) return
    if (questionLength(q).over) { toast.error(questionLength(q).message); return }          // never sent, never lost: the text stays in the box
    if (busy) { setQueue((x) => [...x, q]); setDraft(''); clearDraft(who, cid); toast.message('Queued: it will be asked when this answer finishes'); return }
    setDraft('')
    clearDraft(who, cid)                                                // a sent question is never kept as unsent text
    setBusy(true)
    const gen = genRef.current
    let keepBusy = false
    seqRef.current = 0
    if (opts.attachments === undefined) attach.clear()
    setTurns((t) => [...t, { ...blank('user', q), attachments: atts }, { ...blank('assistant'), streaming: true, status: 'Starting' }])
    try {
      const res = await fetch('/api/v1/copilot/ask', { method: 'POST', headers: headers(), credentials: 'same-origin', body: JSON.stringify({ question: q, conversation_id: cid, context: { ...(context || {}), ...(db.connection ? { connection: db.connection } : {}), mode, ...(model ? { model } : {}), ...(atts.length ? { attachments: atts.map((a) => a.doc_id) } : {}), ...(opts.deep ? { deep: true } : {}), ...(opts.chip ? { chip: true } : {}), memory: effectiveMemory(memory, canLearn(claude.data)), depth } }) })
      if (!res.ok && !opts.chip) setDraft((d) => draftAfterSend(res.status, question, d))      // refused as written: give the text back to edit
      await consume(res, gen)
    } catch {
      if (gen === genRef.current) {
        keepBusy = true             // network blip: the run keeps going on the server, so this chat stays busy (a new message would get a 409) until it is re-attached and finished
        setReattachWhy('drop')
        setReconnecting(true)
      }
    } finally {
      if (!keepBusy && gen === genRef.current) setBusy(false)
      qc.invalidateQueries({ queryKey: ['copilot-convs'] })
      qc.invalidateQueries({ queryKey: ['copilot-budget'] }); qc.invalidateQueries({ queryKey: ['kiro-usage'] }); qc.invalidateQueries({ queryKey: ['usage-details'] })
      setCtxKey((n) => n + 1)
    }
  }, [busy, cid, context, consume, qc, db.connection, memory, claude.data, mode, model, attach, depth, who])
  useEffect(() => { if (!busy && queue.length) { const [next, ...rest] = queue; setQueue(rest); void send(next) } }, [busy, queue, send])

  // re-attach after a dropped connection (or a reload into a running conversation)
  useEffect(() => {
    if (!reconnecting) return
    if (!cid) { setReconnecting(false); setBusy(false); return }
    let stop = false
    const gen = genRef.current
    ;(async () => {
      for (let i = 0; i < 6 && !stop; i++) {
        if (i > 0 || reattachWhy === 'drop') await new Promise((r) => setTimeout(r, 1000 * (i + 1)))      // a chat just opened attaches at once; a dropped line waits before it retries
        try {
          const res = await fetch(`/api/v1/copilot/conversations/${cid}/run/stream?from_seq=${seqRef.current}`, { headers: headers(), credentials: 'same-origin' })
          if (res.ok) { await consume(res, gen); break }
          if (res.status === 404) { await load(cid); break }
        } catch { /* try again */ }
      }
      if (stop) return
      setReconnecting(false)
      try {                                           // busy only while the server says the run is still going
        const st = await api<{ running: boolean }>(`/copilot/conversations/${cid}/run`)
        if (st.running) { setTimeout(() => { if (gen === genRef.current) setReconnecting(true) }, 3000) } else setBusy(false)      // not after the person moved to another chat
      } catch { setBusy(false) }
    })()
    return () => { stop = true }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reconnecting, cid])

  const load = useCallback(async (id: number) => {
    const c = await api<{ conversation_id: number; messages: { message_id: number; role: 'user' | 'assistant'; content: string; payload: { answer?: Answer; extra?: Ev[]; cancelled?: boolean; elapsed_sec?: number; attachments?: Att[] } | null }[] }>(`/copilot/conversations/${id}`)
    setCid(id)
    setTurns(c.messages.map((m) => {
      const t = m.role === 'user' ? { ...blank('user', m.content), message_id: m.message_id, attachments: m.payload?.attachments || [] } : blank(m.role, m.content)
      if (m.role === 'assistant' && m.payload) {
        let x: Turn = { ...t, message_id: m.message_id, feedback: (m as { feedback?: number }).feedback, answer: safeAnswer(m.payload.answer) || null, cancelled: m.payload.cancelled, elapsed: m.payload.elapsed_sec }
        for (const e of m.payload.extra || []) x = reduce(x, e)
        return x
      }
      return t
    }))
    const st = await api<{ running: boolean; seq?: number }>(`/copilot/conversations/${id}/run`)
    if (st.running) { setTurns((t) => [...t, { ...blank('assistant'), streaming: true, status: 'Still running: catching up with its progress' }]); seqRef.current = 0; setBusy(true); setReattachWhy('open'); setReconnecting(true) } else setBusy(false)
  }, [])

  const resend = async (i: number, text: string) => {
    const u = turns[i]
    const edited = text.trim()
    if (!u || !u.message_id || !cid || busy || !edited) return
    try { await api(`/copilot/conversations/${cid}/rewind`, { method: 'POST', body: { message_id: u.message_id } }) }
    catch (e) { toast.error((e as Error).message || 'Could not edit this question'); return }
    setEditing(null)
    setTurns((t) => t.slice(0, i))
    await send(edited, { attachments: u.attachments || [] })
  }

  const cancel = async () => { if (cid) { await api(`/copilot/conversations/${cid}/cancel`, { method: 'POST' }); toast.message('Stopping…') } }

  useEffect(() => {
    if (initial?.question) { if (initial.autoSend) { send(initial.question) } else { setDraft(initial.question); inputRef.current?.focus() } }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initial?.nonce])

  const leave = () => {                                                // before going anywhere else: keep what is typed, remember where you were, drop this screen's live stream
    saveDraft(who, cid, draft); setDrafts(draftKeys(who))
    const t = convs.data?.items.find((c) => c.conversation_id === cid)
    const here = { id: cid, title: cid == null ? 'New chat' : chatTitle(t || { title: turns[0]?.text?.slice(0, 60) || '' }) }
    if (cid != null || draft.trim() || turns.length) { prevChat.current = here; setPrevious(here) }
    if (busy && cid != null) { watchRef.current.add(cid); runningRef.current = new Set([...runningRef.current, cid]); qc.invalidateQueries({ queryKey: ['copilot-convs'] }) }
    genRef.current += 1; setReconnecting(false); setQueue([])
  }
  const newChat = () => { if (cid == null && !turns.length) { inputRef.current?.focus(); return } leave(); setCid(null); setTurns([]); setSettledAt(null); setBusy(false); setDraft(loadDraft(who, null)); inputRef.current?.focus() }
  const openChat = async (id: number) => {
    if (id === cid) return
    leave(); setUnread((u) => { const n = new Set(u); n.delete(id); return n })
    setDraft(loadDraft(who, id))
    try { await load(id) } catch (e) { toast.error((e as Error).message || 'Could not open that chat') }
  }
  const goBack = () => { const p = prevChat.current; if (!p) return; if (p.id == null) newChat(); else void openChat(p.id) }
  // keep the unsent text of the open chat (and of the blank chat) so clicking away never loses it
  useEffect(() => {
    const t = setTimeout(() => {
      saveDraft(who, cid, draft)
      if (cid != null && draft && draft === loadDraft(who, null)) clearDraft(who, null)       // a first attachment gave the blank chat an id: the text now belongs to it
      setDrafts(draftKeys(who))
    }, 250)
    return () => clearTimeout(t)
  }, [draft, cid, who])
  // opening the agent shows an empty box: text left over from an earlier visit is dropped (a draft is kept only while you switch between chats here)
  const clearedFor = useRef<string | null>(null)
  useEffect(() => { if (clearedFor.current === who) return; clearedFor.current = who; clearDraft(who, null); setDrafts(draftKeys(who)) }, [who])
  const last = turns[turns.length - 1]
  const lastA = [...turns].reverse().find((t) => t.role === 'assistant')
  // the avatar: thinking while a question is in flight, a short reaction when it settles, then idle
  const [settledAt, setSettledAt] = useState<number | null>(null)
  const [, forceTick] = useState(0)
  const wasStreaming = useRef(false)
  const streamingNow = !!last?.streaming
  useEffect(() => { if (wasStreaming.current && !streamingNow) setSettledAt(Date.now()); wasStreaming.current = streamingNow }, [streamingNow])
  const avState = avatarState({ busy, last: last?.role === 'assistant' ? { streaming: last.streaming, error: last.error, cancelled: last.cancelled, hasAnswer: !!(last.text || last.answer) } : null, settledAt, now: Date.now() })
  const announce = busy ? 'Working on your question' : (last?.role === 'assistant' && !last.streaming && (last.text || last.answer)) ? (last.error ? 'The answer stopped with an error' : last.cancelled ? 'Stopped' : 'The answer is ready') : ''
  useEffect(() => { const ms = reactionEndsIn(avState, settledAt, Date.now()); if (ms == null) return; const t = setTimeout(() => forceTick((n) => n + 1), ms + 30); return () => clearTimeout(t) }, [avState, settledAt])
  const picked = lastA?.answer?.engine?.mode
  useEffect(() => { setPrefs({ picked: picked || null }) }, [picked])
  const lastQ = lastA ? turns[turns.lastIndexOf(lastA) - 1]?.text : undefined
  const del = async (id: number) => { await api(`/copilot/conversations/${id}`, { method: 'DELETE' }); clearDraft(who, id); if (id === cid) { setDraft(''); newChat() } setDrafts(draftKeys(who)); qc.invalidateQueries({ queryKey: ['copilot-convs'] }) }
  const chat = (
    <div className="flex h-full min-h-0 flex-col" data-testid="copilot">
      {focusOn && <FocusBar title={convs.data?.items.find((c) => c.conversation_id === cid)?.title || (turns[0]?.text ? turns[0].text.slice(0, 80) : 'New conversation')} busy={busy} showJump={jump} hasAnswer={!!lastA && !!(lastA.text || lastA.answer)}
        reportUrl={lastA?.files?.[0]?.url} reportTitle={lastA?.files?.[0]?.title}
        onNew={newChat} onAttach={() => layerRef.current?.querySelector<HTMLInputElement>('[data-testid="attach-input"]')?.click()}
        onSlash={() => { setDraft('/'); inputRef.current?.focus() }}
        onEvidence={() => { const all = scroller.current?.querySelectorAll<HTMLElement>('[data-testid="evidence-panel"]'); const el = all?.[all.length - 1]; el?.querySelector<HTMLButtonElement>('button[aria-expanded]')?.click(); el?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }) }}
        onCopy={() => { void copyAnswer({ text: lastA?.text || '' }, 'markdown').then((r) => (r.empty ? toast.error('Nothing to copy yet') : r.ok ? toast.success('Answer copied') : toast.error('Could not copy the answer')))}}
        onReports={() => { setDrawer('left', true); setTimeout(() => Array.from(layerRef.current?.querySelectorAll<HTMLButtonElement>('.fm-left button') || []).find((b) => /^Reports/.test(b.textContent?.trim() || ''))?.click(), 60) }}
        onSaved={() => { setDrawer('left', true); setTimeout(() => Array.from(layerRef.current?.querySelectorAll<HTMLButtonElement>('.fm-left button') || []).find((b) => /^Saved/.test(b.textContent?.trim() || ''))?.click(), 60) }}
        onJump={() => scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: 'smooth' })} />}
      {!workspace && <div className="flex items-center gap-2 border-b border-line px-3 py-2">
        <SearchSelect label="Conversation history" testId="conv-history" className="flex-1" triggerClassName="h-8 text-[12.5px]" searchFrom={4}
          value={cid ? String(cid) : ''} onChange={(v) => (v ? load(Number(v)) : newChat())}
          options={[{ value: '', label: 'New conversation' }, ...(convs.data?.items || []).map((c) => ({ value: String(c.conversation_id), label: c.title, hint: new Date(c.updated_at * 1000).toLocaleDateString([], { month: 'short', day: 'numeric' }) }))]} />
        <Button size="sm" variant="ghost" onClick={newChat} icon={<MessageSquarePlus className="h-4 w-4" />} aria-label="New conversation">{compact ? '' : 'New'}</Button>
        {cid && <Button size="sm" variant="ghost" aria-label="Delete conversation" icon={<Trash2 className="h-4 w-4" />} onClick={() => del(cid)} />}
      </div>}
      <div className="aw-toolbar relative z-30 grid gap-2 border-b border-line px-3 py-2.5" data-testid="analyst-toolbar">
        <div className="tb-row">
          <ConnectionPicker compact /><span className="inline-flex shrink-0 flex-nowrap items-center gap-2"><DbLinks /><EtlRepo />{workspace && <FocusToggle />}</span>{workspace && lastA && <FlowDock turn={{ ...lastA, question: lastQ }} />}
          <button type="button" onClick={toggleUsage} aria-expanded={usageOpen} aria-controls="tb-usage" data-testid="usage-toggle" title={usageOpen ? 'Hide usage' : 'Show context and budget'}
            className={cn('relative inline-flex h-9 items-center gap-1.5 rounded-full border border-line bg-surface px-3 text-[12.5px] font-semibold text-ink-2 hover:text-ink cursor-pointer', usageOpen && 'bg-brand-50 text-ink')}>
            <Gauge className="h-4 w-4" aria-hidden />Usage{usageOpen ? <ChevronUp className="h-3.5 w-3.5" aria-hidden /> : <ChevronDown className="h-3.5 w-3.5" aria-hidden />}
            {!usageOpen && (claude.data?.warn || claude.data?.blocked) && <span className="absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full bg-warn ring-2 ring-surface" aria-label="Budget is nearly used" />}
          </button><span className="tb-sep" aria-hidden />
          {(!workspace || focusOn) && <ModeSwitch value={mode} onChange={setMode} picked={lastA?.answer?.engine?.mode} />}{settings.data?.model_picker && <ModelPicker value={model} onChange={setModel} mode={mode} />}{(!workspace || focusOn) && <DepthSwitch value={depth} onChange={setDepth} />}{(!workspace || focusOn) && <span className="tb-sep" aria-hidden />}
          {(!workspace || focusOn) && <MemorySwitch value={memory} onChange={setMemory} learnAvailable={canLearn(claude.data)} offReason={learnOffReason(claude.data)} />}
        </div>
        <div id="tb-usage" className="tb-row tb-status" hidden={!usageOpen}>
          <ContextRing conversationId={cid} model={model} refreshKey={ctxKey} /><span className="tb-sep" aria-hidden />
          <ClaudeBudget /><KiroUsage busy={busy} /><UsageDetailsButton />
        </div>
      </div>
      {context && (context.incident_id || context.product_id) && <div className="border-b border-line bg-[rgb(var(--ai)/.06)] px-3 py-1.5 text-[12px] text-ink-2">Looking at: {context.incident_id || context.product_id}</div>}
      <div ref={scroller} onScroll={(e) => setJump(showJump(e.currentTarget))} className="fm-scroll min-h-0 flex-1 space-y-4 overflow-y-auto px-3 py-4 scroll-thin" role="region" aria-label="Conversation">
        {!turns.length && <Welcome context={context} avState={avState} />}
        {turns.map((t, i) => t.role === 'user'
          ? <div key={i} className="group flex flex-col items-end">
              {editing?.i === i
                ? <div className="clay-card w-full max-w-[85%] p-3" data-testid="edit-box">
                    <textarea autoFocus value={editing.text} onChange={(e) => setEditing({ i, text: e.target.value })} rows={3} aria-label="Edit your question"
                      onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void resend(i, editing.text) } if (e.key === 'Escape') setEditing(null) }}
                      className="clay-input min-h-[64px] w-full resize-y px-3 py-2 text-[13.5px] outline-none" />
                    <div className="mt-2 flex items-center justify-end gap-2">
                      <span className="meta mr-auto">The answer to this question, and everything after it, will be replaced.</span>
                      <button type="button" onClick={() => setEditing(null)} className="clay-btn px-3 py-1.5 text-[12.5px] font-semibold text-ink-2 cursor-pointer">Cancel</button>
                      <button type="button" onClick={() => void resend(i, editing.text)} disabled={!editing.text.trim() || busy} data-testid="edit-resend" className="clay-btn clay-btn-primary px-3.5 py-1.5 text-[12.5px] font-semibold cursor-pointer disabled:opacity-50">Save and resend</button>
                    </div>
                  </div>
                : <>
                    <div data-testid="user-bubble" className="so-user-bubble clay-bubble ml-auto w-fit max-w-[85%] px-4 py-2.5 text-[13.5px] font-medium">{t.text}</div>
                    <SentAttachments items={t.attachments || []} />
                    {!!t.message_id && !busy && <button type="button" onClick={() => setEditing({ i, text: t.text })} aria-label="Edit and resend" title="Edit and resend" data-testid="edit-question"
                      className="mt-1 inline-flex items-center gap-1 rounded-full px-2 py-1 text-[11.5px] text-ink-3 opacity-0 transition-opacity hover:text-ink focus-visible:opacity-100 group-hover:opacity-100 cursor-pointer"><Pencil className="h-3 w-3" aria-hidden />Edit</button>}
                  </>}
            </div>
          : <AssistantTurn key={i} t={t} question={turns[i - 1]?.text || ''} onAsk={send} isLatest={i === turns.length - 1} canDeeper={!!claude.data && !claude.data.claude_reason && !busy} deeperWith={claude.data?.insight_engine === 'kiro' ? 'Kiro' : 'Claude'}
              onDeeper={() => { const u = turns[i - 1]; if (u?.text) send(u.text, { deep: true }) }} />)}
        {reconnecting && <div data-testid="reattach-note" className="flex items-center gap-2 text-[12px] text-ink-3"><Loader2 className="h-3.5 w-3.5 animate-spin" />{reattachWhy === 'open' ? 'This chat is still running on the server. Catching up with its progress…' : 'Connection dropped. Re-attaching to the run on the server…'}</div>}
      </div>
      {workspace && turns.length > 0 && <div className="flex items-center border-t border-line/60 px-4 py-1.5" data-testid="avatar-strip"><AgentAvatar state={avState} size={44} /></div>}
      <div className="sr-only" role="status" aria-live="polite" data-testid="agent-announce">{announce}</div>
      <form className="fm-composer relative shrink-0 border-t border-line p-3" onSubmit={(e) => { e.preventDefault(); if (!qlen.over) void send(draft) }}
        onDragOver={(e) => { if (e.dataTransfer?.types?.includes('Files')) { e.preventDefault(); setDragging(true) } }} onDragLeave={(e) => { if (e.currentTarget === e.target) setDragging(false) }}
        onDrop={(e) => { if (e.dataTransfer?.files?.length) { e.preventDefault(); setDragging(false); attach.upload(Array.from(e.dataTransfer.files)) } }}>
        {dragging && <div className="clay-drop pointer-events-none absolute inset-2 z-10 grid place-items-center text-[13.5px] font-semibold text-ink" data-testid="drop-overlay">Drop files to attach them</div>}
        {queue.length > 0 && <p className="mb-1.5 text-[12px] text-ink-3" role="status" data-testid="queued">{queue.length} message{queue.length > 1 ? 's' : ''} queued: {queue.map((x) => `“${x.slice(0, 30)}”`).join(', ')}. <button type="button" className="link cursor-pointer" onClick={() => setQueue([])}>Clear</button></p>}
        <div className="clay-composer p-2">
          <PendingRow items={attach.items} onRemove={attach.remove} demo={attach.demo} />
          <div className="flex items-end gap-2">
            <AttachButton onFiles={attach.upload} />
            <SuggestMenu items={[...slashMatches(draft, skillSlash).map((s) => ({ key: s.cmd, label: s.label, hint: s.hint })), ...mentionMatches(draft).map((m) => ({ key: m.tag, label: '', hint: m.hint }))]}
              onPick={(k) => {
                const sl = [...SLASH, ...skillSlash].find((x) => x.cmd === k)
                if (sl) { if (k === '/summary' || k === '/detailed') { setDepth(k === '/summary' ? 'summary' : 'detailed'); setDraft('') } else setDraft(sl.prefix); inputRef.current?.focus() }
                else { setDraft(applyMention(draft, k)); inputRef.current?.focus() }
              }} />
            <textarea ref={inputRef} value={draft} onChange={(e) => setDraft(e.target.value)} rows={1} aria-label="Ask the agent"
              onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); if (!qlen.over) void send(draft) } }}
              onPaste={(e) => { const f = filesFromPaste(e); if (f.length) { e.preventDefault(); attach.upload(f) } }}
              placeholder="Ask about your data, or attach a file. Type / for intents, @ to mention" className="min-h-[44px] flex-1 resize-none overflow-y-hidden bg-transparent px-2 py-2 text-[13.5px] leading-relaxed outline-none" />
            {last?.streaming ? <Button key="stop" type="button" size="sm" variant="secondary" onClick={cancel} icon={<Square className="h-3.5 w-3.5" />}>Stop</Button>
              : <Button key="ask" type="submit" size="sm" variant="primary" disabled={(!draft.trim() && !attach.ready.length) || busy || attach.working || qlen.over} icon={<Send className="h-4 w-4" />} aria-label="Send">Ask</Button>}
          </div>
          {(longDraft || qlen.show) && <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-2 pt-1.5 text-[11.5px] text-ink-3" data-testid="composer-info">
            {qlen.over ? <span role="alert" className="font-semibold text-bad" data-testid="composer-over">{qlen.message}</span>
              : <span className={cn('tabular', qlen.show && 'font-semibold text-ink-2')} data-testid="composer-count" aria-live={qlen.show ? 'polite' : undefined}>{qlen.show ? qlen.counter : `${qlen.length.toLocaleString('en-US')} characters`}{attach.items.length ? ` · ${attach.items.length} attachment${attach.items.length > 1 ? 's' : ''}` : ''}</span>}
            {longDraft && <button type="button" className="link ml-auto cursor-pointer font-semibold" aria-pressed={boxBig} data-testid="composer-expand" onClick={() => { setBoxBig((v) => !v); inputRef.current?.focus() }}>{boxBig ? 'Collapse' : 'Expand'}</button>}
          </div>}
        </div>
      </form>
    </div>
  )
  if (!workspace) return chat
  return (
    <div ref={layerRef} className={cn('aw-grid-3 grid h-full min-h-0', focusOn && 'fm-on', fm.phase === 'leaving' && 'fm-leaving', fm.left && 'fm-left-open', fm.right && 'fm-right-open')} data-testid="analyst-workspace" data-focus={focusOn ? 'on' : 'off'}
      {...(focusOn ? { role: 'dialog', 'aria-modal': true, 'aria-label': 'Insight Agent, focus mode' } : {})}>
      <div id="fm-left" className="fm-left flex min-h-0 flex-col">
        <button type="button" className="fm-drawer-close" onClick={() => setDrawer('left', false)} aria-label="Close the chats and library panel" data-testid="focus-left-close">Close</button>
        <FocusSettings who={me?.email} />
        <div className="min-h-0 flex-1 overflow-hidden"><ChatRail items={convs.data?.items || []} current={cid} drafts={drafts} unread={unread} previous={previous} onBack={goBack} onSwitcher={() => setSwitcher(true)} onPick={(id) => void openChat(id)} onNew={newChat} onDelete={del} /></div>
        <AgentLibrary onAsk={(q) => void send(q)} onOpenChat={(id) => void openChat(id)}
          onCompose={(text) => { setDraft(text); requestAnimationFrame(() => { const el = inputRef.current; if (el) { el.focus(); el.setSelectionRange(text.length, text.length); el.scrollTop = el.scrollHeight } }) }} />
      </div>
      <div className="fm-chat min-h-0 min-w-0">{chat}</div>
      {focusOn && (fm.left || fm.right) && <button type="button" className="fm-scrim" tabIndex={-1} aria-hidden="true" data-testid="focus-scrim" onClick={() => { setDrawer('left', false); setDrawer('right', false) }} />}
      <div id="fm-right" className="fm-right-wrap"><AgentPanel turn={lastA ? { tools: lastA.tools, text: lastA.text, answer: lastA.answer as never } : undefined} /></div>
      <div className="sr-only" role="status" aria-live="polite" data-testid="focus-announce">{focusMsg}</div>
      <ChatSwitcher open={switcher} onClose={() => setSwitcher(false)} items={chatsForEnv(convs.data?.items || [], curEnv)} current={cid} drafts={drafts} unread={unread} onPick={(id) => void openChat(id)} onNew={newChat} />
    </div>
  )
}

function Welcome({ context, avState }: { context?: CopilotContext; avState: import('./agentAvatarState').AvatarState }) {
  const about = context?.incident_id || context?.product_id
  return (
    <div className="grid min-h-[240px] place-items-center py-8 text-center" data-testid="analyst-empty">
      <div className="max-w-sm">
        <div className="mx-auto flex justify-center"><AgentAvatar state={avState} size={96} showStatus={false} /></div>
        <p className="mt-3 text-[15px] font-semibold text-ink">{about ? `Ask about ${about}` : 'What would you like to look into?'}</p>
        <p className="mt-1 text-[12.5px] text-ink-3">Every number links to the query behind it. Attach a file or paste a screenshot to analyse it. Attached documents are kept for 2 days, then deleted.</p>
      </div>
    </div>
  )
}

function AssistantTurn({ t, question = '', onAsk, onDeeper, canDeeper, deeperWith = 'Claude', isLatest = true }: { deeperWith?: 'Claude' | 'Kiro'; t: Turn; question?: string; onAsk: (q: string, opts?: { chip?: boolean }) => void; onDeeper?: () => void; canDeeper?: boolean; isLatest?: boolean }) {
  const a = t.answer
  const [cards, setCards] = useState<ExportCard[]>([])
  const { palette: pal } = useChartPalette()
  const src = { text: t.text, tables: t.tables, charts: t.charts, answer: a as never }
  // A file was asked for in words (the router says so) and the engine made none (the evidence engine, or the agent without document tools):
  // make it here from the answer itself, in the format named in the question, so the person always gets a file card.
  const auto = useRef(false)
  useEffect(() => {
    if (auto.current || t.streaming || !t.message_id || !(t.route?.build_document || t.plan?.primary === 'file') || t.files.length || t.error || t.cancelled || /_?Claude stopped:|This answer is incomplete|usage limit/i.test(t.text) || !hasExportable(src)) return
    auto.current = true
    void exportAnswer(src, guessFormat(question), { palette: pal.id, dark: document.documentElement.classList.contains('dark'), question, download: false })
      .then((c) => setCards((x) => [...x, c])).catch(() => { auto.current = false })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [t.streaming, t.message_id, t.route?.build_document, t.plan?.primary, t.files.length])
  return (
    <div className="space-y-3" data-testid="assistant-turn">
      {t.plan && (
        <div className="rounded-lg border border-line bg-sunken/50 px-3 py-2">
          <div className="flex items-center gap-1.5 text-[12px] font-semibold text-ink-2"><AiMark className="h-3.5 w-3.5" />Plan{t.plan.intent ? ` · ${t.plan.intent}` : ''}</div>
          <ol className="mt-1 space-y-0.5 text-[12px] text-ink-2">{t.plan.steps.map((s, i) => {
            const done = t.tools.filter((x) => x.ok !== undefined).length > i || !t.streaming
            return <li key={i} className="flex items-center gap-1.5">{done ? <CheckCircle2 className="h-3 w-3 st-ok" /> : <span className="h-3 w-3 rounded-full border border-line-strong" />}{s}</li>
          })}</ol>
        </div>)}
      {!!t.tools.length && <div className="space-y-1">{t.tools.map((s, i) => <ToolRow key={`${s.id}-${i}`} s={s} />)}</div>}
      {t.status && t.streaming && <div className="flex items-center gap-2 text-[12.5px] text-ink-3"><Loader2 className="h-3.5 w-3.5 animate-spin so-ai-mark" />{t.status}…</div>}
      {t.datasets.length > 0 && <div className="space-y-1">{t.datasets.map((d, i) => <DatasetCard key={i} d={d} />)}</div>}
      {t.charts.map((c, i) => <ChartBoundary key={i} title={c.title}>{isDaaChart(c) ? <DaaChart spec={c} /> : needsAgentChart(c as never) ? <AgentChart spec={c as never} /> : <EvidenceChart spec={c} />}</ChartBoundary>)}
      {t.visuals.map((v, i) => <ChartBoundary key={`v${i}`} title={v.title}><DaaVisualFrame v={v} /></ChartBoundary>)}
      {t.diagrams.map((d, i) => <ChartBoundary key={`d${i}`} title={d.title}><DaaDiagram diagram={d} /></ChartBoundary>)}
      {(t.notices || []).map((n) => (
        <div key={n.code} role="status" data-testid="agent-notice" className={cn('flex items-start gap-2 rounded-xl px-3 py-2 text-[12.5px] text-ink ring-1', n.level === 'error' ? 'bg-bad/10 ring-bad/35' : 'bg-warn/10 ring-warn/35')}>
          <AlertCircle className={cn('mt-0.5 h-4 w-4 shrink-0', n.level === 'error' ? 'text-bad' : 'text-warn')} aria-hidden /><span>{n.text}</span>
        </div>))}
      {t.text && <div className={cn('so-prose text-[13.5px] leading-relaxed text-ink', t.streaming && 'so-caret')}><TrustText text={t.text} streaming={t.streaming} /></div>}
      {t.tables.map((tb, i) => <EvidenceTable key={i} t={tb} />)}
      <ExportCards cards={cards} />
      {t.files.filter((f) => (f as { view_url?: string }).view_url).map((f) => <LineageInline key={`v${f.report_id}`} title={f.title} viewUrl={(f as { view_url?: string }).view_url as string} downloadUrl={f.url} caption={(f as { caption?: string }).caption} />)}
      {t.files.map((f) => <a key={f.report_id} href={f.url} className="flex items-center gap-3 rounded-lg border border-line p-3 hover:bg-sunken" download><FileText className="h-5 w-5 text-brand-600" /><span className="flex-1"><span className="block text-[13px] font-semibold">{f.title}</span><span className="text-[12px] text-ink-3" data-testid="file-card-note">{fileCardNote(f)}</span>{!!f.warnings?.length && <span className="mt-0.5 block text-[12px] text-warn" data-testid="file-card-warning">{f.warnings[0]}</span>}</span><Download className="h-4 w-4 text-ink-3" /></a>)}
      {!!t.findings?.items.length && !t.streaming && <FindingsList f={t.findings} />}
      {t.cancelled && <div className="text-[12.5px] text-ink-3">Stopped. Ask again or say “continue”.</div>}
      {t.error && <div className="flex items-start gap-2 rounded-lg border border-bad/30 bg-bad/5 p-2.5 text-[12.5px] text-bad"><AlertCircle className="mt-0.5 h-4 w-4" /><span data-testid="turn-error">{t.error}{/[.!?]$/.test(t.error) ? '' : '.'}{!t.noRetry && <> <button className="underline" onClick={() => onAsk('continue', { chip: true })}>Retry</button></>}</span></div>}
      {a && (a.causes.length > 0 || a.recommendations.length > 0) && (
        <div className="grid gap-2">
          {a.causes.map((c, i) => <div key={i} className="rounded-lg border so-ai p-3"><div className="mb-1 text-[11.5px] font-bold so-ai-mark">Inferred cause · {c.confidence} confidence</div><div className="text-[13px]"><Markdown text={c.text} /></div><div className="mt-1 text-[11.5px] text-ink-3">Rule: {c.rule}{c.query_ids.length ? ` · evidence ${c.query_ids.join(', ')}` : ''}</div></div>)}
          {!!a.recommendations.length && <div className="rounded-lg border border-line p-3">
            <div className="mb-1.5 text-[12px] font-bold text-ink-2">Recommended actions</div>
            <ul className="space-y-1.5">{a.recommendations.map((r, i) => <li key={i} className="flex flex-wrap items-center justify-between gap-2 text-[13px]">
              <span className="flex items-center gap-1.5"><Wrench className="h-3.5 w-3.5 text-ink-3" />{r.text}{r.requires_approval && <span className="rounded bg-st-warn/15 px-1.5 text-[11px] font-semibold st-warn" style={{ background: 'rgb(var(--st-warn) / .12)' }}>needs approval</span>}</span>
              {r.incident_id && <Link to={`/incidents/${r.incident_id}?propose=${r.action_kind}#actions`} className="link text-[12.5px]">Review in incident</Link>}
            </li>)}</ul></div>}
        </div>)}
      {a?.engine?.used && !t.streaming && <div className="mb-1.5"><EngineBadge e={a.engine as never} /></div>}
      {a && <EvidencePanel steps={t.tools} provenance={a.provenance as never} answer={a as never} onAsk={onAsk} streaming={t.streaming} builtFile={t.files.length > 0} noticeCodes={(t.notices || []).map((n) => n.code)} />}
      {!t.streaming && isLatest && !!t.questions && <QuestionCard raw={t.questions} onSend={(x) => onAsk(x)} />}
      {!t.streaming && isLatest && !!t.followups?.length && <FollowupButtons items={t.followups} onAsk={(q) => onAsk(q)} />}
      {!t.streaming && t.message_id && (
        <div className="flex flex-wrap items-center gap-1.5">
          {canDeeper && a?.engine?.used === 'local' && onDeeper && <button onClick={onDeeper} data-testid="go-deeper" className="rounded-full border border-[rgb(var(--ai)/.5)] bg-[rgb(var(--ai)/.08)] px-2.5 py-1 text-[12px] font-semibold text-ink hover:bg-[rgb(var(--ai)/.15)] cursor-pointer" title={deeperWith === 'Kiro' ? 'Uses Kiro (counts toward your Kiro credits)' : 'Uses Claude (counts toward the monthly budget)'}>Go deeper with {deeperWith}</button>}
          {!!t.text.trim() && <AnswerCopy text={t.text} />}
          {(a || !!t.text.trim()) && !t.files.length && <AnswerExport src={src} question={question} env={a?.env} onCard={(c) => setCards((x) => [...x, c])} onDesigned={() => onAsk('Create a PDF report of this analysis')} />}
          {(a?.suggestions || []).map((s) => <button key={s} onClick={() => onAsk(s, { chip: true })} className="rounded-full border border-line px-2.5 py-1 text-[12px] text-ink-2 hover:border-[rgb(var(--ai)/.5)] hover:text-ink cursor-pointer">{s}</button>)}
          {t.elapsed != null && t.elapsed > 0 && <span className="text-[11.5px] text-ink-3 tabular" data-testid="answer-time">Took {fmtTook(t.elapsed)}</span>}
          <span className="ml-auto"><AnswerFeedback messageId={t.message_id as number} initial={t.feedback} /></span>
        </div>)}
    </div>
  )
}

/** What the checks on the finished answer found (figures against this run's results, chart sanity, file claims against the file itself), under the answer. */
function FindingsList({ f }: { f: NonNullable<Turn['findings']> }) {
  const open = f.items.filter((x) => !x.fixed)
  const fixed = f.items.length - open.length
  const tone = (s: string) => (s === 'block' ? 'text-bad' : s === 'warn' ? 'text-warn' : 'text-ink-3')
  const word = (s: string) => (s === 'block' ? 'Must fix' : s === 'warn' ? 'Check' : 'Note')
  return (
    <div className="rounded-lg border border-line bg-sunken/40 px-3 py-2" data-testid="answer-findings" role="group" aria-label="Checks on this answer">
      <div className="text-[12px] font-semibold text-ink-2">Checks on this answer{f.summary ? ` · ${f.summary.replace(/^Critique:\s*/i, '')}` : ''}{f.repaired ? ' · one repair pass ran' : ''}{fixed ? ` · ${fixed} fixed` : ''}</div>
      <ul className="mt-1 space-y-1 text-[12.5px] text-ink">
        {open.map((x, i) => <li key={i} className="flex items-start gap-2"><span className={cn('shrink-0 font-semibold', tone(x.severity))}>{word(x.severity)}</span><span className="break-words">{x.text}</span></li>)}
      </ul>
    </div>
  )
}

function ToolRow({ s }: { s: ToolStep }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="rounded-md border border-line/80 text-[12px]">
      <button onClick={() => s.query && setOpen(!open)} aria-expanded={open} className={cn('flex w-full items-center gap-2 px-2.5 py-1.5 text-left', s.query && 'cursor-pointer')}>
        {s.ok === undefined ? <Loader2 className="h-3.5 w-3.5 animate-spin text-ink-3" /> : s.ok ? <Database className="h-3.5 w-3.5 st-ok" /> : <AlertCircle className="h-3.5 w-3.5 st-crit" />}
        <span className="font-mono text-[11.5px] text-ink-2">{s.name}</span><span className="truncate text-ink-3">{s.purpose}</span>
        {s.query && <span className="ml-auto shrink-0 font-mono text-[11px] text-ink-3">{s.query.query_id} · {s.query.row_count} rows · {s.query.elapsed_ms} ms</span>}
        {s.error && <span className="ml-auto truncate st-crit">{s.error}</span>}
      </button>
      {s.summary && !s.query && <div className="truncate border-t border-line/60 px-2.5 py-1 text-[11.5px] text-ink-3" title={s.summary}>{s.summary}</div>}
      {!open && s.query?.sql && <div className="truncate border-t border-line/60 px-2.5 py-1 font-mono text-[11px] text-ink-3" title={s.query.sql} data-testid="step-sql">{s.query.sql.replace(/\s+/g, ' ')}</div>}
      {open && s.query && <div className="border-t border-line p-2"><pre className="overflow-x-auto rounded bg-sunken p-2 font-mono text-[11px] leading-snug">{s.query.sql}</pre>
        <EvidenceTable t={{ title: `${s.query.purpose} (first rows)`, query_id: s.query.query_id, columns: s.query.columns, rows: s.query.rows.slice(0, 8) }} /></div>}
    </div>
  )
}

function EvidenceTable({ t }: { t: { title: string; query_id: string; columns: string[]; rows: unknown[][] } }) {
  return (
    <div className="overflow-hidden rounded-lg border border-line">
      <div className="flex items-center justify-between bg-sunken/60 px-2.5 py-1.5 text-[12px]"><b>{t.title}</b><span className="font-mono text-[11px] text-ink-3">{t.query_id}</span></div>
      <div className="max-h-64 overflow-auto scroll-thin"><table data-plain className="w-full text-[11.5px]"><thead><tr>{t.columns.map((c) => <th key={c} scope="col" className="whitespace-nowrap border-b border-line px-2 py-1 text-left font-semibold text-ink-2">{c}</th>)}</tr></thead>
        <tbody>{t.rows.map((r, i) => <tr key={i} className="odd:bg-sunken/30">{r.map((v, j) => <td key={j} className="whitespace-nowrap px-2 py-1 tabular">{v == null ? <span className="text-ink-3">null</span> : String(v).replace('T', ' ').slice(0, 40)}</td>)}</tr>)}</tbody></table></div>
    </div>
  )
}

/** A chart in an answer: smooth, softly glowing in the workspace colour; switch line / area / bar, expand, download CSV. */
type EvKind = 'area' | 'line' | 'bar'
const EV_FROM: Record<string, EvKind> = { area: 'area', line: 'line', bar: 'bar', stacked: 'bar', horizontal: 'bar' }
/** The line / area / bar chart under an answer (and on the Products and Incidents pages). It sits in the shared ChartFrame, so it gets the palette, the full-screen focus layer, the hover feel and the report downloads. */
export function EvidenceChart({ spec, height = 220 }: { spec: ChartSpec; height?: number }) {
  const [kind, setKind] = useState<EvKind>('area')
  const gid = useRef(`ec${Math.random().toString(36).slice(2, 8)}`).current
  const data = spec.x.map((x, i) => ({ x, v: spec.series[0]?.data[i], band: spec.band?.upper != null && spec.band?.lower != null ? [spec.band.lower, spec.band.upper] : undefined }))
  const k = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : String(n))
  const plot = (ctx: ChartCtx) => {
    const reduce = ctx.reduce || ctx.lite
    const want: EvKind = ctx.type !== 'auto' && EV_FROM[ctx.type] ? EV_FROM[ctx.type] : kind
    const colour = ctx.colors[0] || 'rgb(var(--brand-500))'
    const h = ctx.focus ? Math.max(320, Math.round(window.innerHeight - 260)) : height
    return (
      <div style={{ height: h }}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={data} margin={{ top: 8, right: 10, bottom: 0, left: 0 }}>
            <defs><linearGradient id={gid} x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor={colour} stopOpacity=".38" /><stop offset="1" stopColor={colour} stopOpacity="0" /></linearGradient></defs>
            <CartesianGrid className="chart-grid" stroke="rgb(var(--line))" vertical={false} />
            <XAxis dataKey="x" tick={{ fontSize: 12, fill: 'rgb(var(--ink-3))' }} axisLine={false} tickLine={false} tickFormatter={(v: string) => String(v).slice(5)} minTickGap={18} />
            <YAxis tick={{ fontSize: 12, fill: 'rgb(var(--ink-3))' }} axisLine={false} tickLine={false} tickFormatter={k} width={44} />
            <Tooltip formatter={(v: unknown, n: string) => (n === 'band' && Array.isArray(v) ? [`${fmtN(v[0])} – ${fmtN(v[1])}`, 'Expected band'] : [fmtN(v as number), spec.series[0]?.name || 'value'])} labelStyle={{ fontWeight: 600 }}
              contentStyle={{ fontSize: 12.5, borderRadius: 14, background: 'rgb(var(--surface) / .94)', border: '1px solid rgb(var(--line))', color: 'rgb(var(--ink))', boxShadow: '0 18px 40px -18px rgb(0 0 0 / .45)' }} />
            {data[0]?.band && <Area className="chart-band" type="monotone" dataKey="band" stroke="none" fill={colour} fillOpacity={0.1} connectNulls isAnimationActive={false} name="band" />}
            {want === 'bar'
              ? <Bar dataKey="v" name={spec.series[0]?.name} fill={colour} radius={[8, 8, 3, 3]} maxBarSize={ctx.focus ? 34 : 18} isAnimationActive={!reduce} animationDuration={700} animationEasing="ease-out" />
              : want === 'area'
                ? <Area className="chart-main" type="monotone" dataKey="v" name={spec.series[0]?.name} stroke={colour} strokeWidth={2.6} fill={`url(#${gid})`} connectNulls dot={false} activeDot={{ r: 5, strokeWidth: 3 }} isAnimationActive={!reduce} animationDuration={900} animationEasing="ease-out" />
                : <Line className="chart-main" type="monotone" dataKey="v" name={spec.series[0]?.name} stroke={colour} strokeWidth={2.6} dot={false} activeDot={{ r: 5, strokeWidth: 3 }} connectNulls isAnimationActive={!reduce} animationDuration={900} animationEasing="ease-out" />}
            {(spec.annotations || []).map((a) => <ReferenceLine key={a.x + a.label} x={a.x} stroke="rgb(var(--st-crit))" strokeDasharray="3 4" label={{ value: a.label, fontSize: 12, fill: 'rgb(var(--st-crit))', position: 'insideTopRight' }} />)}
          </ComposedChart>
        </ResponsiveContainer>
      </div>)
  }
  const kinds = (
    <div role="radiogroup" aria-label="Chart type" className="mb-1.5 flex w-fit rounded-full border border-line bg-sunken p-0.5">
      {([['area', 'Area', <Waves key="a" className="h-3.5 w-3.5" />], ['line', 'Line', <LineChart key="l" className="h-3.5 w-3.5" />], ['bar', 'Bars', <BarChart3 key="b" className="h-3.5 w-3.5" />]] as [EvKind, string, ReactNode][]).map(([v, l, ic]) => (
        <button key={v} type="button" role="radio" aria-checked={kind === v} aria-label={l} title={l} onClick={() => setKind(v)} data-testid={`chart-kind-${v}`}
          className={cn('rounded-full p-1.5 transition-colors cursor-pointer', kind === v ? 'bg-brand-50 text-ink ring-1 ring-brand-500/40' : 'text-ink-3 hover:text-ink')}>{ic}</button>))}
    </div>)
  const bridged = spec.series[0]?.data.some((v) => v == null)
  return (
    <ChartFrame title={spec.title} showTitle spec={spec as never} paletteAware testId="evidence-chart" className="rounded-2xl border border-line bg-surface p-3"
      types={['line', 'area', 'bar']} canLabels={false} canZoom canNormalize={false}
      note={bridged ? 'Days with no load expected (for example Sundays) are bridged; switch to bars to see each day on its own.' : undefined}>
      {(ctx) => <>{!ctx.focus && kinds}{plot(ctx)}</>}
    </ChartFrame>
  )
}

export function CopilotPage() {
  return (
    <div className="space-y-4">
      <div className="grid items-stretch gap-3 lg:grid-cols-[minmax(0,0.62fr)_minmax(0,1.15fr)_minmax(0,1.5fr)]" data-testid="analyst-header">
        <section className="so-panel flex items-center gap-3 px-4 py-3" data-testid="analyst-title" aria-label="Analyst">
          <span className="clay-chip grid h-11 w-11 shrink-0 place-items-center text-brand-600"><Sparkles className="h-[18px] w-[18px]" aria-hidden /></span>
          <div className="min-w-0"><h1 className="text-[20px] font-semibold leading-tight tracking-tight text-ink">Analyst</h1><p className="text-[12px] leading-snug text-ink-3" title="Answers come with the queries behind them. Your chats stay private to you.">Cited answers, private to you</p></div>
        </section>
        <JiraCard /><AiEngineCard />
      </div>
      <div className="so-panel h-[calc(100vh-360px)] min-h-[520px] overflow-hidden lg:h-[calc(100vh-278px)]"><CopilotPanel context={{ page: 'copilot' }} workspace /></div>
    </div>
  )
}

export function Pill({ children }: { children: ReactNode }) { return <span className="rounded-full bg-sunken px-2 py-0.5 text-[11.5px] text-ink-2">{children}</span> }

