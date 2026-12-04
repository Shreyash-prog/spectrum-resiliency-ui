import { describe, expect, it } from 'vitest'
import { safeNext } from './AuthPages'

describe('safeNext (login ?next= open-redirect hardening)', () => {
  it('keeps same-app paths with their query', () => {
    expect(safeNext('/incidents/INC-1?x=1')).toBe('/incidents/INC-1?x=1')
  })
  it('rejects external and tricky targets', () => {
    for (const v of ['//evil.com', '/\\evil.com', 'https://evil.com', '/\\\\evil', 'javascript:alert(1)', '/%0a', null, '', 'evil.com']) {
      expect(safeNext(v)).toBe(v === '/%0a' ? '/%0a' : '/horizon')
    }
  })
})
