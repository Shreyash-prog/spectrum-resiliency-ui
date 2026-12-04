// Direction A - SIGNAL AURORA: a river of data. ~120k particles flow left to right along braided strands;
// data products are brighter knots in the current; a failing product is a knot where the flow thins and
// turns red. Depth of field is faked in the point shader (far = bigger, softer, dimmer).
import * as THREE from 'three'
import { type Direction, glowTexture, NOISE } from './common'

const STREAM = `
  vec3 streamPos(float u, float lane, float ph, float t){
    float x = mix(-17.0, 17.0, u);
    float yc = sin(u*3.7 + 0.4)*1.35 - 0.2 + sin(u*9.0 + t*0.15)*0.18;
    float zc = cos(u*2.6)*2.2 - 1.2;
    float width = 0.25 + 1.25*pow(sin(u*3.14159), 1.5);
    vec3 p = vec3(x, yc + lane*width*0.55, zc + lane*width*1.1);
    p.y += sin(x*0.85 + t*0.55 + ph*6.283)*0.22*width + sin(x*2.1 - t*0.8 + lane*5.0)*0.07;
    p.z += cos(x*0.6 - t*0.45 + ph*6.283)*0.35*width;
    return p;
  }`

export function aurora(): Direction {
  const scene = new THREE.Scene()
  const camera = new THREE.PerspectiveCamera(32, 16 / 9, 0.1, 200)

  // sky: deep navy with a soft azure bloom behind the stream and faint nebulous structure
  const sky = new THREE.Mesh(new THREE.PlaneGeometry(600, 300), new THREE.ShaderMaterial({
    depthWrite: false, uniforms: { uT: { value: 0 } },
    vertexShader: 'varying vec2 vUv; void main(){ gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.); vUv = gl_Position.xy/gl_Position.w*0.5+0.5; }',
    fragmentShader: `${NOISE} uniform float uT; varying vec2 vUv;
      void main(){
        vec2 p = vUv;
        vec3 top = vec3(0.002, 0.007, 0.022), mid = vec3(0.006, 0.02, 0.06);
        vec3 c = mix(mid, top, smoothstep(0.35, 0.95, p.y));
        float glow = exp(-pow((p.y-0.5)*3.2, 2.0)) * exp(-pow((p.x-0.62)*2.2, 2.0));
        c += vec3(0.0, 0.18, 0.6) * glow * 0.22;
        float n = fbm(p*vec2(6.0, 3.0) + vec2(uT*0.01, 0.0));
        c += vec3(0.02, 0.05, 0.14) * smoothstep(0.55, 0.9, n) * 0.5;
        c += vec3(0.12, 0.08, 0.36) * smoothstep(0.62, 0.95, fbm(p*4.0 + 3.0)) * 0.12 * (1.0 - p.y);
        gl_FragColor = vec4(c, 1.0);
      }` }))
  sky.position.z = -40
  scene.add(sky)

  // the stream
  const N = 120000
  const seed = new Float32Array(N * 4)
  for (let i = 0; i < N; i++) {
    const strand = Math.random() < 0.55
    const lanes = [-0.85, -0.4, 0.05, 0.45, 0.9]
    const lane = strand ? lanes[i % lanes.length] + (Math.random() - 0.5) * 0.025 : (Math.random() * 2 - 1) * Math.pow(Math.random(), 0.6)
    seed.set([Math.random(), lane, Math.random(), Math.random()], i * 4)
  }
  const g = new THREE.BufferGeometry()
  g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(N * 3), 3))
  g.setAttribute('seed', new THREE.BufferAttribute(seed, 4))
  const mat = new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    uniforms: { uT: { value: 0 }, uMap: { value: glowTexture() }, uCrit: { value: 0.47 } },
    vertexShader: `${STREAM} attribute vec4 seed; uniform float uT, uCrit; varying vec3 vC; varying float vA;
      void main(){
        float speed = 0.012 + seed.w*0.01;
        float u = fract(seed.x + uT*speed);
        vec3 p = streamPos(u, seed.y, seed.z, uT);
        vec4 mv = modelViewMatrix*vec4(p, 1.0);
        float depth = -mv.z;
        float focus = abs(depth - 10.0);
        gl_PointSize = min((1.1 + seed.w*1.5 + focus*0.12) * (28.0 / depth), 14.0);
        vec3 electric = vec3(0.0, 0.42, 1.0), cyan = vec3(0.0, 0.85, 1.0), ice = vec3(0.79, 0.91, 1.0), violet = vec3(0.4, 0.35, 0.96);
        vec3 c = mix(electric, cyan, smoothstep(0.15, 0.85, u));
        c = mix(c, violet, smoothstep(0.75, 1.0, abs(seed.y)) * 0.55);
        c = mix(c, ice, step(0.985, seed.w));
        // a failing product thins the flow downstream of it and tints it red
        float d = u - uCrit;
        float wound = smoothstep(0.0, 0.015, d) * (1.0 - smoothstep(0.015, 0.16, d));
        c = mix(c, vec3(1.0, 0.3, 0.38), wound * 0.85 * step(abs(seed.y), 0.55));
        float a = (0.16 + 0.55*pow(1.0 - abs(seed.y), 2.0)) * (1.0 - wound*0.55);
        a *= smoothstep(0.0, 0.06, u) * (1.0 - smoothstep(0.94, 1.0, u));
        a /= (1.0 + focus*0.25); a *= 0.75;
        vC = c; vA = a;
        gl_Position = projectionMatrix*mv;
      }`,
    fragmentShader: `uniform sampler2D uMap; varying vec3 vC; varying float vA;
      void main(){ float m = texture2D(uMap, gl_PointCoord).r; gl_FragColor = vec4(vC * m * vA * 1.6, m * vA); }`,
  })
  const pts = new THREE.Points(g, mat)
  pts.frustumCulled = false
  scene.add(pts)

  // product knots on the centre of the stream
  const knotU = [0.08, 0.15, 0.23, 0.31, 0.39, 0.47, 0.55, 0.62, 0.69, 0.76, 0.83, 0.9]
  const tex = glowTexture()
  const knots = knotU.map((u, i) => {
    const crit = i === 5, warn = i === 3
    const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, color: crit ? 0xff4d61 : warn ? 0xffb547 : 0xbfe8ff, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }))
    s.userData = { u, crit }
    scene.add(s)
    const core = new THREE.Mesh(new THREE.SphereGeometry(0.035, 12, 12), new THREE.MeshBasicMaterial({ color: crit ? 0xffd0d6 : 0xffffff }))
    s.userData.core = core; scene.add(core)
    return s
  })
  const center = (u: number, t: number) => {
    const x = -17 + 34 * u
    return new THREE.Vector3(x, Math.sin(u * 3.7 + 0.4) * 1.35 - 0.2 + Math.sin(u * 9 + t * 0.15) * 0.18, Math.cos(u * 2.6) * 2.2 - 1.2)
  }

  return {
    scene, camera, bloom: [0.55, 0.45, 0.3],
    grade: { vignette: 1.0, grain: 0.04, lift: [0.004, 0.012, 0.035], tint: [0.95, 1.0, 1.08], contrast: 1.08 },
    update: (t, px, py) => {
      ;(sky.material as THREE.ShaderMaterial).uniforms.uT.value = t
      mat.uniforms.uT.value = t
      for (const k of knots) {
        const v = center(k.userData.u, t)
        k.position.copy(v); (k.userData.core as THREE.Mesh).position.copy(v)
        k.scale.setScalar(k.userData.crit ? 0.9 + Math.sin(t * 3) * 0.25 : 0.55)
      }
      // slow dolly along the river with a little drift
      camera.position.set(-9 + t * 0.15 + px * 0.6, 1.9 + Math.sin(t * 0.2) * 0.15 + py * 0.3, 8.5)
      camera.lookAt(1.5 + t * 0.15, -0.3, -2.0)
    },
  }
}
