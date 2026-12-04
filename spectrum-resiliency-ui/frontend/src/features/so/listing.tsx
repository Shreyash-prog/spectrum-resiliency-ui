// Shared list controls for the Pipeline Health pages: a search box, dropdown filters and 10-per-page paging, all kept in
// the URL (?q=&domain=&status=&page=) so a filtered page can be bookmarked and the back button returns to it.
// Real mode brings hundreds of pipelines; a page of ten keeps the tables readable and the status board scannable.
import { useEffect, useMemo } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Search } from 'lucide-react'
import { Input } from '@/components/ui/core'
import { SearchSelect } from '@/components/ui/select'
import { Pagination } from '@/components/ui/table'

export const PAGE_SIZE = 10

export type FilterDef = { key: string; label: string; options: string[]; all?: string; format?: (v: string) => string }

export function useListParams() {
  const [sp, setSp] = useSearchParams()
  const get = (k: string) => sp.get(k) || ''
  const set = (k: string, v: string) => {
    const n = new URLSearchParams(sp)
    v ? n.set(k, v) : n.delete(k)
    if (k !== 'page') n.delete('page')                      // a new filter starts at page 1
    setSp(n, { replace: true })
  }
  const clear = () => setSp({}, { replace: true })
  return { get, set, clear, page: Math.max(1, parseInt(sp.get('page') || '1', 10) || 1) }
}

/** The slice of `items` for the current page; snaps back when a filter shrinks the list below the page. */
export function usePage<T>(items: T[], page: number, setPage: (p: number) => void, size = PAGE_SIZE) {
  const pages = Math.max(1, Math.ceil(items.length / size))
  useEffect(() => { if (page > pages) setPage(pages) }, [page, pages]) // eslint-disable-line react-hooks/exhaustive-deps
  const p = Math.min(page, pages)
  const slice = useMemo(() => items.slice((p - 1) * size, p * size), [items, p, size])
  return { slice, page: p, pages, total: items.length }
}

export function textMatch(q: string, ...fields: (string | number | null | undefined)[]) {
  if (!q) return true
  const needle = q.toLowerCase()
  return fields.some((f) => f != null && String(f).toLowerCase().includes(needle))
}

export function ListBar({ q, onQ, placeholder, filters, get, set, count, total, right, testId = 'list-bar' }: {
  q: string; onQ: (v: string) => void; placeholder: string; filters: FilterDef[]; get: (k: string) => string; set: (k: string, v: string) => void
  count: number; total: number; right?: React.ReactNode; testId?: string
}) {
  return (
    <div className="flex flex-wrap items-center gap-2 border-b border-line p-3" data-testid={testId}>
      <div className="relative w-full max-w-xs"><Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-ink-3" />
        <Input value={q} onChange={(e) => onQ(e.target.value)} placeholder={placeholder} aria-label={placeholder} className="pl-8" data-testid="list-search" /></div>
      {filters.filter((f) => f.options.length > 0).map((f) => (
        <SearchSelect key={f.key} label={f.label} testId={`filter-${f.key}`} className="w-44" triggerClassName="h-10" value={get(f.key)} onChange={(v) => set(f.key, v)} searchFrom={6}
          options={[{ value: '', label: f.all || `All ${f.label.toLowerCase()}s` }, ...f.options.map((o) => ({ value: o, label: f.format ? f.format(o) : o }))]} />
      ))}
      <span className="ml-auto text-[12px] text-ink-3" data-testid="list-count">{count === total ? `${total}` : `${count} of ${total}`}</span>
      {right}
    </div>
  )
}

export function ListPager({ page, pages, total, onPage, label }: { page: number; pages: number; total: number; onPage: (p: number) => void; label: string }) {
  if (total <= PAGE_SIZE) return null
  return <Pagination page={page} pages={pages} total={total} pageSize={PAGE_SIZE} onPage={onPage} label={label} />
}

export const nice = (s: string) => s.toLowerCase().replace(/_/g, ' ')
