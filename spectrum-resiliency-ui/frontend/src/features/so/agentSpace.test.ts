import { describe, expect, it } from 'vitest'
import { applyMention, mentionMatches, slashMatches } from './agentSpace'

describe('slash intents and mentions', () => {
  it('suggests commands only while typing the first word', () => {
    expect(slashMatches('/').length).toBeGreaterThan(4)
    expect(slashMatches('/li').map((s) => s.cmd)).toEqual(['/lineage'])
    expect(slashMatches('/lineage CUST')).toEqual([]); expect(slashMatches('plain')).toEqual([])
  })
  it('only /report builds a document', () => { expect(slashMatches('/report').map((s) => s.prefix)).toEqual(['Build a report on ']) })
  it('completes @-mentions at the end of the draft', () => {
    expect(mentionMatches('check @ji').map((m) => m.tag)).toEqual(['@jira']); expect(mentionMatches('mail me@x')).toEqual([])
    expect(applyMention('check @ji', '@jira')).toBe('check @jira ')
  })
})
