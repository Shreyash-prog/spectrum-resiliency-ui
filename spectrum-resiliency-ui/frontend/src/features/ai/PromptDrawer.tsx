// glean-uniform-v2: shows exactly what Claude receives, plus how the uniform
// prompt is built and the output contract it asks for.
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ClipboardCopy, Download } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { copyText, downloadText } from '@/lib/utils'
import { Badge, Button, Skeleton, Tabs } from '@/components/ui/core'
import { CodeEditor } from '@/components/ui/extras'
import { Drawer } from '@/components/ui/overlay'
import { aiName } from '@/lib/gleanBridge'

export type PromptTemplate = {
  id: string; version: string; end_marker: string; categories: string[]; discrepancy_types: string[]; severities: string[]
  sections: { key: string; title: string; body: string }[]; schema: string
}

export function usePromptTemplate() {
  return useQuery({ queryKey: ['glean-prompt-template'], queryFn: () => api<PromptTemplate>('/ai-reliability/prompt-template'), staleTime: 3_600_000, retry: 0 })
}

export function PromptVersionBadge({ version }: { version?: string | null }) {
  if (!version) return null
  return <Badge tone="navy">Prompt v{version}</Badge>
}

export function PromptDrawer({ open, onClose, prompt, version, fileStem = 'glean_prompt' }: { open: boolean; onClose: () => void; prompt: string; version?: string | null; fileStem?: string }) {
  const [tab, setTab] = useState<'prompt' | 'sections' | 'schema'>('prompt')
  const tpl = usePromptTemplate()
  const lines = prompt ? prompt.split('\n').length : 0
  return (
    <Drawer open={open} onClose={onClose} width="max-w-3xl"
      title={<span className="flex items-center gap-2">{aiName()} prompt <PromptVersionBadge version={version || tpl.data?.version} /></span>}
      description={`The uniform prompt used by data reliability tests and the S2TM builder. This is exactly what ${aiName()} receives.`}
      footer={<>
        <Button variant="ghost" icon={<Download className="h-4 w-4" />} disabled={!prompt} onClick={() => downloadText(`${fileStem}.txt`, prompt)}>Download</Button>
        <Button variant="primary" icon={<ClipboardCopy className="h-4 w-4" />} disabled={!prompt} onClick={async () => toast[(await copyText(prompt)) ? 'success' : 'error']('Prompt copied')}>Copy prompt</Button>
      </>}>
      <div className="space-y-4">
        <Tabs value={tab} onChange={setTab} tabs={[{ value: 'prompt', label: 'Exact prompt' }, { value: 'sections', label: 'How it is built', count: tpl.data?.sections.length }, { value: 'schema', label: 'Output contract' }]} />
        {tab === 'prompt' && (prompt
          ? <><p className="text-[12.5px] text-ink-3">{lines} lines · {prompt.length.toLocaleString()} characters</p><CodeEditor value={prompt} lang="text" readOnly height="62vh" label="glean-prompt" /></>
          : <p className="text-[13px] text-ink-3">The prompt appears here once there is context to send.</p>)}
        {tab === 'sections' && (tpl.isLoading ? <Skeleton className="h-40 w-full" /> : (
          <ol className="space-y-3">
            {(tpl.data?.sections || []).map((s, i) => (
              <li key={s.key} className="rounded-xl border border-line p-3.5">
                <div className="mb-1 flex items-center gap-2"><span className="grid h-6 w-6 place-items-center rounded-full bg-brand-50 text-[12px] font-bold text-brand-700">{i + 1}</span><span className="font-semibold text-ink">{s.title}</span></div>
                <pre className="whitespace-pre-wrap font-sans text-[12.5px] leading-relaxed text-ink-2">{s.body}</pre>
              </li>
            ))}
          </ol>
        ))}
        {tab === 'schema' && (tpl.isLoading ? <Skeleton className="h-40 w-full" /> : (
          <div className="space-y-3">
            <p className="text-[13px] text-ink-2">{aiName()} answers with one fenced JSON object. Tests are executed against Oracle; discrepancies are checked against the test results and marked confirmed, not reproduced or unverified.</p>
            <CodeEditor value={tpl.data?.schema || ''} lang="json" readOnly height="48vh" />
            <div className="flex flex-wrap gap-1.5">{(tpl.data?.categories || []).map((c) => <Badge key={c} tone="brand">{c}</Badge>)}</div>
            <div className="flex flex-wrap gap-1.5">{(tpl.data?.discrepancy_types || []).map((c) => <Badge key={c} tone="info">{c}</Badge>)}</div>
          </div>
        ))}
      </div>
    </Drawer>
  )
}
