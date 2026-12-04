// One "Download" button with the formats a page offers (HTML report, CSV, JSON, Excel).
import { useState, type ReactNode } from 'react'
import { ChevronDown, Download, FileBarChart2, FileJson, FileSpreadsheet, FileText } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from './core'
import { usePopover } from './overlay'

export type DownloadItem = { label: string; hint?: string; kind: 'report' | 'csv' | 'json' | 'xlsx' | 'text'; run: () => void | Promise<void>; disabled?: boolean }
const ICON: Record<DownloadItem['kind'], ReactNode> = {
  report: <FileBarChart2 className="h-4 w-4 text-brand-600" />, csv: <FileSpreadsheet className="h-4 w-4 text-ok" />,
  xlsx: <FileSpreadsheet className="h-4 w-4 text-ok" />, json: <FileJson className="h-4 w-4 text-ink-3" />, text: <FileText className="h-4 w-4 text-ink-3" />,
}

export function DownloadMenu({ items, label = 'Download', size = 'md', testId = 'download-menu', disabled }: {
  items: DownloadItem[]; label?: string; size?: 'sm' | 'md'; testId?: string; disabled?: boolean
}) {
  const { open, setOpen, ref } = usePopover()
  const [up, setUp] = useState(false)
  const toggle = () => { const r = ref.current?.getBoundingClientRect(); setUp(!!r && r.top > window.innerHeight / 2); setOpen(!open) }
  return (
    <div ref={ref} className="relative">
      <Button size={size} disabled={disabled} icon={<Download className={size === 'sm' ? 'h-3.5 w-3.5' : 'h-4 w-4'} />} onClick={toggle} aria-haspopup="menu" aria-expanded={open} data-testid={testId}>
        {label}<ChevronDown className="ml-1 h-3.5 w-3.5 opacity-60" />
      </Button>
      {open && (
        <div role="menu" className={`absolute right-0 z-50 w-72 ${up ? 'bottom-full mb-2' : 'mt-2'} rounded-xl border border-line bg-raised p-1.5 shadow-lift animate-pop`}>
          {items.map((it) => (
            <button key={it.label} role="menuitem" disabled={it.disabled} data-testid={`${testId}-${it.kind}`}
              onClick={async () => { setOpen(false); try { await it.run() } catch (e) { toast.error((e as Error).message) } }}
              className="flex w-full items-start gap-2.5 rounded-lg px-3 py-2 text-left hover:bg-sunken disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer">
              <span className="mt-0.5">{ICON[it.kind]}</span>
              <span><span className="block text-[13.5px] font-semibold">{it.label}</span>{it.hint && <span className="block text-[12px] text-ink-3">{it.hint}</span>}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
