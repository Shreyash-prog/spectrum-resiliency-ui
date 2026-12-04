// Look-development bench: shared renderer, post-processing (bloom + cinematic grade) and deterministic time.
import * as THREE from 'three'
import { EffectComposer } from 'three/examples/jsm/postprocessing/EffectComposer.js'
import { RenderPass } from 'three/examples/jsm/postprocessing/RenderPass.js'
import { UnrealBloomPass } from 'three/examples/jsm/postprocessing/UnrealBloomPass.js'
import { ShaderPass } from 'three/examples/jsm/postprocessing/ShaderPass.js'
import { OutputPass } from 'three/examples/jsm/postprocessing/OutputPass.js'

export type Direction = { scene: THREE.Scene; camera: THREE.PerspectiveCamera; update: (t: number, px: number, py: number) => void; bloom: [number, number, number]; grade?: Partial<Grade> }
type Grade = { vignette: number; grain: number; lift: [number, number, number]; tint: [number, number, number]; contrast: number }

/** Final grade: lifted navy blacks, gentle contrast, vignette and fine film grain. */
const GradeShader = {
  uniforms: { tDiffuse: { value: null }, uTime: { value: 0 }, uVignette: { value: 0.9 }, uGrain: { value: 0.045 },
    uLift: { value: new THREE.Vector3(0.006, 0.016, 0.04) }, uTint: { value: new THREE.Vector3(0.96, 1.0, 1.06) }, uContrast: { value: 1.06 } },
  vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.); }',
  fragmentShader: `uniform sampler2D tDiffuse; uniform float uTime, uVignette, uGrain, uContrast; uniform vec3 uLift, uTint; varying vec2 vUv;
    float h(vec2 p){ return fract(sin(dot(p, vec2(12.9898,78.233)) + uTime*7.13) * 43758.5453); }
    void main(){
      vec3 c = texture2D(tDiffuse, vUv).rgb;
      c = (c - 0.5) * uContrast + 0.5;
      c = c * uTint + uLift;
      vec2 q = vUv - 0.5; q.x *= 1.15;
      c *= mix(1.0, smoothstep(0.85, 0.15, length(q)), uVignette * 0.75);
      c += (h(vUv * 1000.0) - 0.5) * uGrain;
      gl_FragColor = vec4(max(c, 0.0), 1.0);
    }`,
}

export function mount(host: HTMLElement, make: () => Direction, opts: { w: number; h: number }) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true })
  renderer.setPixelRatio(1)
  renderer.setSize(opts.w, opts.h)
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = 1.0
  renderer.outputColorSpace = THREE.SRGBColorSpace
  host.appendChild(renderer.domElement)
  ;(window as unknown as { __renderer: THREE.WebGLRenderer }).__renderer = renderer
  const d = make()
  ;(window as unknown as { __d: Direction }).__d = d
  d.camera.aspect = opts.w / opts.h
  d.camera.updateProjectionMatrix()
  const composer = new EffectComposer(renderer)
  composer.addPass(new RenderPass(d.scene, d.camera))
  const [s, r, th] = d.bloom
  const bs = Number(new URLSearchParams(location.search).get('bs') ?? 1)
  composer.addPass(new UnrealBloomPass(new THREE.Vector2(opts.w, opts.h), s * bs, r, th))
  const grade = new ShaderPass(GradeShader)
  if (d.grade?.vignette != null) grade.uniforms.uVignette.value = d.grade.vignette
  if (d.grade?.grain != null) grade.uniforms.uGrain.value = d.grade.grain
  if (d.grade?.contrast != null) grade.uniforms.uContrast.value = d.grade.contrast
  if (d.grade?.lift) grade.uniforms.uLift.value.set(...d.grade.lift)
  if (d.grade?.tint) grade.uniforms.uTint.value.set(...d.grade.tint)
  composer.addPass(grade)
  composer.addPass(new OutputPass())
  const renderAt = (t: number, px = 0, py = 0) => { d.update(t, px, py); grade.uniforms.uTime.value = t; composer.render() }
  return { renderAt }
}

/** GLSL value-noise fbm shared by directions. */
export const NOISE = `
  float hash(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123); }
  float noise(vec2 p){ vec2 i = floor(p), f = fract(p); vec2 u = f*f*(3.0-2.0*f);
    return mix(mix(hash(i), hash(i+vec2(1,0)), u.x), mix(hash(i+vec2(0,1)), hash(i+vec2(1,1)), u.x), u.y); }
  float fbm(vec2 p){ float v = 0.0, a = 0.5; for (int i = 0; i < 5; i++){ v += a*noise(p); p = p*2.03 + vec2(1.7, 9.2); a *= 0.5; } return v; }
`

export function glowTexture(): THREE.Texture {
  const c = document.createElement('canvas'); c.width = c.height = 128
  const g = c.getContext('2d')!
  const r = g.createRadialGradient(64, 64, 0, 64, 64, 64)
  r.addColorStop(0, 'rgba(255,255,255,1)'); r.addColorStop(0.25, 'rgba(255,255,255,.55)'); r.addColorStop(0.6, 'rgba(255,255,255,.08)'); r.addColorStop(1, 'rgba(255,255,255,0)')
  g.fillStyle = r; g.fillRect(0, 0, 128, 128)
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace
  return t
}
