import { describe, expect, it } from 'vitest'
import { CODE_SLASH } from './intents'

describe('code intents', () => {
  it('have unique commands, labels, hints and a runnable example', () => {
    expect(new Set(CODE_SLASH.map((s) => s.cmd)).size).toBe(CODE_SLASH.length)
    for (const s of CODE_SLASH) { expect(s.cmd).toMatch(/^\/[a-z]+$/); expect(s.label && s.hint && s.prefix && s.example).toBeTruthy(); expect(s.example.toLowerCase()).not.toMatch(/copilot|command center|premium/) }
  })
})
