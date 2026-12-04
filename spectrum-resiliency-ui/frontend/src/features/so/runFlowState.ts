// The Run flow's state, as pure functions: which stage of an answer is done, running, waiting or failed, and what the corner chip says.
// A run that crashed used to leave the chip spinning on a stale count ("RUN FLOW 17/66"): on ANY terminal event (done, error, cancelled, end) nothing
// is "running" any more, steps without a result are closed as interrupted, and the chip shows the final count with Done, Failed or Stopped.

export type FlowStep = { id: string; name: string; purpose: string; ok?: boolean; ms?: number; error?: string; interrupted?: boolean; query?: { query_id: string; row_count: number } | null }
export type FlowTurn = { question?: string; plan?: { steps: string[]; intent?: string }; tools: FlowStep[]; text: string; streaming?: boolean; error?: string; cancelled?: boolean; failed?: boolean
  answer?: { facts: unknown[]; provenance: unknown[]; engine?: { used: string; cost_usd?: number; model?: string; ended?: string; estimated?: boolean; tokens?: Record<string, number | null | undefined> } } | null; elapsed?: number }
export type NodeState = 'done' | 'active' | 'wait' | 'fail'
export type FNode = { key: string; title: string; sub: string; tip: string; state: NodeState; meta?: string }

export const INTERRUPTED = 'Interrupted: the run ended before this step finished'

// keyed by the real MCP tool names (app/copilot/mcp_server.py), so a chip reads as a task and never as a raw tool name
export const AGENT: Record<string, [string, string]> = {
  product_status: ['Status engine', 'Judges the product against its SLO'], portfolio_status: ['Status engine', 'Judges every product against its SLO'], load_history: ['Load audit', 'Reads recent runs'],
  run_query: ['SQL guard → warehouse', 'Checks, then runs read-only'], extract: ['Dataset extract', 'Stores the full result of a guarded query'], analyze: ['Local analysis', 'Pivots, shares and joins over stored datasets'],
  jira_search: ['Jira reader', 'Searches with your token, read-only'], jira_issue: ['Jira reader', 'Reads one issue, read-only'], jira_extract: ['Jira reader', 'Reads many issues, read-only'], jira_deep_dive: ['Jira reader', 'Reads an issue with its links and comments'], jira_projects: ['Jira reader', 'Lists the projects you can see'],
  upstream_feed: ['File watcher', 'Upstream files and done markers'], dq_breakdown: ['DQ inspector', 'Reject codes and counts'], reject_samples: ['DQ inspector', 'Samples of rejected rows'],
  export_delivery: ['Delivery checker', 'Parts, done file, row counts'], downstream_impact: ['Lineage', 'What depends on this'], source_system_split: ['Source split', 'Rows by source system'],
  find_tables: ['Catalog search', 'Finds tables by name and meaning'], describe_table: ['Catalog', 'Columns, types and comments'], search_columns: ['Catalog search', 'Finds columns'], sample_values: ['Profiler', 'Sample values of a column'], profile_table: ['Profiler', 'Counts, nulls and ranges'],
  detect_anomalies: ['Anomaly check', 'Unusual days and volumes'], rate_anomalies: ['Anomaly check', 'Unusual rates'], category_shift: ['Anomaly check', 'Shifts between categories'], open_incidents: ['Incidents', 'Open incidents'], pipelines: ['Pipelines', 'Pipelines and their owners'], target_rows: ['Target counts', 'Rows loaded into the target'],
  load_chart: ['Chart', 'Draws from a stored dataset'], render_chart: ['Chart', 'Draws a chart'], write_report: ['Report writer', 'Builds the report file'], executive_report: ['Report writer', 'Builds the executive summary'], critique: ['Self-check', 'Checks the draft against the evidence'],
  create_file: ['File writer', 'Builds the file'], file_info: ['File check', 'Reads a built file back'],
  convert_sql: ['SQL converter', 'Translates between dialects and lists what it could not'], validate_generated_sql: ['SQL checker', 'Parses generated SQL for its platform'], platform_template: ['Platform scaffold', 'The layout for the target platform'],
  etl_lineage: ['ETL lineage', 'Upstream and downstream from the ETL repository'], etl_readers: ['ETL lineage', 'What reads this table'], etl_writers: ['ETL lineage', 'What loads this table'],
  etl_workflow: ['ETL lineage', 'Sources and targets of a workflow'], lineage_notes: ['Lineage notes', 'Your saved lineage notes'],
  requirement_extract: ['Requirement reader', 'Pulls mapping rules out of a document'], deliver_project: ['Project builder', 'Zips the generated code'], update_requirement_document: ['Document editor', 'Writes a new copy with your changes'],
}

const fmtTokens = (n: number) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)}B` : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(n >= 1e4 ? 0 : 1)}k` : String(Math.round(n || 0)))

/** True when the run ended badly: an error event, a `stopped` event from the engine, or an engine that reports it ended in an error. */
export function runFailed(turn: FlowTurn): boolean {
  return !!(turn.error || turn.failed || turn.answer?.engine?.ended === 'error')
}

export function flowNodes(turn: FlowTurn): FNode[] {
  const running = !!turn.streaming
  const failed = runFailed(turn)
  const bad = failed || !!turn.cancelled
  const stage = turn.answer ? 6 : turn.text ? 5 : turn.tools.length ? 4 : turn.plan ? 3 : 2
  const st = (n: number): NodeState => {
    if (bad && !running && turn.answer) return n === 5 ? 'fail' : 'done'            // the engine stopped, but what it found was kept and answered
    if (bad && n >= stage) return 'fail'
    return n < stage || (!running && n <= stage) ? 'done' : n === stage ? 'active' : 'wait'
  }
  const engine = turn.answer?.engine
  const cites = (turn.answer?.provenance || []).length
  const tokens = Object.values(engine?.tokens || {}).reduce<number>((n, x) => n + (x || 0), 0)
  return [
    { key: 'you', title: 'You', sub: turn.question || 'Your question', tip: 'Your question, with the database and memory setting you chose.', state: 'done' },
    { key: 'intake', title: 'Intake', sub: turn.plan?.intent || (st(2) === 'done' ? 'Understood' : 'Understanding'), tip: 'Works out what is being asked and what should come back.', state: st(2) },
    { key: 'plan', title: 'Planner', sub: turn.plan ? `${turn.plan.steps.length} steps` : st(3) === 'done' ? 'Planned' : 'Choosing a playbook', tip: turn.plan ? turn.plan.steps.join(' → ') : 'Picks the playbook and the read-only tools to use.', state: st(3) },
    ...turn.tools.map((t): FNode => {
      const [title, sub] = AGENT[t.name] || [t.name.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase()), t.purpose]
      const open = t.ok === undefined
      const cut = t.interrupted || (open && !running)                              // no result and the run is over: interrupted, never "running"
      return { key: t.id, title, sub: cut ? 'Interrupted' : t.ok === false ? 'Refused' : sub, tip: `${t.purpose}${t.error ? ` · ${t.error}` : cut ? ` · ${INTERRUPTED}` : ''}`,
        state: cut || t.ok === false ? 'fail' : t.ok ? 'done' : 'active', meta: t.query ? `${t.query.query_id} · ${t.ms ?? '…'} ms` : t.ms != null ? `${t.ms} ms` : undefined }
    }),
    { key: 'engine', title: engine?.used === 'claude' ? 'Claude' : engine?.used === 'kiro' ? 'Kiro' : engine?.used === 'reused' ? 'Reused' : 'Evidence engine',
      sub: engine ? (engine.used === 'claude' ? (tokens || !engine.estimated ? `${fmtTokens(tokens)} tokens` : 'usage estimated') : engine.used === 'kiro' ? 'Kiro credits' : '0 tokens') : failed ? 'Stopped' : 'Writes the answer',
      tip: engine?.used === 'kiro' ? 'Writes the answer from the evidence. Kiro is used where it adds something; your own Kiro credits pay.' : 'Writes the answer from the evidence. Claude is used only where it adds something, within your monthly cap.', state: st(5) },
    { key: 'answer', title: 'Answer', sub: turn.answer ? `${(turn.answer.facts ?? []).length} facts · ${cites} cited` : bad ? 'Stopped' : 'Cited answer', tip: 'Every number links to the read-only query that produced it.', state: st(6), meta: turn.elapsed != null ? `${turn.elapsed}s` : undefined },
  ]
}

export type FlowStatus = { state: 'running' | 'done' | 'failed' | 'stopped'; label: string; count: string; done: number; total: number; pct: number; live: boolean; currentKey: string; currentIndex: number }

/** What the corner chip shows. While running: the step in progress and its position. After ANY end: the final count of finished steps and Done, Failed
 *  or Stopped; never a spinner, never a stale position. */
export function flowStatus(turn: FlowTurn, nodes: FNode[] = flowNodes(turn)): FlowStatus {
  const total = nodes.length
  const done = nodes.filter((n) => n.state === 'done').length
  const current = nodes.find((n) => n.state === 'active' || n.state === 'fail') || nodes[total - 1]
  const idx = nodes.indexOf(current) + 1
  const live = !!turn.streaming
  if (live) return { state: 'running', label: current.title, count: `${idx}/${total}`, done, total, pct: done / total, live, currentKey: current.key, currentIndex: idx }
  const state = turn.cancelled ? 'stopped' : runFailed(turn) ? 'failed' : 'done'
  return { state, label: state === 'failed' ? 'Failed' : state === 'stopped' ? 'Stopped' : 'Done', count: `${done}/${total}`, done, total, pct: done / total, live: false, currentKey: current.key, currentIndex: idx }
}

/** Steps that never got a result are closed when the run ends, so nothing shows as running after it. Steps with a result are left exactly as they are. */
export function closeOpenSteps<T extends { ok?: boolean; error?: string }>(tools: T[]): T[] {
  return tools.some((s) => s.ok === undefined) ? tools.map((s) => (s.ok === undefined ? { ...s, ok: false, interrupted: true, error: s.error || INTERRUPTED } : s)) : tools
}

/** Who made a file card: the agent built it with a tool, or the page made it from the answer (the automatic export). */
export function fileCardNote(f: { format?: string; origin?: string }): string {
  return `${String(f.format || 'file').toUpperCase()} · ${f.origin === 'export' ? 'made from this answer' : 'built by the agent'} · Kept for 2 days, then deleted. Download it before then.`
}
