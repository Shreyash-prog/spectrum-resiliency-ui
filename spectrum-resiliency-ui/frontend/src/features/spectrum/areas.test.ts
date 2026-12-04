import { describe, expect, it } from 'vitest'
import { areaById, tabSections } from './areas'

describe('header tabs', () => {
  it('keeps Skills in the Insight Agent left rail but not in the header tabs', () => {
    const a = areaById('agent')!
    expect(a.sections.map((s) => s.label)).toEqual(['Ask the agent', 'Skills'])
    expect(tabSections(a).map((s) => s.label)).toEqual(['Ask the agent'])       // one tab: the header strip is hidden
  })
  it('leaves other areas unchanged', () => { const a = areaById('rel')!; expect(tabSections(a)).toHaveLength(a.sections.length) })
})
