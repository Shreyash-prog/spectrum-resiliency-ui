import { describe, expect, it } from 'vitest'
import { bgAsset, pickFraming } from './backgrounds'

describe('background framing', () => {
  it('uses the landscape file on laptops and monitors', () => {
    for (const [w, h] of [[2560, 1440], [1920, 1080], [1536, 864], [1440, 900], [1366, 768], [1024, 768]]) expect(pickFraming(w, h)).toBe('l')
  })
  it('uses the small portrait file on phones and tablets held upright', () => {
    for (const [w, h] of [[768, 1024], [430, 932], [390, 844], [360, 640]]) expect(pickFraming(w, h)).toBe('p')
  })
  it('keeps a phone turned sideways on the small file (it is only 390 px tall)', () => {
    expect(pickFraming(844, 390)).toBe('p')
    expect(pickFraming(932, 430)).toBe('p')
  })
  it('a square-ish window with room counts as landscape, one just under 500 px does not', () => {
    expect(pickFraming(800, 800)).toBe('l')
    expect(pickFraming(700, 480)).toBe('p')
  })
  it('names the video and its matching poster, and points at the focus', () => {
    expect(bgAsset('cards-dark', 'l')).toEqual({ src: '/media/cards-dark-l.mp4', poster: '/media/cards-dark-l-poster.jpg', position: '50% 50%', framing: 'l' })
    expect(bgAsset('login-bg', 'p').position).toBe('38% 42%')
  })
})
