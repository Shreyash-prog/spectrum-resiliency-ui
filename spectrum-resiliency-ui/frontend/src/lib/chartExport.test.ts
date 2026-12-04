import { describe, expect, it } from 'vitest'
import { FORMATS, requestBody, sizeLabel } from './chartExport'

describe('chart export request', () => {
  const spec = { kind: 'line', title: 'Rows', x: ['a'], series: [{ name: 'n', data: [1] }] }
  it('names the five formats the server builds', () => { expect(FORMATS.map((f) => f.id)).toEqual(['html', 'pptx', 'xlsx', 'pdf', 'docx']); expect(FORMATS.map((f) => f.ext)).toEqual(['html', 'pptx', 'xlsx', 'pdf', 'docx']) })
  it('sends the specs, title, palette id, theme and the exact palette colours', () => {
    const b = requestBody([spec], { palette: 'sunset', dark: true })
    expect(b).toMatchObject({ charts: [spec], title: 'Rows', palette: 'sunset', theme: 'dark' })
    expect(b.palette_colors).toHaveLength(8); expect(b.palette_colors[0]).toBe('#FF7A52')
    expect(requestBody([spec], { palette: 'spectrum', dark: false, title: 'Mine' })).toMatchObject({ title: 'Mine', theme: 'light' })
  })
  it('shows a readable size', () => { expect(sizeLabel(800)).toBe('1 kB'); expect(sizeLabel(250000)).toBe('250 kB'); expect(sizeLabel(2_400_000)).toBe('2.4 MB') })
})
