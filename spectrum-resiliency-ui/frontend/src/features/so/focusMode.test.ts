import { beforeEach, describe, expect, it } from 'vitest'
import { escapeAction, exitFocus, enterFocus, focusState, isShortcut, keyFor, nextPhase, readFlag, resetFocusForTests, shortcutLabel, showJump, toggleFocus, wantsFocusFromUrl, withFocusParam, writeFlag } from './focusMode'

const k = (o: Partial<{ key: string; ctrlKey: boolean; metaKey: boolean; shiftKey: boolean; altKey: boolean }> = {}) => ({ key: 'F', ctrlKey: true, metaKey: false, shiftKey: true, altKey: false, ...o })

describe('focus mode rules', () => {
  it('matches Ctrl/Cmd+Shift+F only', () => {
    expect(isShortcut(k())).toBe(true)
    expect(isShortcut(k({ key: 'f', ctrlKey: false, metaKey: true }))).toBe(true)
    expect(isShortcut(k({ shiftKey: false }))).toBe(false)
    expect(isShortcut(k({ altKey: true }))).toBe(false)
    expect(isShortcut(k({ ctrlKey: false }))).toBe(false)
    expect(isShortcut(k({ key: 'g' }))).toBe(false)
    expect(shortcutLabel(true)).toBe('⌘⇧F'); expect(shortcutLabel(false)).toBe('Ctrl+Shift+F')
  })
  const base = { defaultPrevented: false, targetIsEditBox: false, popoverOpen: false, leftOpen: false, rightOpen: false }
  it('Escape leaves only when nothing else wants it', () => {
    expect(escapeAction(base)).toBe('exit')
    expect(escapeAction({ ...base, popoverOpen: true })).toBe('ignore')
    expect(escapeAction({ ...base, targetIsEditBox: true })).toBe('ignore')
    expect(escapeAction({ ...base, defaultPrevented: true })).toBe('ignore')
  })
  it('Escape closes the right drawer, then the left, then exits', () => {
    expect(escapeAction({ ...base, leftOpen: true, rightOpen: true })).toBe('close-right')
    expect(escapeAction({ ...base, leftOpen: true })).toBe('close-left')
  })
  it('reads and builds the deep link', () => {
    expect(wantsFocusFromUrl('?focus=1', '')).toBe(true); expect(wantsFocusFromUrl('?a=1&focus=1', '')).toBe(true)
    expect(wantsFocusFromUrl('', '#focus')).toBe(true); expect(wantsFocusFromUrl('?focus=0', '')).toBe(false); expect(wantsFocusFromUrl('', '')).toBe(false)
    expect(withFocusParam('', true)).toBe('?focus=1'); expect(withFocusParam('?a=1', true)).toBe('?a=1&focus=1')
    expect(withFocusParam('?a=1&focus=1', false)).toBe('?a=1'); expect(withFocusParam('?focus=1', false)).toBe('')
  })
  it('persists flags per person and survives a broken store', () => {
    const m = new Map<string, string>(); const s = { getItem: (x: string) => m.get(x) ?? null, setItem: (x: string, v: string) => void m.set(x, v) }
    expect(keyFor('so_focus_default', 'A@B.com')).toBe('so_focus_default:a@b.com'); expect(keyFor('so_focus_default')).toBe('so_focus_default')
    expect(readFlag(s, 'x')).toBe(false); expect(readFlag(s, 'x', true)).toBe(true)
    writeFlag(s, 'x', true); expect(readFlag(s, 'x')).toBe(true); writeFlag(s, 'x', false); expect(readFlag(s, 'x', true)).toBe(false)
    const bad = { getItem: () => { throw new Error('blocked') }, setItem: () => { throw new Error('blocked') } }
    expect(readFlag(bad, 'x', true)).toBe(true); expect(() => writeFlag(bad, 'x', true)).not.toThrow()
  })
  it('phases: leaving is skipped with reduced motion', () => {
    expect(nextPhase('off', 'on', false)).toBe('on'); expect(nextPhase('on', 'off', false)).toBe('leaving'); expect(nextPhase('on', 'off', true)).toBe('off'); expect(nextPhase('off', 'off', false)).toBe('off')
  })
  it('shows Jump to latest only when well above the end', () => {
    expect(showJump({ scrollHeight: 2000, scrollTop: 1500, clientHeight: 400 })).toBe(false)
    expect(showJump({ scrollHeight: 2000, scrollTop: 600, clientHeight: 400 })).toBe(true)
  })
})

describe('focus store', () => {
  beforeEach(() => resetFocusForTests())
  it('toggles on and off (instantly without matchMedia)', () => {
    toggleFocus(); expect(focusState().phase).toBe('on')
    toggleFocus(); expect(['off', 'leaving']).toContain(focusState().phase)
  })
  it('enter cancels a pending leave', () => { enterFocus(); exitFocus(); enterFocus(); expect(focusState().phase).toBe('on') })
})
