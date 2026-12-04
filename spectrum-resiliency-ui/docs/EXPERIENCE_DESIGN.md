# Cinematic resiliency experience (v1.2)

What was built for the "Spectrum Cinematic Resiliency Experience" brief, why, and how it was verified.

## Research and stack decision

| Question | Finding | Decision |
|---|---|---|
| GSAP licensing | Free for commercial use since April 2025 under Webflow's "Standard No Charge" license; restricted only for products that charge end users or compete as no-code animation builders ([Webflow announcement](https://webflow.com/blog/gsap-becomes-free), [license text](https://gsap.com/community/standard-license/)) | **GSAP 3.15.0** (April 2026) for scene timelines and ScrollTrigger. Fine for an internal tool; recorded for Legal. |
| React Three Fiber vs plain three.js | R3F adds React reconciliation and roughly 570 KB in one measured comparison, with no rendering speed gain ([comparison](https://svilenkovic.com/3d/three-js-vs-react-three-fiber)) | **Plain three.js 0.186.1** behind a small imperative `World` class, driven from React. The scene is long-lived and stateful, so an imperative controller fits better than declarative re-renders. |
| Persistent canvas across routes | Codrops tutorials keep one WebGL scene alive across page transitions and coordinate it with a GSAP timeline ([Codrops](https://tympanus.net/codrops/creative-hub/)) | One `World` mounted in `WorldProvider` above the router; route → preset; never recreated on navigation. |
| Post-processing | `pmndrs/postprocessing` is excellent but would be a second effect stack | three's own `UnrealBloomPass` / `OutputPass` (same package, no new dependency). |
| Sound | Howler.js is a good loader, but there are no audio assets to load | **Web Audio API synthesis**: no files, no licensing, tiny. |
| Charts | ECharts considered (DAA vendors it) | Kept **Recharts** (already in the app) for precise 2D charts; 3D is used only for the identity sculpture, not for data that needs reading. |
| State | Zustand considered | Not needed: React Query holds server state; the world is one context. |

## Visual identity

The brief's palette, tuned for contrast:

- **Navy foundation:** `#030B1D` canvas, `#07152E` midnight panels.
- **Light:** `#007BFF` / `#168BFF` / `#00D9FF`.
- **Type:** `#C9E9FF` / `#F4F8FF`.
- **Atmosphere:** violet `#6558F5`, used sparingly.

Status colors (red, amber, green) are kept for **status only**, never as decoration. Panels are dark glass (blurred, translucent, with one soft inner highlight), so the world stays visible behind them without competing with tables.

## The sculpture (`frontend/src/features/experience/world/World.ts`)

The sculpture is five independent layers, each with its own parallax depth, rotation speed and light response:

1. Far dust and two nebula washes, moving slowly.
2. A ring of your **real data products**, with lineage as fiber-optic arcs and **data streams moving along them**. Failing products glow red, pulse, and send slower red streams.
3. Orbiting **glass analytical planes**, each drawn with its own grid, sparkline and bars.
4. The **intelligence core**: a Fresnel shell, a rotating wire icosahedron, an inner light, a halo and orbital rings.
5. Near particles, which react most strongly to the pointer.

The pointer is damped (exponential smoothing), so motion never jumps. Touch input gets a stable composition.

## One continuous world

A single state object (camera, look target, field of view, sculpture position and scale, dim, core glow, ring scale, plane spread and opacity, bloom, speed, key-light color) is tweened by GSAP between presets. Every tween is interruptible: a new section overwrites the running one.

| Section | Preset |
|---|---|
| Sign-in | Sculpture left of center, bright; glass card on the right |
| Horizon | Sculpture right, close; ScrollTrigger dollies to `horizonDeep` as you scroll into the chapters |
| Products, incidents, DQ, volumes | `monitor`: far, dimmed, planes almost hidden, frame rate capped |
| Exception flow, exports, lineage, reliability map | `network`: the ring opens up |
| Configuration (BUILD) | `build`: almost still and far back |
| Analyst | Core forward, violet light |
| Govern | Quiet, lower right |

Pages in the same group share a preset, so moving between frequently used operational pages never moves the camera.

## Sign-in sequence (`features/auth/AuthPages.tsx`)

1. A navy veil lifts.
2. The world fades up, the particles wake, the core lights, and the camera approaches (`World.intro()`).
3. The copy enters.
4. The glass card rises in depth (z, rotateX and blur all resolve).
5. The fields enter one after another.

The button reflects the real authentication state (Verifying → Signed in → opening Horizon). On success the core pulses and the card recedes, then the existing login flow navigates. On error the card gives a small shake and the error sound plays. Nothing is simulated.

## Sound (`features/experience/sound.ts`)

The cues are hover tick, click, navigation, success, warning, error and scene transition, all synthesized and run through a compressor so they share one loudness.

- **Off by default.** The audio context is created only after the person turns sound on (a user gesture), and the choice persists.
- **Hover sounds** are throttled and only on primary buttons and navigation.
- **No background audio.**
- **Outcomes have sound:** toasts for success, warning and error play their matching cue.

## Microinteractions (`features/experience/interactions.ts`, `index.css`)

- **Magnetic primary and secondary buttons** (at most 4 px), measured against the button's *resting* position so they settle instead of chasing the pointer.
- A pointer-following highlight, press depth, and a spring-animated active indicator in the navigation.
- Motion tokens: 140 / 240 / 420 / 1000 ms.

Reduced motion removes all of it.

## Module experiences (`features/experience/modules/`)

| Module | Metaphor | Data |
|---|---|---|
| Exception flow | Data flowing through lineage; an exception breaks the flow at its product (X on the line, pulsing ring) | Status engine, today's rejects, DQ spike; the investigation panel shows runs, error codes, reject samples, upstream files, incidents, EH config link and "Ask why". An exact table of the same records sits below the picture. |
| File exports | Source table → path → bucket; parts land as they arrive; the done file closes the path; only in-flight transfers animate | Delivery parts, header-excluded rows vs source, throughput derived from file timestamps, failures |
| Volume trending | Precise 2D chart | The DAA anomaly engine's per-day expected band and anomalies (new endpoint `/so/products/{id}/anomalies`), previous-period overlay, threshold, zoom brush, day drill-down |
| Reliability map | Dependency graph with failure path and blast radius | Risk by **stated rule**, shown in the panel, not a model score |

## Performance and resilience

- **Adaptive quality:** device pixel ratio, bloom and near particles step down as measured frame time rises; frame caps apply when the sculpture is dimmed.
- **Software renderers:** detected (SwiftShader, llvmpipe) and started at half resolution, 12 fps, without full-screen glow sprites. In this container, page frame rate went from 2 fps to 17 fps (22 fps with 3D off, the container's ceiling).
- **Hidden tabs** stop rendering; all GPU resources are disposed on teardown.
- **No WebGL:** a still navy backdrop, with the app fully usable (tested with WebGL disabled).
- **A user setting** in the account menu turns 3D effects off or on live.

## Verification

Journey: **43 of 43 checks pass**, including:

- the intro sequence, and the canvas persisting across navigation with presets following the section
- sound off by default, opt-in, and persisted
- each module on real data
- the no-WebGL fallback and reduced motion
- axe-clean module pages

Recording: `docs/spectrum-one-showcase.mp4` (131 s, one take). The video has no audio track, because Playwright cannot capture sound; turn sound on in the app to hear the cues.

## Honest limits

- **Frame rate here is CPU-bound.** Everything was measured with software rendering in a cloud container. On a laptop GPU, the scene runs at display rate at quality level 2 (bloom on).
- **Two names kept on purpose.** "Command Center" is not used: you asked earlier to avoid it, so the experience is **Horizon** and the assistant is the **Analyst**.
- **AI Data Tests** (Verity) keeps the Studio's own workspace inside the new design; it has not been re-visualized as a connected-components canvas yet.
