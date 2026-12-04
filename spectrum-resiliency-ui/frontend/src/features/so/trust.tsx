// Verified / Inferred / Open: how much to trust each finding. The agent ends a finding with {verified}, {inferred} or {open}; here they become chips, and the chips filter.
import { useMemo, useState } from 'react'
import { CircleHelp, Lightbulb, ShieldCheck } from 'lucide-react'
import { Markdown } from '@/features/ai/chat/Markdown'

export type Trust = 'verified' | 'inferred' | 'open'
export type Chunk = { text: string; trust?: Trust }

const TAG_ALL = /\s*\{(verified|inferred|open)\}/gi
const CITE = /\b(?:Q|DQ|J)-[A-Za-z0-9-]+/
const WEAKEST: Record<Trust, number> = { verified: 0, inferred: 1, open: 2 }

/** Split an answer into chunks: runs of untagged lines stay together (so lists and tables render as one), a tagged line stands alone with its label.
 *  A tag inside a code fence or on a table row never splits it (the tag is removed and the block stays whole). A line with several tags takes the
 *  least certain one. */
export function parseTrust(text: string): Chunk[] {
  const out: Chunk[] = []
  let run: string[] = []
  let fenced = false
  const flush = () => { if (run.length) { out.push({ text: run.join('\n') }); run = [] } }
  for (const ln of (text || '').split('\n')) {
    if (/^\s*(```|~~~)/.test(ln)) { fenced = !fenced; run.push(ln); continue }
    const tags = [...ln.matchAll(TAG_ALL)].map((m) => m[1].toLowerCase() as Trust)
    if (!tags.length) { run.push(ln); continue }
    const clean = ln.replace(TAG_ALL, '').replace(/\s+$/, '')
    if (fenced || /^\s*\|/.test(ln)) { run.push(clean); continue }          // inside code or a table: strip the tag, keep the block in one piece
    flush()
    out.push({ text: clean, trust: tags.reduce((a, b) => (WEAKEST[b] > WEAKEST[a] ? b : a)) })
  }
  flush()
  return out
}

export const countTrust = (chunks: Chunk[]): Record<Trust, number> => chunks.reduce((a, c) => (c.trust ? { ...a, [c.trust]: a[c.trust] + 1 } : a), { verified: 0, inferred: 0, open: 0 } as Record<Trust, number>)

const META: Record<Trust, { label: string; tone: 'ok' | 'info' | 'warn'; Icon: typeof ShieldCheck; hint: string }> = {
  verified: { label: 'Verified', tone: 'ok', Icon: ShieldCheck, hint: 'Measured by a query you can open under "How was this determined?"' },
  inferred: { label: 'Inferred', tone: 'info', Icon: Lightbulb, hint: 'Concluded from the data without a direct measurement' },
  open: { label: 'Open', tone: 'warn', Icon: CircleHelp, hint: 'Not measured, or not measurable from this account' },
}

export const isCited = (t: string): boolean => CITE.test(t || '')

export function TrustChip({ trust, cited = true }: { trust: Trust; cited?: boolean }) {
  const m = META[trust]
  const hint = trust === 'verified' && !cited ? 'Marked verified, but no query is cited for it. Treat it as inferred.' : m.hint
  return <span data-glow={trust === 'verified' && !cited ? 'warn' : m.tone} title={hint} data-testid={`trust-${trust}`} className="inline-flex shrink-0 items-center gap-1 px-2 py-0.5 text-[11px]"><m.Icon className="h-3 w-3" aria-hidden />{m.label}</span>
}

/** The answer text with its labelled findings; chips above filter them. Text without labels renders exactly as before. */
export function TrustText({ text, streaming }: { text: string; streaming?: boolean }) {
  const chunks = useMemo(() => parseTrust(text), [text])
  const counts = useMemo(() => countTrust(chunks), [chunks])
  const [only, setOnly] = useState<Trust | null>(null)
  const any = counts.verified + counts.inferred + counts.open > 0
  if (!any) return <Markdown text={text} />
  return (
    <div>
      <div role="group" aria-label="Filter findings by how well they are supported" className="mb-2 flex flex-wrap items-center gap-1.5" data-testid="trust-filter">
        {(['verified', 'inferred', 'open'] as Trust[]).filter((k) => counts[k] > 0).map((k) => (
          <button key={k} type="button" aria-pressed={only === k} onClick={() => setOnly(only === k ? null : k)} title={META[k].hint}
            className={`inline-flex min-h-[28px] items-center gap-1.5 rounded-full px-2.5 text-[12px] font-semibold ring-1 ring-inset cursor-pointer ${only === k ? 'bg-brand-50 ring-brand-500/50 text-ink' : 'ring-line text-ink-2 hover:bg-hover'}`}>
            <TrustChip trust={k} /><span className="tabular">{counts[k]}</span>
          </button>))}
        {only && <button type="button" onClick={() => setOnly(null)} className="link text-[12px] cursor-pointer">Show all</button>}
      </div>
      {chunks.map((c, i) => {
        if (!c.trust) return <Markdown key={i} text={c.text} />            // the lead, the summary and any untagged prose stay visible under a filter
        if (only && c.trust !== only) return null
        return (
          <div key={i} className="my-1 flex items-start gap-2" data-trust={c.trust}>
            <span className="mt-[3px]"><TrustChip trust={c.trust} cited={isCited(c.text)} /></span>
            <div className="min-w-0 flex-1"><Markdown text={c.text.replace(/^\s*[-*]\s+/, '')} /></div>
          </div>)
      })}
      <span className="sr-only" role="status" aria-live="polite">{streaming ? 'Still writing' : ''}</span>
    </div>
  )
}
