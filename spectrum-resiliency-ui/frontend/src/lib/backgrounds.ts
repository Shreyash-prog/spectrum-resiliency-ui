// Which background file to show, and where to point it, for the window it is shown in.
//
// The originals are portrait (9:16, 720 px wide). Stretched over a landscape screen by the browser they were cropped to a thin band and
// enlarged 2 to 5 times, so they looked soft and blocky. Each background now comes in two framings, built by tools/make_backgrounds.sh:
//   p  portrait, small: phones, narrow windows, tablets held upright. The whole frame, so it stays sharp.
//   l  landscape 1920x1080: laptops and monitors. The best 16:9 band of the original, prepared once at full size.
export type BgName = 'login-bg' | 'cards-dark' | 'cards-light'
export type Framing = 'p' | 'l'

/** Landscape only when the window is wider than tall AND has real room (a phone turned sideways is 390 px tall: the small portrait file is the right size for it). */
export const pickFraming = (width: number, height: number): Framing => (width >= height && Math.min(width, height) >= 500 ? 'l' : 'p')

// Where the interesting part of each frame sits (object-position): the browser crops a little when the window is not exactly the file's shape, and it should crop the
// empty sky, not the bright core.
const FOCUS: Record<BgName, Record<Framing, string>> = {
  'login-bg': { l: '50% 50%', p: '38% 42%' },
  'cards-dark': { l: '50% 50%', p: '50% 52%' },
  'cards-light': { l: '50% 50%', p: '55% 55%' },
}

export type BgAsset = { src: string; poster: string; position: string; framing: Framing }
export function bgAsset(name: BgName, framing: Framing): BgAsset {
  return { src: `/media/${name}-${framing}.mp4`, poster: `/media/${name}-${framing}-poster.jpg`, position: FOCUS[name][framing], framing }
}
