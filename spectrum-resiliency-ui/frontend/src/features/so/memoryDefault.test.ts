import { beforeEach, describe, expect, it, vi } from 'vitest'
import { canLearn, effectiveMemory, learnOffReason, readMemory } from './AnalystWorkspace'

describe('memory default', () => {
  beforeEach(() => {
    const m = new Map<string, string>()
    vi.stubGlobal('localStorage', { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k), clear: () => m.clear() })
  })
  it('is Learn unless the person chose otherwise', () => {
    expect(readMemory()).toBe('learn')
    localStorage.setItem('so_memory', 'off'); expect(readMemory()).toBe('off')
    localStorage.setItem('so_memory', 'use'); expect(readMemory()).toBe('use')
    localStorage.setItem('so_memory', 'junk'); expect(readMemory()).toBe('learn')
  })
  it('Learn reads and acts as On where the live engine is not available (demo)', () => {
    expect(effectiveMemory('learn', false)).toBe('use')
    expect(effectiveMemory('learn', true)).toBe('learn')
    expect(effectiveMemory('off', false)).toBe('off')
    expect(effectiveMemory('use', true)).toBe('use')
  })
  it('Learn follows the server capability flag, so Kiro on the full engine can learn and the lighter Kiro agent cannot', () => {
    const kiro = (path: 'full' | 'light') => ({ claude_available: false, insight_engine: 'kiro', capabilities: { engine_path: path, memory_learn: path === 'full', reason: path === 'full' ? null : 'SO_KIRO_ENGINE=light' } })
    expect(canLearn(kiro('full'))).toBe(true)                                     // Kiro drives the full analysis engine: Learn is selectable, as for Claude
    expect(effectiveMemory('learn', canLearn(kiro('full')))).toBe('learn')
    expect(canLearn(kiro('light'))).toBe(false)                                   // the lighter fallback still shows the truth
    expect(effectiveMemory('learn', canLearn(kiro('light')))).toBe('use')
    expect(learnOffReason(kiro('light'))).toMatch(/lighter agent/)
    expect(learnOffReason(kiro('light'))).not.toMatch(/Claude/)
  })
  it('without the flag (an older server) the earlier rule holds: Learn needs Claude to be available', () => {
    expect(canLearn({ claude_available: true })).toBe(true)
    expect(canLearn({ claude_available: false, insight_engine: 'kiro' })).toBe(false)
    expect(canLearn(undefined)).toBe(false)
    expect(canLearn({ claude_available: true, capabilities: { memory_learn: false } })).toBe(false)   // the flag wins when present
    expect(learnOffReason({ claude_available: false })).toMatch(/DEMO/)
  })
})
