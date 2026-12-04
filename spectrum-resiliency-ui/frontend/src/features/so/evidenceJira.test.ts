import { describe, expect, it } from 'vitest'
import { deepNotice, isJiraQuery, queriesOf, sourceLabel } from './evidence'

describe('Jira reads count as queries', () => {
  const jq = { query_id: 'J-ab12', sql: 'JQL: text ~ "x"', row_count: 25, total: 551, elapsed_ms: 800, source: 'Jira (jira.corp.cox.com)', env: 'DEV', tables: ['JIRA'] }
  it('is recognised by its id or its source and labelled Jira, not Oracle', () => {
    expect(isJiraQuery(jq)).toBe(true)
    expect(isJiraQuery({ query_id: 'Q-1', source: 'Oracle (live)' })).toBe(false)
    expect(sourceLabel(jq)).toBe('Jira')
  })
  it('is listed with the other queries of the turn', () => {
    const qs = queriesOf([{ id: 't', name: 'jira_search', purpose: 'Search Jira', ok: true, query: jq as never }], [])
    expect(qs).toHaveLength(1)
    expect(qs[0].query_id).toBe('J-ab12')
  })
  it('stops the Deep "no new queries" warning once a Jira search ran', () => {
    expect(deepNotice({ used: 'claude', mode: 'deep', queries: 0, cost: 3.4 })).toBe('warn')
    expect(deepNotice({ used: 'claude', mode: 'deep', queries: 1, cost: 3.4 })).toBe('none')
  })
})
