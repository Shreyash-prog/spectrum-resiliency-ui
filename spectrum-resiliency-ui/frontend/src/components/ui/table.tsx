// DataTable with 10-per-page pagination, quick navigation, sorting and
// selection that survives paging ("select all N matching").
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, ChevronsUpDown } from 'lucide-react'
import { cn } from '@/lib/utils'

export type Column<T> = {
  key: string
  header: ReactNode
  cell: (row: T) => ReactNode
  sort?: (row: T) => string | number | null | undefined
  className?: string
  headerClassName?: string
}

export function pageNumbers(page: number, pages: number): (number | '…')[] {
  if (pages <= 7) return Array.from({ length: pages }, (_, i) => i + 1)
  const out: (number | '…')[] = [1]
  const start = Math.max(2, page - 1)
  const end = Math.min(pages - 1, page + 1)
  if (start > 2) out.push('…')
  for (let i = start; i <= end; i++) out.push(i)
  if (end < pages - 1) out.push('…')
  out.push(pages)
  return out
}

export function Pagination({ page, pages, total, pageSize, onPage, onPageSize, label = 'items' }: {
  page: number; pages: number; total: number; pageSize: number; onPage: (p: number) => void; onPageSize?: (n: number) => void; label?: string
}) {
  const [jump, setJump] = useState('')
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1
  const to = Math.min(total, page * pageSize)
  const btn = 'grid h-8 min-w-8 place-items-center rounded-lg px-2 text-[13px] font-semibold transition-colors cursor-pointer disabled:cursor-not-allowed disabled:opacity-40'
  return (
    <nav aria-label="Pagination" className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 border-t border-line">
      <div className="text-[12.5px] text-ink-3 tabular" aria-live="polite">
        {total === 0 ? `No ${label}` : <>Showing <b className="text-ink">{from}–{to}</b> of <b className="text-ink">{total.toLocaleString()}</b> {label}</>}
      </div>
      <div className="flex flex-wrap items-center gap-1">
        <button className={cn(btn, 'hover:bg-sunken')} onClick={() => onPage(1)} disabled={page <= 1} aria-label="First page"><ChevronsLeft className="h-4 w-4" /></button>
        <button className={cn(btn, 'hover:bg-sunken')} onClick={() => onPage(page - 1)} disabled={page <= 1} aria-label="Previous page"><ChevronLeft className="h-4 w-4" /></button>
        {pageNumbers(page, pages).map((n, i) => n === '…'
          ? <span key={`e${i}`} className="px-1 text-ink-3">…</span>
          : <button key={n} onClick={() => onPage(n)} aria-current={n === page ? 'page' : undefined}
              className={cn(btn, n === page ? 'bg-brand-600 text-white' : 'hover:bg-sunken text-ink-2')}>{n}</button>)}
        <button className={cn(btn, 'hover:bg-sunken')} onClick={() => onPage(page + 1)} disabled={page >= pages} aria-label="Next page"><ChevronRight className="h-4 w-4" /></button>
        <button className={cn(btn, 'hover:bg-sunken')} onClick={() => onPage(pages)} disabled={page >= pages} aria-label="Last page"><ChevronsRight className="h-4 w-4" /></button>
        <form className="ml-2 flex items-center gap-1.5" onSubmit={(e) => { e.preventDefault(); const n = parseInt(jump, 10); if (n >= 1 && n <= pages) onPage(n); setJump('') }}>
          <label htmlFor="page-jump" className="text-[12.5px] text-ink-3">Go to</label>
          <input id="page-jump" value={jump} onChange={(e) => setJump(e.target.value.replace(/\D/g, ''))} inputMode="numeric"
            className="h-8 w-12 rounded-lg border border-line bg-surface text-center text-[13px] outline-none focus:border-brand-500" placeholder={String(page)} />
        </form>
        {onPageSize && (
          <select aria-label="Rows per page" value={pageSize} onChange={(e) => onPageSize(Number(e.target.value))}
            className="ml-2 h-8 rounded-lg border border-line bg-surface px-2 text-[13px] cursor-pointer">
            {[10, 25, 50, 100].map((n) => <option key={n} value={n}>{n} / page</option>)}
          </select>
        )}
      </div>
    </nav>
  )
}

export function usePaged<T>(rows: T[], resetKey: unknown, initialSize = 10) {
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(initialSize)
  useEffect(() => { setPage(1) }, [resetKey, pageSize])
  const pages = Math.max(1, Math.ceil(rows.length / pageSize))
  const safe = Math.min(page, pages)
  return { page: safe, pages, pageSize, setPage, setPageSize, slice: rows.slice((safe - 1) * pageSize, safe * pageSize) }
}

export function DataTable<T>({ rows, columns, rowKey, selected, onSelect, onRowClick, empty, resetKey, label, dense, toolbar, initialSort }: {
  rows: T[]
  columns: Column<T>[]
  rowKey: (r: T) => string
  selected?: Set<string>
  onSelect?: (s: Set<string>) => void
  onRowClick?: (r: T) => void
  empty?: ReactNode
  resetKey?: unknown
  label?: string
  dense?: boolean
  toolbar?: ReactNode
  initialSort?: { key: string; dir: 'asc' | 'desc' }
}) {
  const [sort, setSort] = useState<{ key: string; dir: 'asc' | 'desc' } | null>(initialSort || null)
  const sorted = useMemo(() => {
    if (!sort) return rows
    const col = columns.find((c) => c.key === sort.key)
    if (!col?.sort) return rows
    const get = col.sort
    return [...rows].sort((a, b) => {
      const x = get(a) ?? '', y = get(b) ?? ''
      const r = typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true })
      return sort.dir === 'asc' ? r : -r
    })
  }, [rows, sort, columns])
  // a stable string: an array literal here would reset to page 1 on every render
  const p = usePaged(sorted, `${String(resetKey ?? '')}|${sort?.key ?? ''}|${sort?.dir ?? ''}`)
  const sel = selected || new Set<string>()
  const pageKeys = p.slice.map(rowKey)
  const allOnPage = pageKeys.length > 0 && pageKeys.every((k) => sel.has(k))
  const someOnPage = pageKeys.some((k) => sel.has(k))
  const togglePage = () => {
    const next = new Set(sel)
    if (allOnPage) pageKeys.forEach((k) => next.delete(k))
    else pageKeys.forEach((k) => next.add(k))
    onSelect?.(next)
  }

  return (
    <div className="flex flex-col">
      {toolbar}
      {onSelect && allOnPage && sel.size < rows.length && (
        <div className="flex items-center justify-center gap-2 border-b border-line bg-brand-50 px-4 py-2 text-[13px] text-brand-700">
          All {pageKeys.length} on this page are selected.
          <button className="link cursor-pointer" onClick={() => onSelect(new Set(rows.map(rowKey)))}>Select all {rows.length} matching</button>
        </div>
      )}
      <div className="overflow-x-auto scroll-thin">
        <table className="w-full border-collapse text-left" aria-label={label}>
          <thead>
            <tr className="border-b border-line">
              {onSelect && (
                <th className="w-10 px-4 py-2.5">
                  <input type="checkbox" aria-label="Select all on this page" checked={allOnPage}
                    ref={(el) => { if (el) el.indeterminate = !allOnPage && someOnPage }} onChange={togglePage}
                    className="h-4 w-4 cursor-pointer accent-[rgb(var(--brand-600))]" />
                </th>
              )}
              {columns.map((c) => (
                <th key={c.key} scope="col" className={cn('px-3 py-2.5 text-[12px] font-semibold text-ink-3 whitespace-nowrap', c.headerClassName)}
                  aria-sort={sort?.key === c.key ? (sort.dir === 'asc' ? 'ascending' : 'descending') : undefined}>
                  {c.sort ? (
                    <button className="inline-flex items-center gap-1 hover:text-ink cursor-pointer" onClick={() => setSort((s) => s?.key === c.key ? (s.dir === 'asc' ? { key: c.key, dir: 'desc' } : null) : { key: c.key, dir: 'asc' })}>
                      {c.header}
                      {sort?.key === c.key ? (sort.dir === 'asc' ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />) : <ChevronsUpDown className="h-3 w-3 opacity-40" />}
                    </button>
                  ) : c.header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {p.slice.map((r) => {
              const k = rowKey(r)
              const isSel = sel.has(k)
              return (
                <tr key={k} onClick={onRowClick ? () => onRowClick(r) : undefined} aria-selected={onSelect ? isSel : undefined}
                  className={cn('border-b border-line/70 last:border-0', onRowClick && 'cursor-pointer')}>
                  {onSelect && (
                    <td className="px-4" onClick={(e) => e.stopPropagation()}>
                      <input type="checkbox" aria-label={`Select ${k}`} checked={isSel} className="h-4 w-4 cursor-pointer accent-[rgb(var(--brand-600))]"
                        onChange={() => { const n = new Set(sel); if (isSel) n.delete(k); else n.add(k); onSelect(n) }} />
                    </td>
                  )}
                  {columns.map((c) => <td key={c.key} className={cn('px-3 text-[13.5px] align-middle', dense ? 'py-2' : 'py-3', c.className)}>{c.cell(r)}</td>)}
                </tr>
              )
            })}
          </tbody>
        </table>
        {rows.length === 0 && (empty || <div className="py-12 text-center text-[13px] text-ink-3">Nothing to show</div>)}
      </div>
      <Pagination page={p.page} pages={p.pages} total={rows.length} pageSize={p.pageSize} onPage={p.setPage} onPageSize={p.setPageSize} label={label?.toLowerCase()} />
    </div>
  )
}
