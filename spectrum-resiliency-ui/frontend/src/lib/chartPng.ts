// A PNG of a chart: either the data URL an ECharts instance gives, or the Recharts SVG drawn onto a canvas with its CSS colours resolved
// (an SVG on its own cannot see the page's CSS variables, so every colour is copied across as a plain value first).
const PROPS = ['fill', 'stroke', 'stop-color', 'stroke-width', 'stroke-dasharray', 'opacity', 'fill-opacity', 'stroke-opacity', 'font-size', 'font-family', 'font-weight', 'text-anchor']

export async function svgToPngBlob(svg: SVGSVGElement, background: string, maxPx = 2400): Promise<Blob> {
  const rect = svg.getBoundingClientRect(), w = Math.max(1, Math.round(rect.width)), h = Math.max(1, Math.round(rect.height))
  const copy = svg.cloneNode(true) as SVGSVGElement
  const src = [svg, ...Array.from(svg.querySelectorAll('*'))], dst = [copy, ...Array.from(copy.querySelectorAll('*'))]
  src.forEach((el, i) => {
    const cs = getComputedStyle(el), d = dst[i] as SVGElement
    for (const p of PROPS) { const v = cs.getPropertyValue(p); if (v) d.style.setProperty(p, v) }
  })
  copy.setAttribute('xmlns', 'http://www.w3.org/2000/svg'); copy.setAttribute('width', String(w)); copy.setAttribute('height', String(h))
  const url = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(copy)], { type: 'image/svg+xml;charset=utf-8' }))
  try {
    const img = new Image(); img.decoding = 'async'
    await new Promise<void>((ok, bad) => { img.onload = () => ok(); img.onerror = () => bad(new Error('The chart could not be turned into a picture')); img.src = url })
    const scale = Math.min(2, maxPx / Math.max(w, h))                       // 2x is plenty; larger only costs space
    const cv = document.createElement('canvas'); cv.width = Math.round(w * scale); cv.height = Math.round(h * scale)
    const g = cv.getContext('2d')!; g.fillStyle = background; g.fillRect(0, 0, cv.width, cv.height); g.drawImage(img, 0, 0, cv.width, cv.height)
    return await new Promise<Blob>((ok, bad) => cv.toBlob((b) => (b ? ok(b) : bad(new Error('No picture was produced'))), 'image/png'))
  } finally { URL.revokeObjectURL(url) }
}
export const dataUrlToBlob = (u: string): Blob => { const [h, b] = u.split(','); const bin = atob(b), a = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) a[i] = bin.charCodeAt(i); return new Blob([a], { type: /:(.*?);/.exec(h)?.[1] || 'image/png' }) }
