import { describe, expect, it } from 'vitest'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { Delta } from './extras'

const html = (pct: number, goodWhen?: 'up' | 'down') => renderToStaticMarkup(createElement(Delta, { pct, goodWhen }))

describe('Delta pill', () => {
  it('is green when up is good and the value rose', () => {
    const h = html(12.4)
    expect(h).toContain('text-ok'); expect(h).toContain('lucide-arrow-up'); expect(h).toContain('12%'); expect(h).toContain('rounded-full')
  })
  it('is red when rejects (down is good) rose', () => { expect(html(3.2, 'down')).toContain('text-bad') })
  it('is neutral when flat', () => { expect(html(0)).toContain('text-ink-3') })
})
