// The chat list: your chats grouped by project, with Pinned on top. Rename, pin, move to a project and delete from each chat's menu; a Running dot while an answer is being
// written, a New answer dot when a chat finished while you were elsewhere, and a Draft marker when you left something unsent. Search covers titles and message text.
import { useEffect, useMemo, useRef, useState, type DragEvent, type KeyboardEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Check, ChevronDown, ChevronRight, Ellipsis, FolderInput, FolderPlus, History, MessageSquarePlus, Pencil, Pin, PinOff, Search, Trash2, X } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { cn } from '@/lib/utils'
import { buildSections, chatsForEnv, chatTitle, validName, type Conv, type Project } from './chatList'
import { useEnv } from '@/lib/env'

const COLORS: Record<string, string> = { blue: '47 128 237', teal: '20 184 166', green: '34 160 107', amber: '217 164 6', orange: '234 120 40', rose: '225 80 110', slate: '100 116 139' }
const COLOR_NAMES = Object.keys(COLORS)
const dot = (c?: string) => `rgb(${COLORS[c || 'blue'] || COLORS.blue})`
const LS = 'so_rail'

function readRail(): { collapsed: string[]; filter: string } { try { return { collapsed: [], filter: '', ...JSON.parse(localStorage.getItem(LS) || '{}') } } catch { return { collapsed: [], filter: '' } } }
function writeRail(v: { collapsed: string[]; filter: string }) { try { localStorage.setItem(LS, JSON.stringify(v)) } catch { /* private window */ } }

type Props = { items: Conv[]; current: number | null; drafts: ReadonlySet<string>; unread: ReadonlySet<number>; previous?: { id: number | null; title: string } | null; onBack?: () => void; onSwitcher?: () => void; onPick: (id: number) => void; onNew: () => void; onDelete: (id: number) => void }

export function ChatRail({ items, current, drafts, unread, previous, onBack, onSwitcher, onPick, onNew, onDelete }: Props) {
  const qc = useQueryClient()
  const [q, setQ] = useState('')
  const [dq, setDq] = useState('')
  const [askDel, setAskDel] = useState<number | null>(null)
  const [renaming, setRenaming] = useState<number | null>(null)
  const [renameText, setRenameText] = useState('')
  const [menu, setMenu] = useState<{ id: number; sub: boolean } | null>(null)
  const [pmenu, setPmenu] = useState<number | null>(null)
  const [newProject, setNewProject] = useState<{ forChat: number | null } | null>(null)
  const [projectText, setProjectText] = useState('')
  const [renamingProject, setRenamingProject] = useState<number | null>(null)
  const [rail, setRail] = useState(readRail)
  const { env } = useEnv()                                         // the chat list follows the environment switcher: DEV chats on DEV, QA on QA, PROD on PROD
  const [dropOn, setDropOn] = useState<string | null>(null)
  const navRef = useRef<HTMLElement>(null)

  const projects = useQuery({ queryKey: ['copilot-projects'], queryFn: () => api<{ items: Project[] }>('/copilot/projects'), staleTime: 15_000 })
  useEffect(() => { const t = setTimeout(() => setDq(q.trim().length >= 2 ? q.trim() : ''), 250); return () => clearTimeout(t) }, [q])
  const found = useQuery({ queryKey: ['copilot-convs-q', dq], enabled: !!dq, queryFn: () => api<{ items: Conv[] }>(`/copilot/conversations?q=${encodeURIComponent(dq)}`) })
  const projectList = projects.data?.items || []

  const shown = useMemo(() => {
    const base = chatsForEnv(items, env)
    if (!q.trim()) return base
    const needle = q.trim().toLowerCase()
    const ids = new Set((found.data?.items || []).map((c) => c.conversation_id))            // titles and message text, from the server
    return base.filter((c) => chatTitle(c).toLowerCase().includes(needle) || ids.has(c.conversation_id))
  }, [items, q, found.data, env])
  const filter: number | 'none' | null = rail.filter === 'none' ? 'none' : rail.filter ? Number(rail.filter) : null
  const sections = useMemo(() => buildSections(shown, projectList, new Set(rail.collapsed), filter), [shown, projectList, rail.collapsed, filter])
  const setRailState = (next: { collapsed: string[]; filter: string }) => { setRail(next); writeRail(next) }
  const toggle = (key: string) => setRailState({ ...rail, collapsed: rail.collapsed.includes(key) ? rail.collapsed.filter((k) => k !== key) : [...rail.collapsed, key] })

  // the open chat is always in view in the list
  useEffect(() => { if (current != null) navRef.current?.querySelector<HTMLElement>(`[data-chat="${current}"]`)?.scrollIntoView({ block: 'nearest' }) }, [current, items.length, rail.collapsed, rail.filter])
  useEffect(() => {
    if (!menu && pmenu == null) return
    const off = (e: MouseEvent) => { if (!(e.target as HTMLElement).closest('[data-menu-root]')) { setMenu(null); setPmenu(null) } }
    window.addEventListener('pointerdown', off); return () => window.removeEventListener('pointerdown', off)
  }, [menu, pmenu])

  const refresh = () => { qc.invalidateQueries({ queryKey: ['copilot-convs'] }); qc.invalidateQueries({ queryKey: ['copilot-projects'] }); qc.invalidateQueries({ queryKey: ['copilot-convs-q'] }) }
  const patch = async (id: number, body: Record<string, unknown>, ok?: string) => {
    try { await api(`/copilot/conversations/${id}`, { method: 'PATCH', body }); if (ok) toast.success(ok); refresh() } catch (e) { toast.error((e as Error).message || 'Could not save that change'); refresh() }
  }
  const commitRename = async (id: number) => {
    const name = validName(renameText)
    if (!name) { toast.error('A chat name is 1 to 120 characters.'); return }
    setRenaming(null)
    qc.setQueryData<{ items: Conv[] }>(['copilot-convs'], (d) => d && { items: d.items.map((c) => (c.conversation_id === id ? { ...c, title: name } : c)) })     // optimistic
    await patch(id, { title: name })
  }
  const createProject = async () => {
    const name = validName(projectText, 60)
    if (!name) { toast.error('A project name is 1 to 60 characters.'); return }
    try {
      const p = await api<Project>('/copilot/projects', { method: 'POST', body: { name, color: COLOR_NAMES[projectList.length % COLOR_NAMES.length] } })
      if (newProject?.forChat != null) await api(`/copilot/conversations/${newProject.forChat}`, { method: 'PATCH', body: { project_id: p.project_id } })
      setNewProject(null); setProjectText(''); refresh()
    } catch (e) { toast.error((e as Error).message || 'Could not create the project') }
  }
  const renameProject = async (id: number, name: string) => {
    const n = validName(name, 60); setRenamingProject(null)
    if (!n) return
    try { await api(`/copilot/projects/${id}`, { method: 'PATCH', body: { name: n } }); refresh() } catch (e) { toast.error((e as Error).message) }
  }
  const deleteProject = async (id: number) => {
    setPmenu(null)
    try { await api(`/copilot/projects/${id}`, { method: 'DELETE' }); if (rail.filter === String(id)) setRailState({ ...rail, filter: '' }); toast.success('Project removed. Its chats are still here, under No project.'); refresh() } catch (e) { toast.error((e as Error).message) }
  }

  const onDragStart = (e: DragEvent, id: number) => { e.dataTransfer.setData('text/x-chat', String(id)); e.dataTransfer.effectAllowed = 'move' }
  const onDrop = (e: DragEvent, projectId: number | null, key: string) => {
    e.preventDefault(); setDropOn(null)
    const id = Number(e.dataTransfer.getData('text/x-chat')); if (!id) return
    if (key === 'pinned') void patch(id, { pinned: true }, 'Pinned')
    else void patch(id, projectId == null ? { clear_project: true, pinned: false } : { project_id: projectId }, projectId == null ? 'Moved out of its project' : 'Moved to the project')
  }
  const menuKeys = (e: KeyboardEvent<HTMLElement>) => {
    const items = Array.from(e.currentTarget.querySelectorAll<HTMLElement>('[role=menuitem]'))
    const i = items.indexOf(document.activeElement as HTMLElement)
    if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length]?.focus() }
    else if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length]?.focus() }
    else if (e.key === 'Escape') { e.stopPropagation(); const id = menu?.id; setMenu(null); setPmenu(null); if (id != null) requestAnimationFrame(() => navRef.current?.querySelector<HTMLElement>(`[data-chat="${id}"] [data-more]`)?.focus()) }
  }
  const mi = 'flex min-h-[44px] w-full items-center gap-2 rounded-lg px-2.5 text-left text-[13px] text-ink hover:bg-hover focus:bg-hover focus:outline-none cursor-pointer md:min-h-9'

  const row = (c: Conv) => {
    const active = current === c.conversation_id
    const isRunning = !!c.running
    const hasNew = unread.has(c.conversation_id)
    const hasDraft = drafts.has(String(c.conversation_id)) && !active
    const open = menu?.id === c.conversation_id
    return (
      <li key={c.conversation_id} className={cn("group relative", menu?.id === c.conversation_id && "z-40")} data-chat={c.conversation_id} draggable={renaming !== c.conversation_id} onDragStart={(e) => onDragStart(e, c.conversation_id)}>
        {renaming === c.conversation_id
          ? <form className="flex items-center gap-1 px-1 py-0.5" onSubmit={(e) => { e.preventDefault(); void commitRename(c.conversation_id) }}>
              <input autoFocus value={renameText} maxLength={120} aria-label="Chat name" data-testid="rename-input" onChange={(e) => setRenameText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); setRenaming(null) } }}
                className="h-11 min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 text-[13px] text-ink outline-none focus:border-[rgb(var(--brand-600))] md:h-9" />
              <button type="submit" aria-label="Save name" title="Save" className="grid h-11 w-11 place-items-center rounded-lg text-ok hover:bg-hover cursor-pointer md:h-9 md:w-9"><Check className="h-4 w-4" /></button>
              <button type="button" aria-label="Cancel rename" title="Cancel" onClick={() => setRenaming(null)} className="grid h-11 w-11 place-items-center rounded-lg text-ink-3 hover:bg-hover cursor-pointer md:h-9 md:w-9"><X className="h-4 w-4" /></button>
            </form>
          : <>
              <button type="button" onClick={() => onPick(c.conversation_id)} onDoubleClick={() => { setRenaming(c.conversation_id); setRenameText(chatTitle(c)) }} aria-current={active ? 'true' : undefined} data-testid="history-item"
                title="Double-click to rename"
                className={cn('flex min-h-[44px] w-full items-center gap-2 rounded-xl px-2.5 py-2 pr-11 text-left text-[13px] transition-colors duration-150 cursor-pointer md:min-h-9',
                  active ? 'bg-[rgb(var(--c,0_123_255)/.14)] font-semibold text-ink ring-1 ring-inset ring-[rgb(var(--c,0_123_255)/.3)]' : 'text-ink-2 hover:bg-hover hover:text-ink')}>
                {isRunning && <span role="img" aria-label="Answer in progress" title="Answer in progress" data-testid="chat-running" className="relative inline-flex h-2.5 w-2.5 shrink-0"><span className="absolute inline-flex h-full w-full rounded-full bg-ok opacity-60 motion-safe:animate-ping" /><span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-ok" /></span>}
                {!isRunning && hasNew && <span role="img" aria-label="New answer" title="New answer" data-testid="chat-new-answer" className="inline-flex h-2.5 w-2.5 shrink-0 rounded-full bg-[rgb(var(--brand-600))]" />}
                <span className="min-w-0 flex-1 truncate">{chatTitle(c)}</span>
                {hasDraft && <span data-testid="chat-draft" title="You have unsent text in this chat" className="shrink-0 rounded-full bg-sunken px-1.5 py-0.5 text-[10.5px] font-semibold text-ink-2">Draft</span>}
              </button>
              {askDel === c.conversation_id
                ? <span className="absolute right-1 top-1/2 z-10 flex -translate-y-1/2 items-center gap-1 rounded-lg bg-surface px-1 shadow-sm ring-1 ring-line">
                    <button type="button" autoFocus onClick={() => { setAskDel(null); onDelete(c.conversation_id) }} data-testid="history-delete-confirm" className="min-h-[44px] rounded-md px-2 text-[12px] font-semibold text-bad cursor-pointer md:min-h-8">Delete</button>
                    <button type="button" onClick={() => setAskDel(null)} className="min-h-[44px] rounded-md px-2 text-[12px] font-semibold text-ink-2 cursor-pointer md:min-h-8">Keep</button>
                  </span>
                : <span data-menu-root className="absolute right-0.5 top-1/2 -translate-y-1/2">
                    <button type="button" data-more aria-haspopup="menu" aria-expanded={open} aria-label={`Chat options for ${chatTitle(c)}`} title="Rename, pin, move, delete" data-testid="history-menu"
                      onClick={() => setMenu(open ? null : { id: c.conversation_id, sub: false })}
                      className="grid h-11 w-11 place-items-center rounded-md text-ink-3 hover:text-ink focus:opacity-100 cursor-pointer md:h-9 md:w-9 [@media(hover:hover)]:opacity-0 [@media(hover:hover)]:transition-opacity [@media(hover:hover)]:group-hover:opacity-100 aria-expanded:opacity-100"><Ellipsis className="h-4 w-4" /></button>
                    {open && (
                      <div role="menu" aria-label="Chat options" onKeyDown={menuKeys} className="absolute right-0 top-full z-50 mt-1 w-56 rounded-xl border border-line !bg-[rgb(var(--raised))] p-1 shadow-xl">
                        {!menu!.sub
                          ? <>
                              <button role="menuitem" autoFocus className={mi} onClick={() => { setMenu(null); setRenaming(c.conversation_id); setRenameText(chatTitle(c)) }} data-testid="menu-rename"><Pencil className="h-4 w-4 text-ink-3" aria-hidden />Rename</button>
                              <button role="menuitem" className={mi} onClick={() => { setMenu(null); void patch(c.conversation_id, { pinned: !c.pinned }) }} data-testid="menu-pin">{c.pinned ? <PinOff className="h-4 w-4 text-ink-3" aria-hidden /> : <Pin className="h-4 w-4 text-ink-3" aria-hidden />}{c.pinned ? 'Unpin' : 'Pin to the top'}</button>
                              <button role="menuitem" className={mi} onClick={() => setMenu({ id: c.conversation_id, sub: true })} data-testid="menu-move"><FolderInput className="h-4 w-4 text-ink-3" aria-hidden />Move to project…</button>
                              <button role="menuitem" className={cn(mi, 'text-bad')} onClick={() => { setMenu(null); setAskDel(c.conversation_id) }} data-testid="history-delete"><Trash2 className="h-4 w-4" aria-hidden />Delete…</button>
                            </>
                          : <>
                              <div className="px-2.5 pb-1 pt-1.5 text-[11px] font-semibold uppercase tracking-[.06em] text-ink-3">Move to</div>
                              {projectList.map((p) => <button key={p.project_id} role="menuitem" autoFocus={false} className={mi} onClick={() => { setMenu(null); void patch(c.conversation_id, { project_id: p.project_id }, `Moved to ${p.name}`) }}><span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: dot(p.color) }} aria-hidden />{p.name}{c.project_id === p.project_id && <Check className="ml-auto h-4 w-4 text-ok" aria-hidden />}</button>)}
                              {!!c.project_id && <button role="menuitem" className={mi} onClick={() => { setMenu(null); void patch(c.conversation_id, { clear_project: true }, 'Moved out of its project') }}>No project</button>}
                              <button role="menuitem" className={mi} onClick={() => { setMenu(null); setNewProject({ forChat: c.conversation_id }) }}><FolderPlus className="h-4 w-4 text-ink-3" aria-hidden />New project…</button>
                              <button role="menuitem" className={mi} onClick={() => setMenu({ id: c.conversation_id, sub: false })}>Back</button>
                            </>}
                      </div>)}
                  </span>}
            </>}
      </li>
    )
  }

  return (
    <aside className="flex h-full min-h-0 flex-col border-r border-line" aria-label="Chat history" data-testid="history-rail">
      <div className="space-y-2 p-3">
        <button type="button" onClick={onNew} data-testid="history-new" className="flex w-full items-center justify-center gap-2 clay-btn rounded-full px-3 py-2 text-[13px] font-semibold transition-transform duration-200 hover:-translate-y-px cursor-pointer">
          <MessageSquarePlus className="h-4 w-4" />New chat{drafts.has('new') && current != null ? <span className="rounded-full bg-sunken px-1.5 text-[10.5px] font-semibold" title="Your unsent blank chat is kept">Draft</span> : null}</button>
        {(onSwitcher || (previous && onBack)) && (
          <div className="flex flex-wrap gap-1.5">
            {previous && onBack && <button type="button" onClick={onBack} data-testid="chat-back" title={`Back to ${previous.title}`} className="flex min-h-[44px] min-w-0 basis-full items-center gap-1.5 rounded-full border border-line px-3 text-[12px] font-semibold text-ink-2 hover:bg-hover hover:text-ink cursor-pointer md:min-h-8"><ArrowLeft className="h-3.5 w-3.5 shrink-0" aria-hidden /><span className="truncate">Back: {previous.title}</span></button>}
            {onSwitcher && <button type="button" onClick={onSwitcher} data-testid="chat-switcher-open" title="Find a recent chat (Ctrl+K or Cmd+K)" className="flex min-h-[44px] items-center gap-1.5 rounded-full border border-line px-3 text-[12px] font-semibold text-ink-2 hover:bg-hover hover:text-ink cursor-pointer md:min-h-8"><History className="h-3.5 w-3.5" aria-hidden />Recent <kbd className="rounded border border-line px-1 text-[10.5px] font-normal text-ink-3">Ctrl K</kbd></button>}
          </div>)}
        <label className="flex items-center gap-2 rounded-full border border-line bg-surface px-3 py-1.5 text-[12.5px] focus-within:border-[rgb(var(--brand-600))]">
          <Search className="h-3.5 w-3.5 text-ink-3" aria-hidden /><input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search chats and messages" aria-label="Search chats" data-testid="history-search" className="min-w-0 flex-1 bg-transparent outline-none placeholder:text-ink-3" />
          {q && <button type="button" aria-label="Clear search" onClick={() => setQ('')} className="cursor-pointer text-ink-3 hover:text-ink"><X className="h-3.5 w-3.5" /></button>}
        </label>
        {(projectList.length > 0 || newProject) && (
          <div role="group" aria-label="Show chats from" className="flex flex-wrap gap-1.5" data-testid="project-chips">
            {[{ k: '', label: 'All' }, ...projectList.map((p) => ({ k: String(p.project_id), label: p.name })), { k: 'none', label: 'No project' }].map((c) => (
              <button key={c.k || 'all'} type="button" aria-pressed={rail.filter === c.k} onClick={() => setRailState({ ...rail, filter: c.k })}
                className={cn('min-h-[44px] rounded-full px-2.5 text-[12px] font-semibold ring-1 ring-inset cursor-pointer md:min-h-7', rail.filter === c.k ? 'bg-brand-50 text-ink ring-brand-500/50' : 'text-ink-2 ring-line hover:bg-hover')}>{c.label}</button>))}
          </div>)}
        {newProject
          ? <form className="flex items-center gap-1" onSubmit={(e) => { e.preventDefault(); void createProject() }}>
              <input autoFocus value={projectText} maxLength={60} placeholder="Project name" aria-label="New project name" data-testid="project-name" onChange={(e) => setProjectText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); setNewProject(null); setProjectText('') } }}
                className="h-11 min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 text-[13px] text-ink outline-none focus:border-[rgb(var(--brand-600))] md:h-9" />
              <button type="submit" aria-label="Create project" title="Create" className="grid h-11 w-11 place-items-center rounded-lg text-ok hover:bg-hover cursor-pointer md:h-9 md:w-9"><Check className="h-4 w-4" /></button>
              <button type="button" aria-label="Cancel" title="Cancel" onClick={() => { setNewProject(null); setProjectText('') }} className="grid h-11 w-11 place-items-center rounded-lg text-ink-3 hover:bg-hover cursor-pointer md:h-9 md:w-9"><X className="h-4 w-4" /></button>
            </form>
          : <button type="button" onClick={() => setNewProject({ forChat: null })} data-testid="project-new" className="flex min-h-[44px] w-full items-center justify-center gap-1.5 rounded-full border border-dashed border-line px-3 text-[12.5px] font-semibold text-ink-2 hover:bg-hover hover:text-ink cursor-pointer md:min-h-8"><FolderPlus className="h-3.5 w-3.5" aria-hidden />New project</button>}
      </div>
      <nav ref={navRef} className="min-h-0 flex-1 overflow-y-auto px-2 pb-3 scroll-thin" aria-label="Chats">
        {!shown.length && <p className="px-2 py-6 text-center text-[12.5px] text-ink-3">{q ? `No chats match “${q}”` : `No ${env || ''} chats yet. Ask something to start one.`}</p>}
        {sections.map((s) => (
          <div key={s.key} className={cn('mb-2 rounded-xl', dropOn === s.key && 'bg-brand-50 ring-1 ring-brand-500/40')} data-testid="chat-section" data-section={s.key}
            onDragOver={(e) => { if (s.kind !== 'pinned' || true) { e.preventDefault(); setDropOn(s.key) } }} onDragLeave={() => setDropOn((k) => (k === s.key ? null : k))} onDrop={(e) => onDrop(e, s.projectId, s.key)}>
            <div className="flex items-center gap-1 px-1 pb-1 pt-2">
              <button type="button" onClick={() => toggle(s.key)} aria-expanded={!s.collapsed} aria-label={`${s.label}, ${s.count} ${s.count === 1 ? 'chat' : 'chats'}`}
                className="flex min-h-[44px] min-w-0 flex-1 items-center gap-1.5 rounded-lg px-1.5 text-left text-[11.5px] font-semibold uppercase tracking-[.06em] text-ink-3 hover:text-ink cursor-pointer md:min-h-7">
                {s.collapsed ? <ChevronRight className="h-3.5 w-3.5 shrink-0" aria-hidden /> : <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden />}
                {s.kind === 'project' && <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: dot(s.color) }} aria-hidden />}
                {s.kind === 'pinned' && <Pin className="h-3 w-3 shrink-0" aria-hidden />}
                {renamingProject === s.projectId && s.projectId != null
                  ? <input autoFocus defaultValue={s.label} maxLength={60} aria-label="Project name" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => { e.stopPropagation(); if (e.key === 'Enter') void renameProject(s.projectId!, (e.target as HTMLInputElement).value); if (e.key === 'Escape') setRenamingProject(null) }} onBlur={(e) => void renameProject(s.projectId!, e.target.value)} className="h-8 min-w-0 flex-1 rounded-md border border-line bg-surface px-1.5 text-[12px] normal-case tracking-normal text-ink outline-none" />
                  : <span className="truncate">{s.label}</span>}
                <span className="ml-auto shrink-0 tabular text-[11px] font-normal normal-case tracking-normal">{s.count}</span>
              </button>
              {s.kind === 'project' && s.projectId != null && (
                <span data-menu-root className="relative">
                  <button type="button" aria-haspopup="menu" aria-expanded={pmenu === s.projectId} aria-label={`Project options for ${s.label}`} title="Rename or remove this project" onClick={() => setPmenu(pmenu === s.projectId ? null : s.projectId)} className="grid h-11 w-11 place-items-center rounded-md text-ink-3 hover:text-ink cursor-pointer md:h-8 md:w-8"><Ellipsis className="h-4 w-4" /></button>
                  {pmenu === s.projectId && (
                    <div role="menu" aria-label="Project options" onKeyDown={menuKeys} className="absolute right-0 top-full z-50 mt-1 w-52 rounded-xl border border-line !bg-[rgb(var(--raised))] p-1 shadow-xl">
                      <button role="menuitem" autoFocus className={mi} onClick={() => { setPmenu(null); setRenamingProject(s.projectId) }}><Pencil className="h-4 w-4 text-ink-3" aria-hidden />Rename project</button>
                      <button role="menuitem" className={cn(mi, 'text-bad')} onClick={() => void deleteProject(s.projectId!)}><Trash2 className="h-4 w-4" aria-hidden />Remove project</button>
                      <p className="px-2.5 pb-1.5 pt-1 text-[11px] text-ink-3">Chats are kept; they move to No project.</p>
                    </div>)}
                </span>)}
            </div>
            {!s.collapsed && (s.items.length ? <ul className="space-y-0.5">{s.items.map(row)}</ul> : <p className="px-3 pb-2 text-[12px] text-ink-3">Drop a chat here, or use a chat's menu, Move to project.</p>)}
          </div>))}
      </nav>
    </aside>
  )
}
