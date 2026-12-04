import { beforeEach, describe, expect, it, vi } from 'vitest'

// the project's tests run in node: small stand-ins for what the module touches
const store = new Map<string, string>()
let throwOnSet = false
const classes = new Set<string>()
const root = { dataset: {} as Record<string, string>, classList: { toggle: (n: string, on: boolean) => { if (on) classes.add(n); else classes.delete(n) }, contains: (n: string) => classes.has(n) } }
const load = async () => { vi.resetModules(); return import('./motionPref') }

describe('motion preference', () => {
  beforeEach(() => {
    store.clear(); classes.clear(); delete root.dataset.motion; throwOnSet = false
    vi.stubGlobal('localStorage', { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => { if (throwOnSet) throw new Error('blocked'); store.set(k, v) } })
    vi.stubGlobal('document', { documentElement: root })
    // a remote desktop that wrongly reports "reduce motion": the module must not even ask
    vi.stubGlobal('matchMedia', (q: string) => ({ matches: q.includes('reduce'), addEventListener() {}, removeEventListener() {}, media: q }))
    vi.stubGlobal('navigator', {})
  })

  it('is On by default, even when the system says reduce', async () => {
    const m = await load()
    expect(m.motionMode()).toBe('on'); expect(m.motionOff()).toBe(false)
    expect(root.dataset.motion).toBe('on'); expect(classes.has('motion-off')).toBe(false)
  })
  it('Off is a choice that persists and sets data-motion', async () => {
    let m = await load()
    m.setMotionMode('off')
    expect(m.motionOff()).toBe(true); expect(root.dataset.motion).toBe('off'); expect(classes.has('motion-off')).toBe(true)
    expect(store.get('rs_motion')).toBe('off')
    m = await load()                         // a new page load reads it back
    expect(m.motionOff()).toBe(true); expect(root.dataset.motion).toBe('off')
    m.setMotionMode('on')
    expect(m.motionOff()).toBe(false); expect(root.dataset.motion).toBe('on')
  })
  it('Save-Data turns motion off only when the person never chose', async () => {
    vi.stubGlobal('navigator', { connection: { saveData: true } })
    let m = await load()
    expect(m.chosenMode()).toBeNull(); expect(m.motionOff()).toBe(true)
    store.set('rs_motion', 'on')
    m = await load()
    expect(m.motionOff()).toBe(false)
  })
  it('ignores junk in storage', async () => {
    store.set('rs_motion', 'reduced')
    const m = await load()
    expect(m.chosenMode()).toBeNull(); expect(m.motionMode()).toBe('on')
  })
  it('keeps working when storage throws', async () => {
    const m = await load()
    throwOnSet = true
    expect(() => m.setMotionMode('off')).not.toThrow()
    expect(root.dataset.motion).toBe('on')   // nothing was saved, so On is still what is in force
  })
})
