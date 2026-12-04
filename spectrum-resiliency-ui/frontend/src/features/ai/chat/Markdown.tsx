// Small, safe Markdown for AI answers: builds React elements only (no HTML is
// ever injected). Handles fenced code, headings, bullet/numbered lists,
// tables, paragraphs, **bold**, *italic* and `code`.
import { Fragment, type ReactNode } from 'react'
import { Copy } from 'lucide-react'
import { toast } from 'sonner'
import { copyText } from '@/lib/utils'
import { QueryActions } from '../../so/QueryActions'

function inline(s: string, key = 0): ReactNode[] {
  const out: ReactNode[] = []
  const re = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*\s][^*]*\*)/g
  let last = 0
  let m: RegExpExecArray | null
  while ((m = re.exec(s))) {
    if (m.index > last) out.push(s.slice(last, m.index))
    const t = m[0]
    if (t.startsWith('`')) out.push(<code key={`${key}-${m.index}`} className="mono rounded bg-sunken px-1 py-px text-[0.92em]">{t.slice(1, -1)}</code>)
    else if (t.startsWith('**')) out.push(<b key={`${key}-${m.index}`}>{t.slice(2, -2)}</b>)
    else out.push(<i key={`${key}-${m.index}`}>{t.slice(1, -1)}</i>)
    last = m.index + t.length
  }
  if (last < s.length) out.push(s.slice(last))
  return out
}

export function Markdown({ text }: { text: string }) {
  const lines = text.replace(/\r/g, '').split('\n')
  const blocks: ReactNode[] = []
  let i = 0
  while (i < lines.length) {
    const l = lines[i]
    if (/^```/.test(l)) {
      const lang = l.slice(3).trim()
      const body: string[] = []
      i++
      while (i < lines.length && !/^```/.test(lines[i])) body.push(lines[i++])
      i++
      const code = body.join('\n')
      blocks.push(
        <div key={blocks.length} className="group/code relative my-2 overflow-hidden rounded-lg border border-line bg-[rgb(var(--sunken))]">
          <div className="flex items-center justify-between border-b border-line px-2.5 py-1 text-[12px] text-ink-3"><span>{lang || 'code'}</span>
            {/^sql$/i.test(lang || '') ? <QueryActions sql={code} /> : <button className="inline-flex min-h-[28px] items-center gap-1 cursor-pointer hover:text-ink [@media(pointer:coarse)]:min-h-[44px]" onClick={async () => toast[(await copyText(code)) ? 'success' : 'error']('Copied')} aria-label={`Copy this ${lang || 'code'} block`}><Copy className="h-3 w-3" />Copy</button>}</div>
          <pre className="mono overflow-x-auto p-2.5 text-[12px] leading-relaxed">{code}</pre>
        </div>,
      )
      continue
    }
    if (/^\s*\|.*\|\s*$/.test(l) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const row = (r: string) => r.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim())
      const head = row(l)
      i += 2
      const rows: string[][] = []
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(row(lines[i++]))
      blocks.push(
        <div key={blocks.length} className="group/tbl relative my-2 overflow-x-auto"><button type="button" aria-label="Copy this table for Excel" title="Copy table (TSV)" onClick={async () => toast[(await copyText([head, ...rows].map((r) => r.map((c) => c.replace(/[\t\r\n]+/g, ' ')).join('\t')).join('\n'))) ? 'success' : 'error']('Table copied')} className="absolute right-1 top-1 z-10 inline-flex min-h-[28px] items-center gap-1 rounded-full border border-line bg-surface px-2 text-[11.5px] font-semibold text-ink-2 opacity-0 transition-opacity hover:text-ink focus-visible:opacity-100 group-hover/tbl:opacity-100 cursor-pointer [@media(pointer:coarse)]:min-h-[44px] [@media(pointer:coarse)]:opacity-100"><Copy className="h-3 w-3" aria-hidden />Copy table</button><table data-plain className="w-full text-[12.5px]"><thead><tr>{head.map((h, k) => <th key={k} className="border-b border-line px-2 py-1 text-left font-semibold">{inline(h)}</th>)}</tr></thead>
          <tbody>{rows.map((r, k) => <tr key={k}>{r.map((c, j) => <td key={j} className="border-b border-line/60 px-2 py-1">{inline(c)}</td>)}</tr>)}</tbody></table></div>,
      )
      continue
    }
    const h = /^(#{1,4})\s+(.*)/.exec(l)
    if (h) { blocks.push(<div key={blocks.length} className="mt-2 mb-1 font-bold">{inline(h[2])}</div>); i++; continue }
    if (/^\s*([-*•]|\d+[.)])\s+/.test(l)) {
      const ordered = /^\s*\d/.test(l)
      const items: string[] = []
      while (i < lines.length && /^\s*([-*•]|\d+[.)])\s+/.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*•]|\d+[.)])\s+/, ''))
      const L = ordered ? 'ol' : 'ul'
      blocks.push(<L key={blocks.length} className={`my-1 space-y-0.5 pl-5 ${ordered ? 'list-decimal' : 'list-disc'}`}>{items.map((t, k) => <li key={k}>{inline(t, k)}</li>)}</L>)
      continue
    }
    if (!l.trim()) { i++; continue }
    const para: string[] = []
    while (i < lines.length && lines[i].trim() && !/^```|^#{1,4}\s|^\s*([-*•]|\d+[.)])\s+/.test(lines[i])) para.push(lines[i++])
    blocks.push(<p key={blocks.length} className="my-1">{para.map((p, k) => <Fragment key={k}>{k > 0 && <br />}{inline(p, k)}</Fragment>)}</p>)
  }
  return <div className="text-[13.5px] leading-relaxed">{blocks}</div>
}
