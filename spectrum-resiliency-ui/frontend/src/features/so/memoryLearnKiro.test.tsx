// @vitest-environment jsdom
// The Memory control is driven by the server's capability flags, not by the engine's name: on Kiro with the full analysis engine Learn can be
// chosen exactly as on Claude; on the lighter Kiro agent it stays greyed out with a reason that does not mention another engine.
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { canLearn, learnOffReason, MemorySwitch } from './AnalystWorkspace'

vi.mock('@/lib/api', () => ({ api: vi.fn(async () => ({})) }))
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const budget = (path: 'full' | 'light') => ({ claude_available: false, insight_engine: 'kiro', capabilities: { engine_path: path, memory_learn: path === 'full', reason: path === 'full' ? null : 'SO_KIRO_ENGINE=light' } })
const learn = () => document.querySelector('[data-testid="memory-learn"]') as HTMLButtonElement

let root: Root, host: HTMLDivElement
beforeEach(() => { host = document.body.appendChild(document.createElement('div')); root = createRoot(host) })
afterEach(async () => { await act(async () => { root.unmount() }); host.remove() })

describe('Memory on Kiro', () => {
  it('Learn can be chosen when Kiro drives the full engine', async () => {
    const picked: string[] = []
    const b = budget('full')
    await act(async () => { root.render(<MemorySwitch value="learn" onChange={(m) => picked.push(m)} learnAvailable={canLearn(b)} offReason={learnOffReason(b)} />) })
    expect(learn().disabled).toBe(false)
    expect(learn().getAttribute('aria-checked')).toBe('true')                 // the stored choice (Learn) is shown as Learn, not downgraded to On
    await act(async () => { learn().dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    expect(picked).toEqual(['learn'])
  })
  it('Learn stays greyed out on the lighter Kiro agent, with a reason in plain words', async () => {
    const b = budget('light')
    await act(async () => { root.render(<MemorySwitch value="learn" onChange={() => undefined} learnAvailable={canLearn(b)} offReason={learnOffReason(b)} />) })
    expect(learn().disabled).toBe(true)
    expect(learn().title).toMatch(/lighter agent/)
    expect(learn().title).not.toMatch(/Claude|DEMO/)
    expect((document.querySelector('[data-testid="memory-use"]') as HTMLButtonElement).getAttribute('aria-checked')).toBe('true')   // Learn reads and acts as On
  })
})
