// The carousel's arithmetic, kept pure so it can be tested: which way round a card sits, where it is drawn for a given
// distance from the centre, and where a flick comes to rest. Positions are in cards: 0 is the first card, 1.5 is halfway
// between the second and third. cardsCarousel.ts drives these from a spring and writes the transforms.

export type Geometry = { step: number; depth: number; angle: number }
export type Pose = { x: number; z: number; rot: number; scale: number; opacity: number; visible: boolean; zIndex: number }

export const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))
/** i modulo n, always in 0..n-1 (also for negative i) */
export const wrap = (i: number, n: number) => ((i % n) + n) % n
/** A deck loops only when it has enough cards that a card never jumps across a visible gap. */
export const loops = (n: number) => n >= 5

/** Signed distance of card `i` from the position `pos`; when the deck loops it is the short way round, in (-n/2, n/2]. */
export function offsetOf(i: number, pos: number, n: number, infinite: boolean): number {
  const d = i - pos
  if (!infinite) return d
  const w = wrap(d, n)
  return w > n / 2 ? w - n : w
}

/** Where and how a card is drawn when it sits `o` cards from the centre: sideways, back in depth, turned toward the centre,
 *  a little smaller and fainter. Fully gone by 2.5 cards (so a looping deck can hand a card from one side to the other unseen). */
export function poseAt(o: number, g: Geometry): Pose {
  const a = Math.abs(o), s = Math.sign(o) || 0
  const x = s * (Math.min(a, 1) * g.step + Math.max(0, Math.min(a, 2.5) - 1) * g.step * 0.62)
  const z = -g.depth * Math.min(a, 2.5)
  const rot = -clamp(o, -1, 1) * g.angle - s * Math.max(0, Math.min(a, 2) - 1) * 4
  const scale = 1 - 0.09 * Math.min(a, 2.5)
  const opacity = a <= 1 ? 1 - 0.28 * a : a <= 2 ? 0.72 - 0.5 * (a - 1) : Math.max(0, 0.22 * (1 - (a - 2) / 0.5))
  return { x: x + 0, z: z + 0, rot: rot + 0, scale, opacity, visible: a < 2.5, zIndex: Math.round(100 - a * 20) }   // + 0 turns -0 into 0
}

/** The card nearest the centre. */
export const activeOf = (pos: number, n: number, infinite: boolean) => (infinite ? wrap(Math.round(pos), n) : clamp(Math.round(pos), 0, n - 1))

/** Where a release comes to rest: the position carried a short way by its velocity (cards per second), rounded to a whole
 *  card, never more than two cards from where it was let go, and kept inside the deck when it does not loop. */
export function snapTarget(pos: number, velocity: number, n: number, infinite: boolean, horizon = 0.2): number {
  const base = Math.round(pos)
  let t = clamp(Math.round(pos + velocity * horizon), base - 2, base + 2)
  if (!infinite) t = clamp(t, 0, n - 1)
  return t
}

/** The whole-number position for card `i` that is closest to where the carousel is heading (so "go to card 5" turns the short way). */
export function targetFor(i: number, from: number, n: number, infinite: boolean): number {
  return infinite ? from + offsetOf(i, from, n, true) : clamp(i, 0, n - 1)
}

/** Past the ends of a deck that does not loop, a drag meets resistance. */
export function rubber(p: number, n: number, resist = 0.35): number {
  if (p < 0) return p * resist
  if (p > n - 1) return n - 1 + (p - (n - 1)) * resist
  return p
}
