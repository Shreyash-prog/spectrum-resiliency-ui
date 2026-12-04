// AI engine status for the header, the connect drawer, and the notice shown when the engine is not connected.
// The AI features run on the engine the person chose (Claude with their own token, or Kiro with their own sign-in), on the server.
import { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, KeyRound, RefreshCw, Sparkles } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { cn } from '@/lib/utils'
import { aiConnect, aiName, detect, startBridge, useBridge, type BridgeState } from '@/lib/gleanBridge'
import { AiEngineInline } from '@/features/so/aiEngine'
import { Button } from '@/components/ui/core'
import { Drawer } from '@/components/ui/overlay'

/** The header label follows the engine the person chose: 'Kiro connected', 'Connect Claude' ... */
const label = (s: BridgeState): string => ({ checking: `Checking ${aiName()}`, connected: `${aiName()} connected`, missing: `Connect ${aiName()}`, demo: 'AI demo mode' })[s]
const DOT: Record<BridgeState, string> = { checking: 'bg-ink-3', connected: 'bg-ok', missing: 'bg-warn', demo: 'bg-info' }

let openDrawer: (() => void) | null = null
/** Open the connect drawer from anywhere (chat, Verity Loop, S2TM). */
export const showBridgeSetup = () => openDrawer?.()

export function BridgeStatus() {
  const b = useBridge()
  const [open, setOpen] = useState(false)
  useEffect(() => { void startBridge() }, [])
  useEffect(() => { openDrawer = () => setOpen(true); return () => { openDrawer = null } }, [])
  return (
    <>
      <button onClick={() => setOpen(true)} data-testid="bridge-status" aria-label={label(b.state)} title={label(b.state)}
        className="flex h-9 items-center gap-2 rounded-lg border border-line bg-surface px-2.5 text-[12.5px] font-semibold text-ink-2 hover:border-line-strong cursor-pointer">
        <span className="relative flex h-2.5 w-2.5">
          {b.state === 'connected' && <span className={cn('absolute inline-flex h-full w-full rounded-full opacity-60 motion-safe:animate-ping', DOT[b.state])} />}
          <span className={cn('relative inline-flex h-2.5 w-2.5 rounded-full', DOT[b.state])} />
        </span>
        <span className="hidden lg:inline">{label(b.state)}</span>
      </button>
      <BridgeDrawer open={open} onClose={() => setOpen(false)} />
    </>
  )
}

/** A line under the header when the chosen engine cannot answer for this person yet. */
export function BridgeNotice() {
  const b = useBridge()
  if (b.state !== 'missing') return null
  return (
    <div role="status" data-testid="bridge-notice" className="mx-auto flex max-w-[1480px] items-center gap-3 px-4 py-2 text-[12.5px] text-warn sm:px-6 lg:px-8">
      <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden />
      <span>{b.info?.reason || `Connect ${aiName()} to run reliability tests and the S2TM review.`}</span>
      <button onClick={() => showBridgeSetup()} className="link ml-auto cursor-pointer font-semibold">Connect {aiName()}</button>
    </div>
  )
}

export function BridgeDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const b = useBridge()
  const nav = useNavigate()
  const [busy, setBusy] = useState(false)
  const ok = b.state === 'connected' || b.state === 'demo'
  return (
    <Drawer open={open} onClose={onClose} title="AI engine for reliability tests" width="max-w-[520px]">
      <div className="space-y-4 text-[13.5px] text-ink-2" data-testid="bridge-drawer">
        <div className={cn('flex items-start gap-3 rounded-2xl p-3.5 ring-1 ring-inset', ok ? 'bg-ok/10 ring-ok/30' : 'bg-warn/10 ring-warn/30')}>
          {ok ? <CheckCircle2 className="mt-0.5 h-5 w-5 text-ok" aria-hidden /> : <AlertTriangle className="mt-0.5 h-5 w-5 text-warn" aria-hidden />}
          <div><p className="font-semibold text-ink">{label(b.state)}</p>
            <p className="mt-0.5">{b.state === 'demo' ? 'Demo mode answers with a sample responder, so you can try every step without a token.' : ok ? `Reliability tests, the Verity loop, the S2TM review and the chat run on ${aiName()}, with your own account.` : b.info?.reason || `${aiName()} is not connected yet.`}</p></div>
        </div>
        <AiEngineInline className="rounded-xl border border-line px-3 py-2.5" />
        <p className="flex items-start gap-2"><Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-brand-600" aria-hidden />These features use the same AI engine as the Insight Agent, Claude or Kiro, whichever you choose here: nothing to install, and no shared key.</p>
        <ul className="list-disc space-y-1 pl-5">
          <li>{aiName()} only sees what the page sends it: table metadata, profiles, results and the requirement text. It has no database access.</li>
          <li>Every SQL statement it writes still goes through Spectrum's guard, validator and read-only runner before it runs.</li>
          <li>There is no cap on the number of tests: {aiName()} writes as many as the risks need.</li>
        </ul>
        <div className="flex flex-wrap gap-2 pt-1">
          {!ok && <Button variant="primary" icon={<KeyRound className="h-4 w-4" />} onClick={() => { onClose(); nav(aiConnect().href) }}>Connect {aiName()}</Button>}
          <Button icon={<RefreshCw className={cn('h-4 w-4', busy && 'animate-spin')} />} onClick={async () => { setBusy(true); try { await detect() } finally { setBusy(false) } }}>Check again</Button>
        </div>
      </div>
    </Drawer>
  )
}
