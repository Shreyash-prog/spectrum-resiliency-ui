// The workbook test builder's flow, kept apart from the screen: which of the four steps is current, how far the person got, and the short summary of each.
import type { StepId } from './s2tmLogic'

export const BUILDER_STEPS = ['Upload and scan', 'Check tables, links and dates', 'Generate tests with AI', 'Review and run'] as const

export type BuilderFacts = { scanned: boolean; scanning: boolean; tablesOk: boolean; checking: boolean; generating: boolean; tests: number }

/** `current` = the step the person is on; `furthest` = the last step they can go back and forth to. */
export function builderPosition(f: BuilderFacts): { current: StepId; furthest: StepId } {
  if (f.tests > 0) return { current: 3, furthest: 3 }
  if (f.generating) return { current: 2, furthest: 2 }
  if (f.scanned && f.tablesOk && !f.checking) return { current: 2, furthest: 2 }
  if (f.scanned) return { current: 1, furthest: 1 }
  return { current: 0, furthest: 0 }
}

/** Which step shows the live clock, if one is working. Claude's generation is the long one. */
export function builderRunning(f: BuilderFacts): StepId | undefined {
  return f.scanning ? 0 : f.generating ? 2 : f.scanned && f.checking ? 1 : undefined
}

/** A generation can take 10 to 30 minutes: it is only called slow after 35. The page has no heartbeat for it, so it never claims one. */
export const generationStall = (elapsedS: number): 'ok' | 'slow' => (elapsedS > 35 * 60 ? 'slow' : 'ok')

export function builderSummary(i: StepId, s: { file?: string; tables: number; inTest: number; removed: number; tests: number; withheld: number }): string {
  if (i === 0) return s.file ? `${s.file}` : ''
  if (i === 1) return s.tables ? `${s.inTest} of ${s.tables} tables in the test${s.removed ? `, ${s.removed} removed` : ''}` : ''
  if (i === 2) return s.tests ? `${s.tests} tests${s.withheld ? `, ${s.withheld} unverified` : ''}` : ''
  return ''
}
