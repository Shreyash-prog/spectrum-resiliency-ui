import { describe, expect, it } from 'vitest'
import { activeOf, loops, offsetOf, poseAt, rubber, snapTarget, targetFor, wrap } from './carouselMath'

const g = { step: 200, depth: 150, angle: 36 }

describe('carousel math', () => {
  it('wraps any index into the deck', () => {
    expect([wrap(0, 6), wrap(6, 6), wrap(-1, 6), wrap(13, 6), wrap(-13, 6)]).toEqual([0, 0, 5, 1, 5])
  })
  it('loops only when there are enough cards', () => { expect([loops(4), loops(5), loops(6)]).toEqual([false, true, true]) })

  it('gives the short way round when looping, and the plain distance otherwise', () => {
    expect(offsetOf(5, 0, 6, true)).toBe(-1)          // the last card sits just left of the first
    expect(offsetOf(1, 5, 6, true)).toBe(2)
    expect(offsetOf(3, 0, 6, true)).toBe(3)           // exactly opposite: n/2 stays positive
    expect(offsetOf(5, 0, 6, false)).toBe(5)
    expect(offsetOf(2, 3.5, 6, true)).toBeCloseTo(-1.5)
  })

  it('draws the centre card flat, full size and opaque', () => {
    const p = poseAt(0, g)
    expect(p).toMatchObject({ x: 0, z: 0, rot: 0, scale: 1, opacity: 1, visible: true, zIndex: 100 })
  })
  it('turns neighbours toward the centre, mirrored left and right', () => {
    const r = poseAt(1, g), l = poseAt(-1, g)
    expect(r.x).toBe(200); expect(l.x).toBe(-200)
    expect(r.rot).toBe(-36); expect(l.rot).toBe(36)
    expect(r.z).toBe(-150); expect(r.scale).toBeCloseTo(0.91); expect(r.opacity).toBeCloseTo(0.72)
    expect(r.zIndex).toBeLessThan(poseAt(0, g).zIndex)
  })
  it('moves smoothly: no jump in x, depth or opacity across the whole range', () => {
    let prev = poseAt(-3, g)
    for (let o = -2.99; o <= 3; o += 0.01) {
      const p = poseAt(o, g)
      expect(Math.abs(p.x - prev.x)).toBeLessThan(4); expect(Math.abs(p.opacity - prev.opacity)).toBeLessThan(0.05); expect(Math.abs(p.rot - prev.rot)).toBeLessThan(1.2)
      prev = p
    }
  })
  it('hides cards two and a half or more away, fading to nothing first', () => {
    expect(poseAt(2.49, g).visible).toBe(true); expect(poseAt(2.5, g).visible).toBe(false)
    expect(poseAt(2.5, g).opacity).toBe(0); expect(poseAt(-2.5, g).opacity).toBe(0)
    expect(poseAt(2.2, g).opacity).toBeGreaterThan(0); expect(poseAt(2.2, g).opacity).toBeLessThan(poseAt(1.5, g).opacity)
  })
  it('a looping deck of five or six hands a card across the back unseen', () => {
    for (const n of [5, 6]) for (let pos = 0; pos < n; pos += 0.05) for (let i = 0; i < n; i++) {
      const o = offsetOf(i, pos, n, true)
      if (Math.abs(o) >= n / 2 - 1e-9) expect(poseAt(o, g).opacity).toBeLessThanOrEqual(poseAt(2.5, g).opacity + 1e-9)
    }
  })

  it('finds the card nearest the centre', () => {
    expect(activeOf(0.4, 6, true)).toBe(0); expect(activeOf(0.6, 6, true)).toBe(1); expect(activeOf(-0.6, 6, true)).toBe(5)
    expect(activeOf(-0.6, 4, false)).toBe(0); expect(activeOf(9, 4, false)).toBe(3)
  })

  it('lets a flick carry, but never more than two cards', () => {
    expect(snapTarget(1.1, 0, 6, true)).toBe(1)                    // a slow release settles on the nearest card
    expect(snapTarget(1.1, 3, 6, true)).toBe(2)                    // a flick to the right carries one on (1.1 + 0.6)
    expect(snapTarget(1.3, -3, 6, true)).toBe(1)                   // a flick that is not strong enough to pass the halfway mark stays
    expect(snapTarget(1.4, -6, 6, true)).toBe(0)
    expect(snapTarget(1, 40, 6, true)).toBe(3)                     // capped at two cards from where it was let go
    expect(snapTarget(1, -40, 6, true)).toBe(-1)
  })
  it('keeps a deck that does not loop inside its ends', () => {
    expect(snapTarget(0.2, -9, 4, false)).toBe(0); expect(snapTarget(2.8, 9, 4, false)).toBe(3)
  })
  it('turns the short way to a chosen card', () => {
    expect(targetFor(5, 0, 6, true)).toBe(-1); expect(targetFor(1, 5, 6, true)).toBe(7); expect(targetFor(3, 8, 6, true)).toBe(9)
    expect(targetFor(7, 0, 4, false)).toBe(3)
  })
  it('resists a drag past the ends', () => {
    expect(rubber(1.5, 4)).toBe(1.5); expect(rubber(-1, 4)).toBeCloseTo(-0.35); expect(rubber(4, 4)).toBeCloseTo(3.35)
  })
})
