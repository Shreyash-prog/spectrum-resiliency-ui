import { describe, expect, it } from 'vitest'
import { applyStreamEvent } from './Copilot'

describe('stream events before any turn exists', () => {
  it('makes an assistant turn for a tool_start instead of failing (a run still going when the page opens)', () => {
    const out = applyStreamEvent([], { type: 'tool_start', id: 't1', name: 'run_query', purpose: 'Check loads' } as never)
    expect(out).toHaveLength(1)
    expect(out[0].role).toBe('assistant')
    expect(out[0].tools).toEqual([{ id: 't1', name: 'run_query', purpose: 'Check loads' }])
  })
  it('after a user turn it starts the assistant turn, and keeps adding to it', () => {
    const user = { role: 'user', text: 'hi', tools: [], charts: [], datasets: [], visuals: [], diagrams: [], tables: [], files: [] } as never
    let t = applyStreamEvent([user], { type: 'tool_start', id: 'a', name: 'x', purpose: 'p' } as never)
    t = applyStreamEvent(t, { type: 'tool_result', id: 'a', ok: true, ms: 5 } as never)
    expect(t).toHaveLength(2)
    expect(t[1].tools[0].ok).toBe(true)
  })
})
