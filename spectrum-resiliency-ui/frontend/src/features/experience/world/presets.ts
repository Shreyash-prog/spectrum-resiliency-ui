// Camera, sculpture and lighting presets per section. One state object is tweened between them.
export type Preset = {
  camX: number; camY: number; camZ: number; lookX: number; lookY: number; fov: number
  sculX: number; sculY: number; sculZ: number; sculS: number
  dim: number        // overall presence of the sculpture (0 hidden .. 1 hero)
  coreGlow: number; coreS: number; ringS: number; spread: number; planes: number
  bloom: number; speed: number; light: number
}
export type PresetName = 'login' | 'horizon' | 'horizonDeep' | 'monitor' | 'network' | 'build' | 'analyst' | 'govern' | 'quiet'

const base: Preset = { camX: 0, camY: 0.2, camZ: 11, lookX: 0, lookY: 0, fov: 40, sculX: 0, sculY: 0, sculZ: 0, sculS: 1, dim: 1, coreGlow: 1, coreS: 1, ringS: 1, spread: 1, planes: 1, bloom: 0.95, speed: 1, light: 0x168bff }

export const PRESETS: Record<PresetName, Preset> = {
  // the sculpture sits left-of-centre; the glass sign-in card floats on the right
  login: { ...base, camZ: 11.5, sculX: -2.2, sculY: 0.4, bloom: 0.8, planes: 0.55 },
  // hero: sculpture right, close and bright; product nodes are the real portfolio
  horizon: { ...base, camZ: 10.6, sculX: 3.9, sculY: 0.2, sculS: 1.0, bloom: 0.78, planes: 0.5, spread: 0.85 },
  // scrolled into the chapters: the sculpture rises and recedes behind the content
  horizonDeep: { ...base, camZ: 15, camY: -1.5, lookY: 0.8, sculX: 4.2, sculY: 3.2, sculS: 0.8, dim: 0.42, bloom: 0.55, planes: 0.12, speed: 0.6 },
  // operational monitoring: quiet, upper right, dimmed so tables read cleanly
  monitor: { ...base, camZ: 16, sculX: 6.2, sculY: 2.6, sculS: 0.85, dim: 0.34, bloom: 0.45, planes: 0.08, speed: 0.45, light: 0x00d9ff },
  // dependency / reliability views: the network opens up, planes spread wide
  network: { ...base, camZ: 13.5, camY: 1.2, lookY: -0.3, sculX: 3.6, sculY: 0.6, ringS: 1.18, spread: 1.6, dim: 0.5, bloom: 0.6, planes: 0.1, speed: 0.6, light: 0x00d9ff },
  // configuration work: almost still, far back
  build: { ...base, camZ: 19, sculX: 7, sculY: 3.4, sculS: 0.7, dim: 0.22, bloom: 0.3, planes: 0.05, speed: 0.3, light: 0x007bff },
  // the Analyst: the core comes forward, a touch of teal atmosphere
  analyst: { ...base, camZ: 12.5, sculX: -3.8, sculY: 0.4, coreS: 1.25, dim: 0.55, bloom: 0.8, planes: 0.12, speed: 0.7, light: 0x0e9aa7 },
  govern: { ...base, camZ: 17, sculX: 6.4, sculY: -2.2, sculS: 0.8, dim: 0.28, bloom: 0.35, planes: 0.06, speed: 0.35, light: 0x168bff },
  quiet: { ...base, camZ: 17, sculX: 6.2, sculY: 2.4, sculS: 0.8, dim: 0.3, bloom: 0.4, planes: 0.06, speed: 0.4 },
}

/** Route -> preset. Pages in the same group share a preset, so moving between them does not move the camera. */
export function presetFor(path: string): PresetName {
  if (path.startsWith('/login') || path.startsWith('/signup') || path.startsWith('/forgot') || path.startsWith('/reset')) return 'login'
  if (path === '/' || path.startsWith('/horizon')) return 'horizon'
  if (/^\/(lineage|intelligence\/reliability|monitor\/exceptions|monitor\/exports)/.test(path)) return 'network'
  if (/^\/(products|incidents|dq|monitor|workspace|investigate)/.test(path)) return 'monitor'
  if (/^\/(configs|studio|ai)/.test(path)) return 'build'
  if (/^\/intelligence/.test(path)) return 'analyst'
  if (/^\/(govern|admin)/.test(path)) return 'govern'
  return 'quiet'
}
