// Copy SQL and Save query, shown next to every query the agent ran (in the evidence trail and on SQL blocks in an answer).
import { useState } from 'react'
import { BookmarkCheck, BookmarkPlus, Check, Copy } from 'lucide-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { copyText } from '@/lib/utils'
import { findSaved, suggestTitle, type SavedQuery } from './savedQueries'

export const SAVED_KEY = ['agent-saved']
export const useSavedQueries = () => useQuery({ queryKey: SAVED_KEY, queryFn: () => api<{ items: SavedQuery[] }>('/copilot/saved-queries'), staleTime: 30_000 })
export const openSavedQueries = () => window.dispatchEvent(new CustomEvent('agent:open-saved'))

const btn = 'inline-flex min-h-[32px] items-center gap-1 rounded-full border border-line bg-surface px-2.5 text-[11.5px] font-semibold text-ink-2 hover:border-line-strong hover:text-ink cursor-pointer [@media(pointer:coarse)]:min-h-[44px]'

export function useSaveQuery() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (b: { title: string; sql: string; connection?: string | null }) => api<{ query_id: number; items: SavedQuery[] }>('/copilot/saved-queries', { body: b }),
    onSuccess: (d) => qc.setQueryData(SAVED_KEY, { items: d.items }),
  })
}

export function QueryActions({ sql, purpose, queryId, connection, jira }: { sql: string; purpose?: string; queryId?: string; connection?: string | null; jira?: boolean }) {
  const saved = useSavedQueries()
  const save = useSaveQuery()
  const [copied, setCopied] = useState(false)
  const [naming, setNaming] = useState(false)
  const [title, setTitle] = useState('')
  const already = findSaved(sql, saved.data?.items)
  const copy = async () => { const ok = await copyText(sql); if (ok) { setCopied(true); window.setTimeout(() => setCopied(false), 1500) } else toast.error('Could not copy') }
  const submit = () => save.mutate({ title: title.trim() || suggestTitle(purpose, queryId), sql, connection },
    { onSuccess: () => { setNaming(false); toast.success('Saved', { action: { label: 'View in Saved queries', onClick: openSavedQueries } }) }, onError: (e) => toast.error((e as Error).message || 'That SQL cannot be saved') })
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5" data-testid="query-actions">
      <button type="button" onClick={() => void copy()} className={btn} aria-label={`Copy the ${jira ? 'JQL' : 'SQL'}${queryId ? ` of ${queryId}` : ''}`} data-testid="copy-sql">
        {copied ? <Check className="h-3 w-3 text-ok" aria-hidden /> : <Copy className="h-3 w-3" aria-hidden />}{copied ? 'Copied' : jira ? 'Copy JQL' : 'Copy SQL'}</button>
      {jira ? null : already
        ? <button type="button" disabled className={`${btn} opacity-80 cursor-default`} data-testid="query-saved" aria-label={`Saved as ${already.title}`}><BookmarkCheck className="h-3 w-3 text-ok" aria-hidden />Saved</button>
        : naming
          ? <form className="inline-flex items-center gap-1.5" onSubmit={(e) => { e.preventDefault(); submit() }}>
              <label className="sr-only" htmlFor={`sq-${queryId || 'x'}`}>Name for the saved query</label>
              <input id={`sq-${queryId || 'x'}`} autoFocus value={title} onChange={(e) => setTitle(e.target.value)} maxLength={120} placeholder={suggestTitle(purpose, queryId)} data-testid="save-query-name"
                onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); setNaming(false) } }}
                className="h-8 w-44 rounded-lg border border-line bg-surface px-2 text-[12px] text-ink [@media(pointer:coarse)]:h-11" />
              <button type="submit" disabled={save.isPending} className={btn} data-testid="save-query-ok">Save</button>
              <button type="button" onClick={() => setNaming(false)} className={btn}>Cancel</button>
            </form>
          : <button type="button" onClick={() => { setTitle(suggestTitle(purpose, queryId)); setNaming(true) }} className={btn} data-testid="save-query"><BookmarkPlus className="h-3 w-3" aria-hidden />Save query</button>}
    </span>
  )
}
