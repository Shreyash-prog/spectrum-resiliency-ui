// The numbers behind the live progress panels (Profile table, Start the loop). Pure functions, so the rules are tested without a browser:
// an honest bar that fills by phase, a clock, a "last update" heartbeat that turns amber and red, "usually about N s" from past runs,
// and an announcement for screen readers that is never spoken more than once every 15 seconds.
export type Phase = { name: string; done: number; total: number; state: 'pending' | 'running' | 'done' }
export type Stall = 'ok' | 'slow' | 'stalled'

export const AMBER_S = 20
export const RED_S = 120
export const ANNOUNCE_EVERY_MS = 15_000

/** Weight of each profile phase in the bar. Column statistics is where the time goes, so it gets most of the bar. */
export const PROFILE_WEIGHTS: Record<string, number> = { 'Connecting': 1, 'Reading the column list': 1, 'Counting rows': 2, 'Sampling rows': 2, 'Computing column statistics': 8, 'Finishing': 1 }

/** 0..1. A phase counts as done/total while it runs, as 1 when it is done, as 0 when it has not started. Never goes backwards on a bad answer. */
export function fraction(phases: Phase[], weights: Record<string, number> = PROFILE_WEIGHTS): number {
  if (!phases.length) return 0
  let sum = 0, got = 0
  for (const p of phases) {
    const w = weights[p.name] ?? 1
    sum += w
    got += w * (p.state === 'done' ? 1 : p.state === 'running' && p.total > 0 ? Math.min(1, Math.max(0, p.done / p.total)) : 0)
  }
  return sum ? Math.min(1, got / sum) : 0
}

export const clock = (s: number) => `${Math.floor(Math.max(0, s) / 60)}:${String(Math.floor(Math.max(0, s) % 60)).padStart(2, '0')}`

export const stallOf = (idleS: number, redS = RED_S): Stall => (idleS >= redS ? 'stalled' : idleS >= AMBER_S ? 'slow' : 'ok')

/** "last update 12 s ago", "last update 2 min ago". */
export function heartbeat(idleS: number): string {
  const s = Math.max(0, Math.floor(idleS))
  return s < 2 ? 'updating now' : s < 90 ? `last update ${s} s ago` : `last update ${Math.floor(s / 60)} min ago`
}

/** Only after three runs the server sends expected_s (the median); say it plainly, and say when the run is already longer than usual. */
export function expectedText(expectedS: number | null | undefined, elapsedS: number): string | null {
  if (expectedS == null || !(expectedS > 0)) return null
  const e = Math.round(expectedS)
  const usual = e < 90 ? `${e} s` : `${Math.round(e / 60)} min`
  return elapsedS > expectedS * 1.5 ? `usually about ${usual}; this one is taking longer` : `usually about ${usual}`
}

/** The phase that is running (or the last one finished), as "Computing column statistics 8 of 14". */
export function currentPhase(phases: Phase[]): string {
  const run = phases.find((p) => p.state === 'running') || [...phases].reverse().find((p) => p.state === 'done') || phases[0]
  if (!run) return ''
  return run.total > 1 ? `${run.name} ${run.done} of ${run.total}` : run.name
}

/** Screen-reader text that changes at most once per ANNOUNCE_EVERY_MS: give it the newest text and the last one spoken. */
export function announce(next: string, last: { text: string; at: number }, now: number, force = false): { text: string; at: number } {
  if (next === last.text) return last
  if (!force && now - last.at < ANNOUNCE_EVERY_MS) return last
  return { text: next, at: now }
}

/** Where a person's running profile is remembered, so coming back to the page re-attaches to it. */
export const jobKey = (email: string) => `verity-profile-job:${(email || '').toLowerCase()}`
export type Remembered = { id: string; schema: string; table: string; connection: string }
export function remember(email: string, r: Remembered | null): void {
  try { if (r) sessionStorage.setItem(jobKey(email), JSON.stringify(r)); else sessionStorage.removeItem(jobKey(email)) } catch { /* private window */ }
}
export function recall(email: string): Remembered | null {
  try {
    const v = JSON.parse(sessionStorage.getItem(jobKey(email)) || 'null')
    return v && typeof v.id === 'string' ? v : null
  } catch { return null }
}

/** Sign-out forgets every remembered profile on this device. */
export function forgetAllProfiles(): void {
  try { Object.keys(sessionStorage).filter((k) => k.startsWith('verity-profile-job:')).forEach((k) => sessionStorage.removeItem(k)) } catch { /* private window */ }
}
