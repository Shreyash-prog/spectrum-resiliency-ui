import { beforeEach, describe, expect, it, vi } from 'vitest'
import { getPrefs, setPrefs } from './agentPrefs'

describe('shared answer settings', () => {
  beforeEach(() => {
    const m = new Map<string, string>()
    vi.stubGlobal('localStorage', { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k), clear: () => m.clear() })
  })
  it('every setter persists, so a slash command and a sidebar click both survive a reload', () => {
    setPrefs({ depth: 'detailed' }); setPrefs({ mode: 'deep' }); setPrefs({ memory: 'learn' })
    expect(getPrefs()).toMatchObject({ depth: 'detailed', mode: 'deep', memory: 'learn' })
    expect(localStorage.getItem('so_depth')).toBe('detailed')
    expect(localStorage.getItem('so_mode')).toBe('deep')
    expect(localStorage.getItem('so_memory')).toBe('learn')
  })
})
