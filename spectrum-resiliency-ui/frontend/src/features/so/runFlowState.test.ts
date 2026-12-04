import { describe, expect, it } from 'vitest'
import { applyStreamEvent } from './Copilot'
import { closeOpenSteps, fileCardNote, flowNodes, flowStatus, INTERRUPTED, type FlowTurn } from './runFlowState'

const step = (id: string, ok?: boolean) => ({ id, name: 'run_query', purpose: `step ${id}`, ok })
const turn = (over: Partial<FlowTurn> = {}): FlowTurn => ({ question: 'q', tools: [], text: '', ...over })

describe('run flow: the chip after a run ends', () => {
  it('while running it shows the step in progress and its position', () => {
    const t = turn({ streaming: true, plan: { steps: ['a'] }, tools: [step('1', true), step('2')] })
    const s = flowStatus(t)
    expect(s).toMatchObject({ state: 'running', live: true, label: 'SQL guard → warehouse', count: '5/7' })
  })
  it('a crash stops it: Failed, the final count of finished steps, the open step interrupted, nothing active', () => {
    const t = turn({ streaming: false, error: 'The run stopped because a working folder on the server was missing.', plan: { steps: ['a'] }, tools: [step('1', true), step('2', true), step('3')], text: 'partial' })
    const nodes = flowNodes(t)
    expect(nodes.some((n) => n.state === 'active' || n.state === 'wait')).toBe(false)
    expect(nodes.find((n) => n.key === '3')).toMatchObject({ state: 'fail', sub: 'Interrupted' })
    expect(flowStatus(t, nodes)).toMatchObject({ state: 'failed', label: 'Failed', live: false, count: '5/8', done: 5, total: 8 })
  })
  it('an engine that stopped but whose findings were kept and answered: only the engine stage failed', () => {
    const t = turn({ failed: true, text: 'x', tools: [step('1', true)], answer: { facts: [], provenance: [], engine: { used: 'claude', ended: 'error', tokens: { input_tokens: 41000, output_tokens: 2600 } } } })
    const nodes = flowNodes(t)
    expect(nodes.find((n) => n.key === 'engine')).toMatchObject({ state: 'fail', sub: '44k tokens' })       // the real tokens, not 0
    expect(nodes.find((n) => n.key === 'answer')?.state).toBe('done')
    expect(flowStatus(t, nodes).label).toBe('Failed')
  })
  it('Stop reads Stopped, a clean end reads Done, and an estimated usage says so', () => {
    expect(flowStatus(turn({ cancelled: true, tools: [step('1')] })).label).toBe('Stopped')
    const ok = turn({ text: 'x', tools: [step('1', true)], answer: { facts: [1], provenance: [1], engine: { used: 'claude', tokens: { input_tokens: 10 } } } })
    expect(flowStatus(ok)).toMatchObject({ state: 'done', label: 'Done', count: '6/6' })
    const est = turn({ failed: true, text: 'x', answer: { facts: [], provenance: [], engine: { used: 'claude', estimated: true, tokens: {} } } })
    expect(flowNodes(est).find((n) => n.key === 'engine')?.sub).toBe('usage estimated')
  })
})

describe('the reducer on terminal events', () => {
  const start = () => {
    let t = applyStreamEvent([], { type: 'tool_start', id: 'a', name: 'run_query', purpose: 'p' } as never)
    t = applyStreamEvent(t, { type: 'tool_result', id: 'a', ok: true, ms: 5 } as never)
    return applyStreamEvent(t, { type: 'tool_start', id: 'b', name: 'extract', purpose: 'p2' } as never)
  }
  it('a terminal error ends the stream state and closes the step still running as interrupted', () => {
    const t = applyStreamEvent(start(), { type: 'error', text: 'The run stopped because of an unexpected problem on the server.', terminal: true } as never)
    const last = t[t.length - 1]
    expect(last.streaming).toBe(false)
    expect(last.error).toContain('unexpected problem')
    expect(last.tools.map((s) => s.ok)).toEqual([true, false])
    expect(last.tools[1]).toMatchObject({ interrupted: true, error: INTERRUPTED })
  })
  it('an error that is not terminal keeps the turn open until done, which then closes it', () => {
    let t = applyStreamEvent(start(), { type: 'error', text: 'Kiro stopped (exit 1)' } as never)
    expect(t[t.length - 1].streaming).toBe(true)
    t = applyStreamEvent(t, { type: 'done', message_id: 7, elapsed_sec: 3 } as never)
    expect(t[t.length - 1]).toMatchObject({ streaming: false, message_id: 7 })
  })
  it('stopped marks the run failed without a second copy of the message; cancelled, done and end close open steps too', () => {
    const s = applyStreamEvent(start(), { type: 'stopped', reason: 'error', text: 'x' } as never)
    expect(s[s.length - 1]).toMatchObject({ failed: true })
    expect(s[s.length - 1].error).toBeUndefined()
    for (const type of ['cancelled', 'done', 'end']) {
      const t = applyStreamEvent(start(), { type } as never)
      expect(t[t.length - 1].tools[1].ok).toBe(false)
    }
    expect(closeOpenSteps([{ ok: true }, { ok: false, error: 'refused' }])).toEqual([{ ok: true }, { ok: false, error: 'refused' }])       // finished steps are untouched
  })
  it('a trial or superseded file loses its card, a rebuild replaces the earlier one, and findings are kept for the list under the answer', () => {
    let t = applyStreamEvent([], { type: 'file', file: { report_id: 'daa-1', title: 'probe.xlsx', url: '/x', format: 'xlsx', origin: 'agent' } } as never)
    t = applyStreamEvent(t, { type: 'file', file: { report_id: 'daa-2', title: 'Billing_GP.xlsx', url: '/y', format: 'xlsx', origin: 'agent' } } as never)
    t = applyStreamEvent(t, { type: 'file', replaces: 'daa-2', file: { report_id: 'daa-3', title: 'Billing_GP.xlsx', url: '/z', format: 'xlsx', origin: 'agent' } } as never)
    t = applyStreamEvent(t, { type: 'file_removed', report_id: 'daa-1' } as never)
    expect(t[0].files.map((f) => f.report_id)).toEqual(['daa-3'])
    t = applyStreamEvent(t, { type: 'findings', summary: 'Critique: 1 blocking', items: [{ severity: 'block', code: 'file_chart_missing', text: 'the workbook holds no chart' }] } as never)
    expect(t[0].findings?.items).toHaveLength(1)
  })
})

describe('file cards say who made the file', () => {
  it('built by the agent for a tool-made file, made from this answer for the export', () => {
    expect(fileCardNote({ format: 'xlsx', origin: 'agent' })).toContain('XLSX · built by the agent')
    expect(fileCardNote({ format: 'pdf' })).toContain('built by the agent')
    expect(fileCardNote({ format: 'pdf', origin: 'export' })).toContain('made from this answer')
    expect(fileCardNote({ format: 'xlsx' })).not.toMatch(/current evidence/)
  })
})
