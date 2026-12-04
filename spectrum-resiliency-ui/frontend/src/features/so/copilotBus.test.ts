import { describe, expect, it } from 'vitest'
import { statusFacts } from './copilotBus'

describe('statusFacts', () => {
  it('carries the SLO, the status counts and the incidents', () => {
    const f = statusFacts({ slo: { due: 10, met: 8, pct: 80 }, counts: { LATE: 2, COMPLETED: 8, 'NOT STARTED': 0 }, incidents: { open: 3, sev1: 1, unacknowledged: 2 } })
    expect(f[0]).toContain('8 of 10'); expect(f[0]).toContain('80%')
    expect(f[1]).toBe('Products by status: 2 late, 8 completed')
    expect(f[2]).toContain('3 (1 SEV1')
  })
  it('says so when nothing is due', () => {
    expect(statusFacts({ slo: { due: 0, met: 0, pct: null }, counts: {}, incidents: { open: 0, sev1: 0, unacknowledged: 0 } })[0]).toContain('nothing is due')
  })
})
