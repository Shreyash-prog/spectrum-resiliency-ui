// Direction B - GLASS INFRASTRUCTURE: an architectural sculpture. Stacked refracting glass slabs (the data
// platform's layers), fiber-optic light threading vertically through them with pulses travelling upward,
// data products as light pins set into the glass, a reflective dark floor. Studio-lit like a product shot.
import * as THREE from 'three'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { type Direction, glowTexture } from './common'

export function glass(renderer?: THREE.WebGLRenderer): Direction {
  const scene = new THREE.Scene()
  scene.background = new THREE.Color(0x030b1d)
  scene.fog = new THREE.Fog(0x030b1d, 14, 34)
  const camera = new THREE.PerspectiveCamera(30, 16 / 9, 0.1, 200)
  const r = renderer || (window as unknown as { __renderer?: THREE.WebGLRenderer }).__renderer
  if (r) {
    const pm = new THREE.PMREMGenerator(r)
    scene.environment = pm.fromScene(new RoomEnvironment(), 0.04).texture
    scene.environmentIntensity = 0.55
  }
  // lights: cool key from above-left, cyan rim from behind, faint violet fill
  const key = new THREE.SpotLight(0xcfe6ff, 260, 40, 0.5, 0.6, 1.6); key.position.set(-6, 11, 7); scene.add(key); scene.add(key.target)
  const rim = new THREE.PointLight(0x00d9ff, 90, 25, 1.6); rim.position.set(3, 3, -6); scene.add(rim)
  const fill = new THREE.PointLight(0x6558f5, 25, 30, 1.8); fill.position.set(6, 1, 6); scene.add(fill)

  // floor: dark, glossy, catching reflections of the light
  const floor = new THREE.Mesh(new THREE.CircleGeometry(30, 96), new THREE.MeshStandardMaterial({ color: 0x050d22, metalness: 0.9, roughness: 0.32 }))
  floor.rotation.x = -Math.PI / 2; floor.position.y = -2.2; scene.add(floor)
  const pool = new THREE.Mesh(new THREE.CircleGeometry(6, 64), new THREE.MeshBasicMaterial({ map: glowTexture(), color: 0x0a4fae, transparent: true, opacity: 0.55, depthWrite: false, blending: THREE.AdditiveBlending }))
  pool.rotation.x = -Math.PI / 2; pool.position.y = -2.19; scene.add(pool)

  const sculpture = new THREE.Group(); scene.add(sculpture)
  const slabs: THREE.Mesh[] = []
  const glassMat = new THREE.MeshPhysicalMaterial({ color: 0xd6ecff, transmission: 1, thickness: 0.5, roughness: 0.07, ior: 1.5, metalness: 0,
    attenuationColor: new THREE.Color(0x1478ff), attenuationDistance: 2.2, clearcoat: 1, clearcoatRoughness: 0.05, specularIntensity: 1, envMapIntensity: 1.4 })
  for (let i = 0; i < 6; i++) {
    const w = 3.6 - i * 0.18, d = 2.3 - i * 0.08
    const m = new THREE.Mesh(new THREE.BoxGeometry(w, 0.07, d, 1, 1, 1), glassMat)
    m.position.set(Math.sin(i * 1.3) * 0.25, -1.4 + i * 0.58, Math.cos(i * 0.9) * 0.18)
    m.rotation.y = i * 0.11 - 0.3
    const edges = new THREE.LineSegments(new THREE.EdgesGeometry(m.geometry), new THREE.LineBasicMaterial({ color: 0x8fdcff, transparent: true, opacity: 0.55 }))
    m.add(edges)
    m.userData.base = m.position.clone()
    sculpture.add(m); slabs.push(m)
  }

  // fiber-optic strands threading through the slabs, with pulses moving upward
  const fiberMat = (hue: THREE.Color, speed: number, phase: number) => new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, uniforms: { uT: { value: 0 }, uC: { value: hue }, uS: { value: speed }, uP: { value: phase } },
    vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.); }',
    fragmentShader: `uniform float uT, uS, uP; uniform vec3 uC; varying vec2 vUv;
      void main(){ float x = vUv.x; float pulse = pow(max(0.0, 1.0 - abs(fract(x*1.6 - uT*uS + uP) - 0.5)*7.0), 3.0);
        float base = 0.18 + 0.1*sin(x*30.0); gl_FragColor = vec4(uC * (base + pulse*2.4), 0.55 + pulse*0.45); }`,
  })
  const fibers: THREE.ShaderMaterial[] = []
  for (let i = 0; i < 11; i++) {
    const a = (i / 11) * Math.PI * 2, rr = 0.6 + (i % 3) * 0.45
    const pts = Array.from({ length: 7 }, (_, k) => new THREE.Vector3(Math.cos(a + k * 0.35) * rr * (1 + k * 0.04), -2.1 + k * 0.62, Math.sin(a + k * 0.35) * rr * 0.6))
    const crit = i === 4
    const fm = fiberMat(new THREE.Color(crit ? 0xff4d61 : i % 4 === 0 ? 0x00d9ff : 0x168bff), crit ? 0.25 : 0.4 + (i % 3) * 0.12, i * 0.21)
    const tube = new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 120, crit ? 0.016 : 0.011, 6), fm)
    sculpture.add(tube); fibers.push(fm)
  }

  // product pins set into the glass
  const tex = glowTexture()
  const pins: THREE.Sprite[] = []
  for (let i = 0; i < 12; i++) {
    const slab = slabs[i % slabs.length]
    const crit = i === 7, warn = i === 2
    const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, color: crit ? 0xff4d61 : warn ? 0xffb547 : 0x9fe6ff, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }))
    s.position.set((Math.random() - 0.5) * 2.6, slab.position.y + 0.06, (Math.random() - 0.5) * 1.5)
    s.scale.setScalar(crit ? 0.55 : 0.32); s.userData.crit = crit
    sculpture.add(s); pins.push(s)
  }
  // fine dust in the light
  const dust = new THREE.BufferGeometry()
  dust.setAttribute('position', new THREE.Float32BufferAttribute(Array.from({ length: 2400 }, () => [(Math.random() - 0.5) * 16, Math.random() * 7 - 2, (Math.random() - 0.5) * 10]).flat(), 3))
  scene.add(new THREE.Points(dust, new THREE.PointsMaterial({ size: 0.03, map: tex, color: 0x9fd6ff, transparent: true, opacity: 0.55, depthWrite: false, blending: THREE.AdditiveBlending })))

  return {
    scene, camera, bloom: [0.6, 0.6, 0.55],
    grade: { vignette: 1.1, grain: 0.035, lift: [0.006, 0.014, 0.032], tint: [0.96, 1.0, 1.06], contrast: 1.1 },
    update: (t, px, py) => {
      fibers.forEach((f) => { f.uniforms.uT.value = t })
      slabs.forEach((m, i) => { const b = m.userData.base as THREE.Vector3; m.position.y = b.y + Math.sin(t * 0.5 + i * 0.7) * 0.04; m.rotation.y = i * 0.11 - 0.3 + Math.sin(t * 0.15 + i) * 0.03 })
      pins.forEach((p) => { if (p.userData.crit) p.scale.setScalar(0.5 + Math.sin(t * 3) * 0.14) })
      sculpture.rotation.y = t * 0.06
      const a = 0.55 + t * 0.03 + px * 0.2
      camera.position.set(Math.sin(a) * 10.5 + 2.6, 1.6 + py * 0.4, Math.cos(a) * 10.5)
      camera.lookAt(0.2, 0.2, 0)
      key.target.position.set(0, 0, 0)
    },
  }
}
