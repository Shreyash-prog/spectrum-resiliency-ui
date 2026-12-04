import { describe, expect, it } from 'vitest'
import { checkSkillText, MAX_SKILL_BYTES, SKILL_TEMPLATE } from './SkillsPage'

describe('skill file checks', () => {
  it('accepts the template and refuses empty, oversized and front-matter-less text', () => {
    expect(checkSkillText(SKILL_TEMPLATE)).toBeNull()
    expect(checkSkillText('   ')).toMatch(/empty/)
    expect(checkSkillText('1. just a step')).toMatch(/front matter/)
    expect(checkSkillText('---\nname: x\n---\n' + 'a'.repeat(MAX_SKILL_BYTES))).toMatch(/20 KB/)
  })
})
