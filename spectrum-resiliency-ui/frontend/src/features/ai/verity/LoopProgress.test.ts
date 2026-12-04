import { describe, expect, it } from 'vitest'
import { loopFraction, loopPhases } from './LoopProgress'
import { ORDER, type RunState } from './verityRun'

const st = (over: Record<string, string>) => ({ st: Object.fromEntries(ORDER.map((k) => [k, { state: over[k] || 'off' }])) }) as unknown as Pick<RunState, 'st'>

describe('loop progress follows the Pulse Board', () => {
  it('has one step per station in board order', () => {
    expect(loopPhases(st({})).map((p) => p.name)).toEqual(['Scope', 'Planner', 'Fact-check', 'Author', 'SQL Validator', 'Guard', 'Runner', 'Critic', 'Forecaster', 'Reporter'])
  })
  it('moves as soon as the first station works, and reaches 1 only when all are done', () => {
    expect(loopFraction(loopPhases(st({})))).toBe(0)
    expect(loopFraction(loopPhases(st({ scope: 'working' })))).toBeCloseTo(0.05, 5)
    expect(loopFraction(loopPhases(st({ scope: 'done', planner: 'working' })))).toBeCloseTo(0.15, 5)
    expect(loopFraction(loopPhases(st(Object.fromEntries(ORDER.map((k) => [k, 'done'])))))).toBe(1)
  })
  it('counts rejected stations as finished and waiting ones as running', () => {
    const p = loopPhases(st({ scope: 'done', planner: 'waiting', factcheck: 'rejected' }))
    expect(p.map((x) => x.state).slice(0, 3)).toEqual(['done', 'running', 'done'])
  })
})
