// Words that are stored (audit categories, health component names, API paths) but must not be shown to people. The stored value is never changed:
// only what is drawn, and what an export of a table writes, goes through here.
const SHOWN: Record<string, string> = { copilot: 'Agent' }

/** 'copilot' -> 'Agent'; every other value is returned as it is. */
export function categoryLabel(c: string | null | undefined): string {
  const v = String(c ?? '')
  return SHOWN[v.toLowerCase()] ?? v
}

/** Any text about to be drawn: the whole word 'copilot' (any case) becomes 'agent' / 'Agent'. Paths such as /copilot/ and identifiers like copilot_x are left alone. */
export function scrubWords(text: string | null | undefined): string {
  return String(text ?? '').replace(/(?<![\w/.-])copilot(?![\w/-])/gi, (m) => (m[0] === 'C' ? 'Agent' : 'agent'))
}
