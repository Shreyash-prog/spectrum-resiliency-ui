// Small pure helpers for the Kiro card (kept apart so they are unit-tested without rendering).
export type KiroModel = { id: string; label: string; credit_multiplier?: number | null; context?: number | null; verified?: boolean }

/** "Claude Sonnet 4.5 · 1.3x credits", or "Auto · Spectrum picks per question" for Auto. */
export function modelOptionLabel(m: KiroModel, auto = 'auto'): string {
  if (m.id === auto) return 'Auto · Spectrum picks per question'
  const mult = typeof m.credit_multiplier === 'number' ? ` · ${m.credit_multiplier}x credits` : ''
  return `${m.label || m.id}${mult}${m.verified === false ? ' (unverified)' : ''}`
}

/** What Kiro reported for a run, in Kiro's own unit. Never dollars; 'not reported' when Kiro said nothing. */
export function usageLabel(u?: { usage_unit?: string; usage_amount?: number | null; usage_reported?: boolean } | null): string {
  if (!u) return ''
  if (!u.usage_reported || u.usage_amount == null) return 'Kiro usage not reported'
  const n = u.usage_amount
  return `${n < 1 ? n.toFixed(2) : n.toFixed(1)} ${u.usage_unit || 'credits'}`
}

/** The routing table as sentences for the tooltip: "lookup, followup -> Fast and light". */
export function routingLines(t: { intent_tier: Record<string, string>; tiers: Record<string, { label?: string }> }): string[] {
  const by: Record<string, string[]> = {}
  for (const [intent, tier] of Object.entries(t.intent_tier || {})) (by[tier] ||= []).push(intent)
  return Object.entries(by).map(([tier, intents]) => `${intents.join(', ')} → ${t.tiers?.[tier]?.label || tier}`)
}
