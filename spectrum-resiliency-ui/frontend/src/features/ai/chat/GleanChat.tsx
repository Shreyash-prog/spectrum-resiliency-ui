// Floating "Ask Claude" assistant, on every page. Conversations are kept per
// user in this browser. Messages can be edited and re-sent, deleted, copied
// and regenerated; answers stream in and can be stopped.
import { useEffect, useMemo, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { Check, Copy, History, Maximize2, MessageSquarePlus, Minimize2, Pencil, RotateCcw, Send, Sparkles, Square, Trash2, X } from 'lucide-react'
import { toast } from 'sonner'
import { useAuth } from '@/lib/auth'
import { ask, useBridge, aiName } from '@/lib/gleanBridge'
import { cn, copyText, timeAgo } from '@/lib/utils'
import { Button, Switch } from '@/components/ui/core'
import { showBridgeSetup } from '../bridge/BridgeStatus'
import { Markdown } from './Markdown'

type Msg = { id: string; role: 'user' | 'assistant'; text: string; t: number; error?: boolean; ms?: number; via?: string }
type Conv = { id: string; title: string; t: number; msgs: Msg[] }
const uid = () => Math.random().toString(36).slice(2, 10) + Date.now().toString(36)
const MAX_CONVS = 50

function load(key: string): Conv[] {
  try { return JSON.parse(localStorage.getItem(key) || '[]') } catch { return [] }
}
function save(key: string, convs: Conv[]) {
  try { localStorage.setItem(key, JSON.stringify(convs.slice(0, MAX_CONVS))) } catch { /* storage full or blocked */ }
}

const PREAMBLE = 'You are the assistant inside the Spectrum Resiliency Studio, a tool for data engineers managing exception-handling and file-export framework configs, data quality trends and Oracle SQL. Answer concisely. Use Oracle SQL for any SQL and keep it read-only (SELECT only).'

// The Claude conversation currently open: we stay in it while the user keeps
// talking in the same conversation (Claude remembers it, so only the new
// question is sent); anything else starts a fresh Claude chat with a transcript.
let gleanThread: { conv: string; n: number } | null = null

export function GleanChat() {
  const { user } = useAuth()
  const b = useBridge()
  const loc = useLocation()
  const key = `rs_chat:${user?.email || 'anon'}`
  const [convs, setConvs] = useState<Conv[]>(() => load(key))
  const [cur, setCur] = useState<string | null>(() => load(key)[0]?.id || null)
  const [open, setOpen] = useState(false)
  const [big, setBig] = useState(false)
  const [history, setHistory] = useState(false)
  const [draft, setDraft] = useState('')
  const [withPage, setWithPage] = useState(false)
  const [streaming, setStreaming] = useState<{ conv: string; text: string } | null>(null)
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null)
  const abort = useRef<AbortController | null>(null)
  const scroller = useRef<HTMLDivElement>(null)
  useEffect(() => { setConvs(load(key)) }, [key])
  useEffect(() => save(key, convs), [key, convs])
  const conv = convs.find((c) => c.id === cur) || null
  const ready = b.state === 'connected' || b.state === 'demo'
  useEffect(() => { scroller.current?.scrollTo({ top: scroller.current.scrollHeight }) }, [conv?.msgs.length, streaming?.text, open])
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape' && open) setOpen(false) }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [open])

  const update = (id: string, f: (c: Conv) => Conv) => setConvs((cs) => cs.map((c) => (c.id === id ? f(c) : c)))

  async function respond(c: Conv, msgs: Msg[], fresh: boolean) {
    const last = msgs[msgs.length - 1]
    const page = withPage ? `\n\n(The user is on the Studio page "${document.title}" at ${loc.pathname}.)` : ''
    const sameThread = !fresh && gleanThread?.conv === c.id && gleanThread.n === msgs.length - 1
    const prompt = sameThread ? last.text + page
      : `${PREAMBLE}\n\n${msgs.slice(-9, -1).map((m) => `${m.role === 'user' ? 'User' : 'Assistant'}: ${m.text.slice(0, 2000)}`).join('\n\n')}${msgs.length > 1 ? '\n\n' : ''}User: ${last.text}${page}`
    abort.current = new AbortController()
    setStreaming({ conv: c.id, text: '' })
    const r = await ask(prompt, { newChat: !sameThread, onPartial: (t) => setStreaming({ conv: c.id, text: t }), signal: abort.current.signal, role: 'chat' })
    setStreaming(null)
    abort.current = null
    const reply: Msg = r.ok ? { id: uid(), role: 'assistant', text: r.text || '(empty answer)', t: Date.now(), ms: r.ms, via: r.via }
      : { id: uid(), role: 'assistant', text: r.error || 'No answer', t: Date.now(), error: true }
    gleanThread = r.ok ? { conv: c.id, n: msgs.length + 1 } : null
    update(c.id, (x) => ({ ...x, msgs: [...msgs, reply], t: Date.now() }))
  }

  function send(text = draft) {
    const q = text.trim()
    if (!q || streaming) return
    if (!ready) return showBridgeSetup()
    const m: Msg = { id: uid(), role: 'user', text: q, t: Date.now() }
    let c = conv
    if (!c) {
      c = { id: uid(), title: q.slice(0, 60), t: Date.now(), msgs: [] }
      setConvs((cs) => [c!, ...cs])
      setCur(c.id)
    }
    const msgs = [...c.msgs, m]
    update(c.id, (x) => ({ ...x, msgs }))
    setDraft('')
    respond(c, msgs, false)
  }

  function saveEdit() {
    if (!conv || !editing) return
    const idx = conv.msgs.findIndex((m) => m.id === editing.id)
    const msgs = [...conv.msgs.slice(0, idx), { ...conv.msgs[idx], text: editing.text.trim(), t: Date.now() }]
    setEditing(null)
    update(conv.id, (x) => ({ ...x, msgs, title: idx === 0 ? editing.text.trim().slice(0, 60) : x.title }))
    respond(conv, msgs, true)
  }

  function remove(id: string) {
    if (!conv) return
    const idx = conv.msgs.findIndex((m) => m.id === id)
    const m = conv.msgs[idx]
    // deleting a question also deletes the answer to it
    const drop = m.role === 'user' && conv.msgs[idx + 1]?.role === 'assistant' ? 2 : 1
    gleanThread = null
    update(conv.id, (x) => ({ ...x, msgs: x.msgs.filter((_, k) => k < idx || k >= idx + drop) }))
  }

  function regenerate() {
    if (!conv) return
    const msgs = conv.msgs[conv.msgs.length - 1]?.role === 'assistant' ? conv.msgs.slice(0, -1) : conv.msgs
    update(conv.id, (x) => ({ ...x, msgs }))
    respond(conv, msgs, true)
  }

  const sorted = useMemo(() => [...convs].sort((a, z) => z.t - a.t), [convs])
  const lastAssistant = conv?.msgs.length ? conv.msgs[conv.msgs.length - 1] : null

  return (
    <>
      {!open && (
        <button onClick={() => setOpen(true)} data-testid="chat-open" aria-label={`Ask ${aiName()}`}
          className="fixed bottom-5 right-5 z-50 grid h-14 w-14 place-items-center rounded-full bg-[linear-gradient(135deg,#0B66C3,#0E9AA7_55%,#06B6D4)] text-white shadow-[0_14px_34px_-10px_rgb(124_58_237/.7)] transition-transform hover:scale-105 cursor-pointer">
          <Sparkles className="h-6 w-6" />
          <span className={cn('absolute right-1 top-1 h-3 w-3 rounded-full ring-2 ring-white', b.state === 'connected' ? 'bg-ok' : b.state === 'demo' ? 'bg-info' : 'bg-warn')} />
        </button>
      )}
      {open && (
        <section data-testid="chat-panel" aria-label={`Ask ${aiName()}`}
          className={cn('fixed z-50 flex flex-col overflow-hidden border border-line bg-raised shadow-[0_30px_80px_-20px_rgb(15_23_42/.45)] animate-fade-up',
            big ? 'inset-3 rounded-2xl sm:inset-8' : 'inset-x-2 bottom-2 top-16 rounded-2xl sm:inset-auto sm:bottom-5 sm:right-5 sm:h-[620px] sm:w-[420px]')}>
          <header className="flex items-center gap-2 bg-[linear-gradient(120deg,#0B1F3A,#0E4A7A)] px-3 py-2.5 text-white">
            <Sparkles className="h-4 w-4 text-[#7DD3FC]" />
            <div className="min-w-0 flex-1">
              <div className="truncate text-[14px] font-bold">{conv?.title || `Ask ${aiName()}`}</div>
              <div className="text-[12px] text-white/80">{b.state === 'connected' ? `Answers from your ${aiName()}` : b.state === 'demo' ? 'Demo: sample answers' : `${aiName()} is not connected`}</div>
            </div>
            <IconBtn label="Conversations" onClick={() => setHistory(!history)} active={history}><History className="h-4 w-4" /></IconBtn>
            <IconBtn label="New chat" onClick={() => { setCur(null); setHistory(false); gleanThread = null }} testId="chat-new"><MessageSquarePlus className="h-4 w-4" /></IconBtn>
            <IconBtn label={big ? 'Smaller' : 'Larger'} onClick={() => setBig(!big)}>{big ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}</IconBtn>
            <IconBtn label="Close" onClick={() => setOpen(false)}><X className="h-4 w-4" /></IconBtn>
          </header>

          <div className="relative flex min-h-0 flex-1">
            {history && (
              <aside className="absolute inset-0 z-10 overflow-y-auto bg-raised p-2 scroll-thin sm:static sm:w-56 sm:shrink-0 sm:border-r sm:border-line" data-testid="chat-history">
                {!sorted.length && <p className="p-3 text-[12.5px] text-ink-3">No conversations yet.</p>}
                {sorted.map((c) => <ConvRow key={c.id} c={c} active={c.id === cur} onOpen={() => { setCur(c.id); setHistory(false) }}
                  onRename={(t) => update(c.id, (x) => ({ ...x, title: t }))}
                  onDelete={() => { setConvs((cs) => cs.filter((x) => x.id !== c.id)); if (cur === c.id) setCur(null) }} />)}
              </aside>
            )}
            <div ref={scroller} className="min-w-0 flex-1 space-y-3 overflow-y-auto px-3 py-3 scroll-thin" data-testid="chat-messages">
              {!conv?.msgs.length && !streaming && (
                <div className="mt-8 px-3 text-center">
                  <div className="mx-auto mb-3 grid h-12 w-12 place-items-center rounded-2xl bg-[linear-gradient(135deg,#0B66C3,#0E9AA7)] text-white"><Sparkles className="h-6 w-6" /></div>
                  <div className="font-bold">Ask anything about your data or configs</div>
                  <div className="mt-3 grid gap-1.5">{['Write a SELECT to find duplicate keys in CHARTER.LABOR_SNAPSHOT_INT', 'What does a retry backoff of 2 s with max 30 s mean?', 'Explain ORA-01745 in one paragraph'].map((s) => (
                    <button key={s} className="rounded-lg border border-line px-3 py-2 text-left text-[12.5px] text-ink-2 hover:border-brand-400 hover:text-ink cursor-pointer" onClick={() => send(s)}>{s}</button>
                  ))}</div>
                </div>
              )}
              {conv?.msgs.map((m) => (
                <div key={m.id} className={cn('group flex', m.role === 'user' ? 'justify-end' : 'justify-start')} data-testid={`chat-msg-${m.role}`}>
                  <div className={cn('max-w-[88%]', m.role === 'user' && 'items-end')}>
                    {editing?.id === m.id ? (
                      <div className="w-[300px] max-w-full rounded-2xl border border-brand-400 bg-surface p-2">
                        <textarea autoFocus value={editing.text} onChange={(e) => setEditing({ ...editing, text: e.target.value })} rows={3} className="w-full resize-none bg-transparent text-[13.5px] outline-none" aria-label="Edit message" />
                        <div className="flex justify-end gap-1.5"><Button size="sm" variant="ghost" onClick={() => setEditing(null)}>Cancel</Button><Button size="sm" variant="primary" onClick={saveEdit} disabled={!editing.text.trim()} data-testid="chat-save-edit">Save & send</Button></div>
                      </div>
                    ) : (
                      <div className={cn('rounded-2xl px-3.5 py-2', m.role === 'user' ? 'bg-[linear-gradient(135deg,#0B66C3,#1A8BEA)] text-white' : m.error ? 'border border-bad/30 bg-bad/[0.06] text-bad' : 'border border-line bg-surface text-ink')}>
                        {m.role === 'user' ? <div className="whitespace-pre-wrap text-[13.5px]">{m.text}</div> : <Markdown text={m.text} />}
                      </div>
                    )}
                    {editing?.id !== m.id && (
                      <div className={cn('mt-0.5 flex items-center gap-0.5 text-ink-3 opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100', m.role === 'user' ? 'justify-end' : 'justify-start')}>
                        <span className="px-1 text-[12px]">{timeAgo(new Date(m.t).toISOString())}{m.ms ? ` · ${(m.ms / 1000).toFixed(1)} s` : ''}</span>
                        <MiniBtn label="Copy" onClick={async () => toast[(await copyText(m.text)) ? 'success' : 'error']('Copied')}><Copy className="h-3 w-3" /></MiniBtn>
                        {m.role === 'user' && !streaming && <MiniBtn label="Edit" onClick={() => setEditing({ id: m.id, text: m.text })} testId="chat-edit"><Pencil className="h-3 w-3" /></MiniBtn>}
                        {m.role === 'assistant' && m === lastAssistant && !streaming && <MiniBtn label="Regenerate" onClick={regenerate} testId="chat-regenerate"><RotateCcw className="h-3 w-3" /></MiniBtn>}
                        {!streaming && <MiniBtn label="Delete" onClick={() => remove(m.id)} testId="chat-delete"><Trash2 className="h-3 w-3" /></MiniBtn>}
                      </div>
                    )}
                  </div>
                </div>
              ))}
              {streaming && streaming.conv === conv?.id && (
                <div className="flex justify-start" data-testid="chat-streaming">
                  <div className="max-w-[88%] rounded-2xl border border-line bg-surface px-3.5 py-2">
                    {streaming.text ? <Markdown text={streaming.text} /> : <span className="inline-flex gap-1 py-1">{[0, 1, 2].map((i) => <span key={i} className="h-1.5 w-1.5 rounded-full bg-brand-500 motion-safe:animate-bounce" style={{ animationDelay: `${i * 120}ms` }} />)}</span>}
                  </div>
                </div>
              )}
            </div>
          </div>

          <footer className="border-t border-line p-2.5">
            {!ready && b.state !== 'checking' && (
              <button onClick={() => showBridgeSetup()} className="mb-2 w-full rounded-lg bg-warn/10 px-3 py-2 text-left text-[12.5px] text-warn cursor-pointer" data-testid="chat-need-bridge">
                Connect {aiName()} to chat with it. <b>Connect</b>
              </button>
            )}
            <div className="flex items-end gap-2 rounded-xl border border-line bg-surface px-2.5 py-1.5 focus-within:border-brand-400">
              <textarea value={draft} onChange={(e) => setDraft(e.target.value)} rows={Math.min(6, Math.max(1, draft.split('\n').length))} placeholder={ready ? `Ask ${aiName()}…  (Enter to send, Shift+Enter for a new line)` : `Connect ${aiName()} first`}
                onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() } }} disabled={!ready}
                className="max-h-40 min-h-[24px] flex-1 resize-none bg-transparent py-1 text-[13.5px] outline-none" aria-label="Message" data-testid="chat-input" />
              {streaming ? <IconBtn label="Stop" onClick={() => abort.current?.abort()} dark testId="chat-stop"><Square className="h-4 w-4" /></IconBtn>
                : <IconBtn label="Send" onClick={() => send()} dark disabled={!draft.trim() || !ready} testId="chat-send"><Send className="h-4 w-4" /></IconBtn>}
            </div>
            <div className="mt-1.5 flex items-center justify-between px-1"><Switch checked={withPage} onChange={setWithPage} label={<span className="text-[12px] text-ink-3">Tell {aiName()} which page I am on</span>} /><span className="text-[12px] text-ink-3">Kept in this browser only</span></div>
          </footer>
        </section>
      )}
    </>
  )
}

function IconBtn({ label, onClick, children, active, dark, disabled, testId }: { label: string; onClick: () => void; children: React.ReactNode; active?: boolean; dark?: boolean; disabled?: boolean; testId?: string }) {
  return <button aria-label={label} title={label} onClick={onClick} disabled={disabled} data-testid={testId}
    className={cn('grid h-8 w-8 shrink-0 place-items-center rounded-lg transition-colors cursor-pointer disabled:cursor-not-allowed disabled:opacity-40', dark ? 'bg-brand-600 text-white hover:bg-brand-700' : active ? 'bg-white/20 text-white' : 'text-white/90 hover:bg-white/10 hover:text-white')}>{children}</button>
}
function MiniBtn({ label, onClick, children, testId }: { label: string; onClick: () => void; children: React.ReactNode; testId?: string }) {
  return <button aria-label={label} title={label} onClick={onClick} data-testid={testId} className="grid h-6 w-6 place-items-center rounded hover:bg-sunken hover:text-ink cursor-pointer">{children}</button>
}

function ConvRow({ c, active, onOpen, onRename, onDelete }: { c: Conv; active: boolean; onOpen: () => void; onRename: (t: string) => void; onDelete: () => void }) {
  const [edit, setEdit] = useState<string | null>(null)
  return (
    <div className={cn('group mb-0.5 flex items-center gap-1 rounded-lg px-2 py-1.5', active ? 'bg-brand-50 dark:bg-brand-500/10' : 'hover:bg-sunken')}>
      {edit != null ? (
        <>
          <input autoFocus value={edit} onChange={(e) => setEdit(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && edit.trim()) { onRename(edit.trim()); setEdit(null) } if (e.key === 'Escape') setEdit(null) }} className="min-w-0 flex-1 rounded border border-line bg-surface px-1.5 py-0.5 text-[12.5px]" aria-label="Conversation name" />
          <MiniBtn label="Save name" onClick={() => { if (edit.trim()) onRename(edit.trim()); setEdit(null) }}><Check className="h-3 w-3" /></MiniBtn>
        </>
      ) : (
        <>
          <button className="min-w-0 flex-1 text-left cursor-pointer" onClick={onOpen}>
            <div className="truncate text-[12.5px] font-semibold">{c.title}</div>
            <div className="text-[12px] text-ink-3">{c.msgs.length} messages · {timeAgo(new Date(c.t).toISOString())}</div>
          </button>
          <span className="flex opacity-0 group-hover:opacity-100 focus-within:opacity-100">
            <MiniBtn label="Rename" onClick={() => setEdit(c.title)}><Pencil className="h-3 w-3" /></MiniBtn>
            <MiniBtn label="Delete conversation" onClick={onDelete} testId="chat-delete-conv"><Trash2 className="h-3 w-3" /></MiniBtn>
          </span>
        </>
      )}
    </div>
  )
}
