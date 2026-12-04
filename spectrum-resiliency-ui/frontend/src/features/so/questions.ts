// The clarifying questions an agent asks (both engines send the same shape): 1 to 4 multiple-choice questions, each with options and an "Other" free-text answer.
// Pure rules here so they are testable: what is worth showing, whether the answers are complete, and the message that carries them back.
export type QOption = { key: string; text: string; recommended?: boolean }
export type Question = { id: string; question: string; why?: string; options: QOption[]; multi: boolean; allow_other: boolean }
export type QSet = { set_id?: string; source?: string; intro?: string; questions: Question[] }
export type Pick = { keys: string[]; other: string; useOther: boolean }
export type Picks = Record<string, Pick>
export const MAX_QUESTIONS = 4
const KEYS = 'ABCDEFGH'

/** Accepts the event payload as it arrives ({questions: [...]}, or the list itself). A question with no options is never shown: it cannot be answered by a click. */
export function cleanQuestions(raw: unknown): QSet | null {
  const o = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  const list = Array.isArray(raw) ? raw : Array.isArray(o.questions) ? (o.questions as unknown[]) : []
  const out: Question[] = []
  list.forEach((q, i) => {
    const r = (q && typeof q === 'object' ? q : {}) as Record<string, unknown>
    const text = String(r.question ?? r.text ?? '').replace(/\s+/g, ' ').trim()
    const opts = (Array.isArray(r.options) ? r.options : Array.isArray(r.choices) ? r.choices : [])
      .map((x, j): QOption | null => {
        const ox = (x && typeof x === 'object' ? x : { text: x }) as Record<string, unknown>
        const t = String(ox.text ?? ox.label ?? '').replace(/\s+/g, ' ').trim()
        return t ? { key: String(ox.key || KEYS[j] || j + 1), text: t.slice(0, 300), recommended: !!ox.recommended } : null
      }).filter((x): x is QOption => !!x).slice(0, 6)
    if (!text || opts.length < 1) return
    out.push({ id: String(r.id || `q${i + 1}`), question: text.slice(0, 600), why: r.why ? String(r.why).slice(0, 400) : undefined, options: opts, multi: !!r.multi, allow_other: r.allow_other !== false })
  })
  if (!out.length) return null
  return { set_id: o.set_id ? String(o.set_id) : undefined, source: o.source ? String(o.source) : undefined, intro: o.intro ? String(o.intro).slice(0, 600) : undefined, questions: out.slice(0, MAX_QUESTIONS) }
}

export const emptyPick = (): Pick => ({ keys: [], other: '', useOther: false })

/** Click an option: single-choice replaces, multi-choice toggles. Choosing a listed option turns Other off for a single-choice question. */
export function choose(p: Pick | undefined, q: Question, key: string): Pick {
  const cur = p || emptyPick()
  if (q.multi) return { ...cur, keys: cur.keys.includes(key) ? cur.keys.filter((k) => k !== key) : [...cur.keys, key] }
  return { ...cur, keys: [key], useOther: false }
}
export function chooseOther(p: Pick | undefined, q: Question): Pick {
  const cur = p || emptyPick()
  if (q.multi) return { ...cur, useOther: !cur.useOther }
  return { ...cur, keys: [], useOther: true }
}

export const isAnswered = (p: Pick | undefined) => !!p && (p.keys.length > 0 || (p.useOther && p.other.trim().length > 0))
export const allAnswered = (qs: Question[], picks: Picks) => qs.length > 0 && qs.every((q) => isAnswered(picks[q.id]))

/** The message that goes back as the person's next turn: each question with the answer, in plain words. */
export function answersMessage(qs: Question[], picks: Picks): string {
  const lines = qs.map((q, i) => {
    const p = picks[q.id] || emptyPick()
    const said = [...q.options.filter((o) => p.keys.includes(o.key)).map((o) => o.text), ...(p.useOther && p.other.trim() ? [p.other.trim().slice(0, 1000)] : [])]
    return `${i + 1}. ${q.question} ${said.length ? said.join('; ') : '(no preference: use your judgement)'}`
  })
  return 'My answers to your questions:\n' + lines.join('\n')
}
export const skipMessage = 'No preference on those questions: use your best judgement, and list the assumptions you made.'
