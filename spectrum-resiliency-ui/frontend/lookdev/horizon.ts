// Direction C - HORIZON TOPOGRAPHY: a landscape made of data. A dot-matrix terrain (heights from a slow
// field, like volume history) stretches to a luminous dawn horizon; lineage runs across it as rivers of
// light; each data product is a beam rising from the land - a red beam where a product is failing.
// The camera glides low over the terrain toward the horizon.
import * as THREE from 'three'
import { type Direction, glowTexture, NOISE } from './common'

const TERRAIN = `${NOISE}
  float terrain(vec2 p, float t){
    vec2 q = p*0.075;            // the land is still; the camera moves over it
    float h = fbm(q) * 3.2;
    h += pow(fbm(q*2.3 + 4.0), 2.0) * 1.6;
    return h - 1.6;
  }`

export function horizon(opts: { word?: string; dark?: boolean } = {}): Direction {
  const scene = new THREE.Scene()
  const camera = new THREE.PerspectiveCamera(38, 16 / 9, 0.1, 400)
  scene.fog = new THREE.FogExp2(0x061633, 0.022)

  // sky: deep navy above, luminous azure-cyan band at the horizon, a soft dawn bloom behind it
  const sky = new THREE.Mesh(new THREE.SphereGeometry(180, 48, 24), new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false, fog: false, uniforms: { uT: { value: 0 } },
    vertexShader: 'varying vec3 vP; void main(){ vP = normalize(position); gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.); }',
    fragmentShader: `${NOISE} uniform float uT; varying vec3 vP;
      void main(){
        float y = vP.y;
        vec3 zen = vec3(0.001, 0.004, 0.014), mid = vec3(0.004, 0.02, 0.07), hor = vec3(0.03, 0.28, 0.8);
        vec3 c = mix(mid, zen, smoothstep(0.0, 0.2, y));
        c = mix(hor, c, smoothstep(-0.01, 0.06, y));
        float sunx = atan(vP.x, -vP.z);
        float sun = exp(-pow(sunx*2.2, 2.0)) * exp(-pow(y*14.0, 2.0));
        c += vec3(0.5, 0.85, 1.0) * sun * 0.6;
        c += vec3(0.0, 0.2, 0.7) * exp(-pow(sunx*0.9, 2.0)) * exp(-pow(y*7.0, 2.0)) * 0.3;
        float cl = fbm(vec2(sunx*3.0 + uT*0.01, y*18.0));
        c += vec3(0.03, 0.07, 0.2) * smoothstep(0.55, 0.85, cl) * smoothstep(0.25, 0.04, y) * smoothstep(-0.02, 0.03, y);
        c += vec3(0.25, 0.2, 0.6) * 0.12 * smoothstep(0.6, 0.0, y) * smoothstep(0.5, 0.95, fbm(vec2(sunx*2.0, y*5.0) + 7.0));
        gl_FragColor = vec4(c, 1.0);
      }` }))
  scene.add(sky)

  // dot-matrix terrain, displaced in the vertex shader
  const geo = new THREE.PlaneGeometry(160, 160, 340, 340)
  geo.rotateX(-Math.PI / 2)
  const tmat = new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, uniforms: { uT: { value: 0 }, uMap: { value: glowTexture() } },
    vertexShader: `${TERRAIN} uniform float uT; varying float vH; varying float vD;
      void main(){
        vec3 p = position; float h = terrain(p.xz, uT); p.y = h;
        vec4 mv = modelViewMatrix*vec4(p,1.0); vD = -mv.z; vH = h;
        gl_PointSize = clamp(150.0 / vD, 0.8, 6.0);
        gl_Position = projectionMatrix*mv;
      }`,
    fragmentShader: `uniform sampler2D uMap; varying float vH; varying float vD;
      void main(){
        float m = texture2D(uMap, gl_PointCoord).r;
        vec3 low = vec3(0.02, 0.12, 0.38), high = vec3(0.0, 0.85, 1.0), peak = vec3(0.8, 0.93, 1.0);
        float k = smoothstep(-1.4, 2.2, vH);
        vec3 c = mix(low, high, k); c = mix(c, peak, smoothstep(1.6, 2.6, vH));
        float fade = exp(-vD*0.022) * smoothstep(1.0, 4.0, vD);
        gl_FragColor = vec4(c * m * fade * (0.3 + k*0.8), m * fade);
      }`,
  })
  const terrainPts = new THREE.Points(geo, tmat); terrainPts.frustumCulled = false
  scene.add(terrainPts)
  // faint contour sheet under the dots for body
  const sheet = new THREE.Mesh(new THREE.PlaneGeometry(160, 160, 220, 220).rotateX(-Math.PI / 2), new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, uniforms: { uT: { value: 0 } },
    vertexShader: `${TERRAIN} uniform float uT; varying float vH; varying float vD;
      void main(){ vec3 p = position; float h = terrain(p.xz, uT); p.y = h - 0.02; vH = h; vec4 mv = modelViewMatrix*vec4(p,1.0); vD = -mv.z; gl_Position = projectionMatrix*mv; }`,
    fragmentShader: `varying float vH; varying float vD;
      void main(){ float band = abs(fract(vH*2.2) - 0.5); float line = smoothstep(0.06, 0.0, band);
        float fade = exp(-vD*0.025); gl_FragColor = vec4(vec3(0.0, 0.45, 1.0)*line*0.35*fade + vec3(0.001,0.004,0.014), 0.97); }`,
  }))
  sheet.renderOrder = -1
  if (opts.word) (sheet.material as THREE.ShaderMaterial).depthWrite = true
  scene.add(sheet)

  // light rivers (lineage) and product beams
  const tex = glowTexture()
  const beams: { m: THREE.Mesh; crit: boolean; x: number; z: number }[] = []
  const positions: [number, number, boolean][] = [[-14, -26, false], [-6, -38, false], [3, -30, true], [10, -45, false], [18, -34, false], [-20, -52, false], [6, -62, false], [-2, -20, false], [14, -24, false], [-11, -70, false], [24, -60, false]]
  for (const [x, z, crit] of positions) {
    const h = 16
    const g = new THREE.PlaneGeometry(0.55, h, 1, 1)
    const m = new THREE.Mesh(g, new THREE.ShaderMaterial({
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide, fog: false,
      uniforms: { uC: { value: new THREE.Color(crit ? 0xff4d61 : 0x9fe6ff) }, uT: { value: 0 }, uCrit: { value: crit ? 1 : 0 } },
      vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.); }',
      fragmentShader: `uniform vec3 uC; uniform float uT, uCrit; varying vec2 vUv;
        void main(){ float core = exp(-pow((vUv.x-0.5)*9.0, 2.0)); float up = pow(1.0 - vUv.y, 1.6);
          float flick = uCrit > 0.5 ? 0.75 + 0.25*sin(uT*5.0) : 1.0;
          gl_FragColor = vec4(uC * core * up * 3.0 * flick, core*up); }`,
    }))
    m.position.set(x, h / 2 - 0.4, z); m.renderOrder = 5
    scene.add(m)
    const base = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, color: crit ? 0xff4d61 : 0x9fe6ff, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, fog: false }))
    base.scale.setScalar(crit ? 2.6 : 1.6); base.position.set(x, 0.0, z); base.renderOrder = 5; scene.add(base)
    beams.push({ m, crit, x, z })
  }

  // KAGE-style layered wordmark: a giant word standing IN the landscape, its feet hidden behind the hills
  let word: THREE.Mesh | null = null
  if (opts.word) {
    const c = document.createElement('canvas'); c.width = 4096; c.height = 900
    const g = c.getContext('2d')!
    g.font = "560 760px 'Geist Variable', sans-serif"; g.textAlign = 'center'; g.textBaseline = 'alphabetic'
    ;(g as unknown as { letterSpacing: string }).letterSpacing = '40px'
    const grd = g.createLinearGradient(0, 80, 0, 820)
    if (opts.dark) { grd.addColorStop(0, '#0d2550'); grd.addColorStop(0.5, '#061633'); grd.addColorStop(1, '#030B1D') } else { grd.addColorStop(0, '#dbe9f7'); grd.addColorStop(0.7, '#9fbfdc'); grd.addColorStop(1, '#4f86c0') }
    g.fillStyle = grd; g.fillText(opts.word, 2048, 800)
    if (opts.dark) { g.globalCompositeOperation = 'source-atop'; const rim = g.createLinearGradient(0, 40, 0, 200); rim.addColorStop(0, 'rgba(120,200,255,.55)'); rim.addColorStop(1, 'rgba(120,200,255,0)'); g.fillStyle = rim; g.fillRect(0, 0, 4096, 220) }
    const tx = new THREE.CanvasTexture(c); tx.colorSpace = THREE.SRGBColorSpace; tx.anisotropy = 8
    word = new THREE.Mesh(new THREE.PlaneGeometry(46, 46 * 900 / 4096), new THREE.MeshBasicMaterial({ map: tx, transparent: true, fog: false, toneMapped: true, color: opts.dark ? 0xffffff : 0x8a99a8, opacity: opts.dark ? 1 : 0.9, depthWrite: false }))
    word.position.set(1.5, 3.7, -40); word.renderOrder = 1
    scene.add(word)
  }

  return {
    scene, camera, bloom: [0.5, 0.45, 0.55],
    grade: { vignette: 1.05, grain: 0.04, lift: [0.005, 0.014, 0.04], tint: [0.95, 1.0, 1.07], contrast: 1.07 },
    update: (t, px, py) => {
      ;(sky.material as THREE.ShaderMaterial).uniforms.uT.value = t
      tmat.uniforms.uT.value = t
      ;(sheet.material as THREE.ShaderMaterial).uniforms.uT.value = t
      for (const b of beams) { (b.m.material as THREE.ShaderMaterial).uniforms.uT.value = t; b.m.lookAt(camera.position.x, b.m.position.y, camera.position.z) }
      camera.position.set(Math.sin(t * 0.1) * 1.2 + px * 1.2, 3.1 + Math.sin(t * 0.3) * 0.12 + py * 0.5, 8 - t * 0.35)
      camera.lookAt(px * 2, 1.0, -60 - t * 0.35)
      if (word) { word.position.z = -40 - t * 0.35 * 0.6; word.position.x = 1.5; word.lookAt(camera.position.x * 0.3, word.position.y, camera.position.z) }
    },
  }
}
