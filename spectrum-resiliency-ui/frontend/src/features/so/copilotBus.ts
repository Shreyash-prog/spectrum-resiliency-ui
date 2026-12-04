// Tiny event bus so any page can open the one Copilot drawer with a question and page context.
export type CopilotContext = { page?: string; product_id?: string; product_name?: string; target?: string; domain?: string; status?: string; reasons?: string[]; facts?: string[]; incident_id?: string; business_dt?: string; filters?: Record<string, unknown> }
export type CopilotOpen = { question?: string; context?: CopilotContext; autoSend?: boolean }

export function openCopilot(o: CopilotOpen = {}) {
  window.dispatchEvent(new CustomEvent<CopilotOpen>('so-copilot', { detail: { autoSend: !!o.question, ...o } }))
}

/** The figures a status page already shows, as short facts for the agent, so "Ask why" answers about THIS page instead of generically. */
export function statusFacts(d: { slo: { due: number; met: number; pct: number | null }; counts: Record<string, number>; incidents: { open: number; sev1: number; unacknowledged: number } }): string[] {
  const out: string[] = []
  out.push(d.slo.pct != null ? `SLO today: ${d.slo.met} of ${d.slo.due} due products on time with data (${d.slo.pct}%)` : 'SLO today: nothing is due yet')
  const c = Object.entries(d.counts || {}).filter(([, n]) => n > 0).map(([k, n]) => `${n} ${k.toLowerCase()}`)
  if (c.length) out.push(`Products by status: ${c.join(', ')}`)
  out.push(`Open incidents: ${d.incidents.open} (${d.incidents.sev1} SEV1, ${d.incidents.unacknowledged} not acknowledged)`)
  return out
}
