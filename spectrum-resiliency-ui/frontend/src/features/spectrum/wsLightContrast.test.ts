import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

// Light mode: the profile chip on the workspace cards page needs its own colours (it used white text on a nearly transparent background).
describe('workspace profile chip in light mode', () => {
  const css = readFileSync(new URL('./workspaces.css', import.meta.url), 'utf8')
  it('has dark text on a light chip for the light theme', () => {
    expect(css).toMatch(/html:not\(\.dark\) \.ws-user \.who \{ color: #0b1f3a; \}/)
    expect(css).toMatch(/html:not\(\.dark\) \.ws-user \{ background: rgb\(255 255 255 \/ \.92\)/)
  })
})
