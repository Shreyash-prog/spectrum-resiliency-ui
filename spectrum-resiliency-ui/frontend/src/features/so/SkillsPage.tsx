// Your skills for the Analyst: small markdown files with rules and steps. Upload one, or write it in the box; edit or delete your own; share with your team if you like.
// Run one by typing /its-name in the Analyst chat. The format is in docs/skills-md.md.
import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FileUp, Pencil, Play, Plus, Trash2, Users, Lock } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { PageHeader } from '@/components/layout/Shell'
import { cn } from '@/lib/utils'
import { openCopilot } from './copilotBus'

type Skill = { skill_id: number; name: string; slug: string; description: string; scope: 'private' | 'team' | 'standard'; mine: boolean; inputs: string[]; steps: number; owner_name?: string; markdown?: string }
export const MAX_SKILL_BYTES = 20 * 1024
export const SKILL_TEMPLATE = `---
name: Weekly load check
description: Check last week's loads for a table and list anything late.
inputs: table:table, days:number=7
---
## Rules
- Only read data; never suggest a write.
- Say which date column you used.

## Steps
1. Find the load times of {{table}} over the last {{days}} days.
2. List the days with no load and how late the others were.
`

/** Checks before sending (the server checks again): a file that is empty, too big or not text. */
export function checkSkillText(text: string): string | null {
  if (!text.trim()) return 'The skill is empty.'
  if (new TextEncoder().encode(text).length > MAX_SKILL_BYTES) return 'A skill file is at most 20 KB.'
  if (!/^\s*---\s*\n[\s\S]*?\n---/.test(text)) return 'A skill starts with a front matter block (--- name: ... description: ... ---).'
  return null
}

export function SkillsPage() {
  const { env } = useEnv()
  const qc = useQueryClient()
  const list = useQuery({ queryKey: ['my-skills', env], queryFn: () => api<{ items: Skill[] }>('/copilot/skills/mine') })
  const [editing, setEditing] = useState<{ id: number | null; text: string; scope: 'private' | 'team' } | null>(null)
  const [askDel, setAskDel] = useState<number | null>(null)
  const [problem, setProblem] = useState('')
  const file = useRef<HTMLInputElement>(null)
  const refresh = () => qc.invalidateQueries({ queryKey: ['my-skills'] })

  const save = useMutation({
    mutationFn: (e: NonNullable<typeof editing>) => e.id == null
      ? api<Skill>('/copilot/skills/mine', { method: 'POST', body: { markdown: e.text, scope: e.scope } })
      : api<Skill>(`/copilot/skills/mine/${e.id}`, { method: 'PUT', body: { markdown: e.text, scope: e.scope } }),
    onSuccess: (s) => { toast.success(`Saved. Run it with /${s.slug}`); setEditing(null); setProblem(''); refresh() },
    onError: (e) => setProblem((e as Error).message || 'Could not save the skill'),
  })
  const del = useMutation({
    mutationFn: (id: number) => api(`/copilot/skills/mine/${id}`, { method: 'DELETE' }),
    onSuccess: () => { toast.success('Skill deleted'); setAskDel(null); refresh() }, onError: (e) => toast.error((e as Error).message),
  })
  const edit = async (s: Skill) => {
    try { const full = await api<Skill>(`/copilot/skills/mine/${s.skill_id}`); setProblem(''); setEditing({ id: s.skill_id, text: full.markdown || '', scope: s.scope === 'team' ? 'team' : 'private' }) }
    catch (e) { toast.error((e as Error).message) }
  }
  const onFile = async (f: File | undefined) => {
    if (!f) return
    if (f.size > MAX_SKILL_BYTES) { toast.error('A skill file is at most 20 KB.'); return }
    if (!/\.(md|markdown|txt)$/i.test(f.name)) { toast.error('Choose a .md file.'); return }
    const text = await f.text()
    setProblem(''); setEditing({ id: null, text, scope: 'private' })
  }
  const items = list.data?.items || []
  const mine = items.filter((s) => s.mine)
  const team = items.filter((s) => !s.mine)
  const err = editing ? checkSkillText(editing.text) : null

  const card = (s: Skill) => (
    <li key={s.skill_id} data-testid="skill-row" className="so-panel flex flex-wrap items-center gap-3 px-4 py-3">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2"><span className="text-[14px] font-semibold text-ink">{s.name}</span><code className="rounded bg-sunken px-1.5 py-0.5 text-[11.5px] text-ink-2">/{s.slug}</code>
          <span className="inline-flex items-center gap-1 rounded-full bg-sunken px-2 py-0.5 text-[11px] font-semibold text-ink-2">{s.scope === 'team' ? <Users className="h-3 w-3" aria-hidden /> : <Lock className="h-3 w-3" aria-hidden />}{s.scope === 'team' ? 'Team' : 'Only me'}</span></div>
        <p className="mt-0.5 text-[12.5px] text-ink-2">{s.description}</p>
        <p className="mt-0.5 text-[11.5px] text-ink-3">{s.steps} step{s.steps === 1 ? '' : 's'}{s.inputs.length ? ` · inputs: ${s.inputs.join(', ')}` : ''}{!s.mine && s.owner_name ? ` · by ${s.owner_name}` : ''}</p>
      </div>
      <button type="button" onClick={() => openCopilot({ question: `/${s.slug} `, autoSend: false })} aria-label={`Use ${s.name} in the chat`} title="Use in the chat" data-testid="skill-use"
        className="inline-flex min-h-[44px] items-center gap-1.5 rounded-full border border-line px-3 text-[12.5px] font-semibold text-ink hover:bg-hover cursor-pointer md:min-h-9"><Play className="h-3.5 w-3.5" aria-hidden />Use</button>
      {s.mine && (askDel === s.skill_id
        ? <span className="flex items-center gap-1"><button type="button" autoFocus onClick={() => del.mutate(s.skill_id)} data-testid="skill-delete-confirm" className="min-h-[44px] rounded-md px-2 text-[12px] font-semibold text-bad cursor-pointer md:min-h-8">Delete</button><button type="button" onClick={() => setAskDel(null)} className="min-h-[44px] rounded-md px-2 text-[12px] font-semibold text-ink-2 cursor-pointer md:min-h-8">Keep</button></span>
        : <span className="flex items-center gap-1">
            <button type="button" onClick={() => void edit(s)} aria-label={`Edit ${s.name}`} title="Edit" data-testid="skill-edit" className="grid h-11 w-11 place-items-center rounded-lg text-ink-2 hover:bg-hover cursor-pointer md:h-9 md:w-9"><Pencil className="h-4 w-4" /></button>
            <button type="button" onClick={() => setAskDel(s.skill_id)} aria-label={`Delete ${s.name}`} title="Delete" data-testid="skill-delete" className="grid h-11 w-11 place-items-center rounded-lg text-ink-2 hover:bg-hover hover:text-bad cursor-pointer md:h-9 md:w-9"><Trash2 className="h-4 w-4" /></button>
          </span>)}
    </li>)

  return (
    <div className="space-y-5">
      <PageHeader title="Skills" description="Small markdown files with your own rules and steps. Run one in the Analyst by typing its name after a slash."
        actions={<div className="flex flex-wrap gap-2">
          <input ref={file} type="file" accept=".md,.markdown,text/markdown,text/plain" className="sr-only" aria-label="Choose a skill file" data-testid="skill-file" onChange={(e) => { void onFile(e.target.files?.[0]); e.target.value = '' }} />
          <button type="button" onClick={() => file.current?.click()} data-testid="skill-upload" className="inline-flex min-h-[44px] items-center gap-1.5 rounded-full border border-line px-4 text-[13px] font-semibold text-ink hover:bg-hover cursor-pointer md:min-h-9"><FileUp className="h-4 w-4" aria-hidden />Upload a skill (.md)</button>
          <button type="button" onClick={() => { setProblem(''); setEditing({ id: null, text: SKILL_TEMPLATE, scope: 'private' }) }} data-testid="skill-new" className="inline-flex min-h-[44px] items-center gap-1.5 rounded-full bg-[rgb(var(--fill))] px-4 text-[13px] font-semibold text-white cursor-pointer md:min-h-9"><Plus className="h-4 w-4" aria-hidden />Write a skill</button>
        </div>} />
      {editing && (
        <section className="so-panel space-y-3 px-4 py-4" aria-label={editing.id == null ? 'New skill' : 'Edit skill'} data-testid="skill-editor">
          <label className="block text-[13px] font-semibold text-ink" htmlFor="skill-text">{editing.id == null ? 'New skill' : 'Edit skill'} <span className="font-normal text-ink-3">(markdown, up to 20 KB)</span></label>
          <textarea id="skill-text" value={editing.text} spellCheck={false} onChange={(e) => setEditing({ ...editing, text: e.target.value })} rows={14} data-testid="skill-text"
            className="w-full rounded-lg border border-line bg-surface p-3 font-mono text-[12.5px] leading-relaxed text-ink outline-none focus:border-[rgb(var(--brand-600))]" />
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-[12.5px] text-ink-2">Share with
              <select value={editing.scope} onChange={(e) => setEditing({ ...editing, scope: e.target.value as 'private' | 'team' })} data-testid="skill-scope" className="h-9 rounded-lg border border-line bg-surface px-2 text-[13px] text-ink">
                <option value="private">Only me</option><option value="team">My team</option></select></label>
            <button type="button" disabled={!!err || save.isPending} onClick={() => save.mutate(editing)} data-testid="skill-save" className="min-h-[44px] rounded-full bg-[rgb(var(--fill))] px-4 text-[13px] font-semibold text-white disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer md:min-h-9">Save skill</button>
            <button type="button" onClick={() => { setEditing(null); setProblem('') }} className="min-h-[44px] rounded-full px-3 text-[13px] font-semibold text-ink-2 hover:bg-hover cursor-pointer md:min-h-9">Cancel</button>
            <span className={cn('text-[12px]', err || problem ? 'text-bad' : 'text-ink-3')} role={problem ? 'alert' : undefined}>{problem || err || 'Looks good. Keep passwords and keys out of it.'}</span>
          </div>
        </section>)}
      <section aria-label="Your skills" className="space-y-2">
        <h2 className="text-[13px] font-semibold uppercase tracking-[.06em] text-ink-3">Yours ({mine.length})</h2>
        {list.isLoading ? <p className="text-[13px] text-ink-3">Loading…</p>
          : mine.length ? <ul className="space-y-2">{mine.map(card)}</ul>
          : <p className="so-panel px-4 py-3 text-[13px] text-ink-2" data-testid="skills-empty">You have no skills yet. Upload a .md file or write one; it appears here and in the Analyst as <code>/name</code>.</p>}
      </section>
      {team.length > 0 && <section aria-label="Team skills" className="space-y-2"><h2 className="text-[13px] font-semibold uppercase tracking-[.06em] text-ink-3">Shared with the team ({team.length})</h2><ul className="space-y-2">{team.map(card)}</ul></section>}
      <p className="text-[12px] text-ink-3">The Analyst also has built-in playbooks (root cause, reconciliation, lineage and more) that it loads on its own. Your skills are kept per environment.</p>
    </div>
  )
}

