// Clarifying questions from the agent: one card per question with the options as buttons you click, an Other box for your own words, and one Submit.
// Both agents send the same shape. Submit sends your answers as your next message, and the agent carries on from there.
import { useMemo, useState } from 'react'
import { HelpCircle } from 'lucide-react'
import { cn } from '@/lib/utils'
import { allAnswered, answersMessage, choose, chooseOther, cleanQuestions, emptyPick, isAnswered, skipMessage, type Picks } from './questions'

export function QuestionCard({ raw, onSend, disabled }: { raw: unknown; onSend: (text: string) => void; disabled?: boolean }) {
  const set = useMemo(() => cleanQuestions(raw), [raw])
  const [picks, setPicks] = useState<Picks>({})
  const [sent, setSent] = useState(false)
  if (!set) return null
  const qs = set.questions
  const ready = allAnswered(qs, picks) && !disabled && !sent
  const send = (text: string) => { setSent(true); onSend(text) }
  return (
    <section aria-label="Questions from the agent" data-testid="question-card" className="so-panel space-y-4 px-4 py-3.5">
      <header className="flex items-start gap-2.5">
        <span className="clay-chip mt-0.5 grid h-8 w-8 shrink-0 place-items-center text-brand-600"><HelpCircle className="h-4 w-4" aria-hidden /></span>
        <div className="min-w-0">
          <h3 className="text-[14px] font-semibold text-ink">{qs.length === 1 ? 'One quick question' : `${qs.length} quick questions`}</h3>
          <p className="text-[12px] text-ink-3">{set.intro || 'Pick an answer for each, or write your own under Other. The agent continues when you submit.'}</p>
        </div>
      </header>
      {qs.map((q, i) => {
        const p = picks[q.id] || emptyPick()
        return (
          <fieldset key={q.id} className="space-y-2" data-testid="question" disabled={sent}>
            <legend className="text-[13.5px] font-semibold text-ink">{i + 1}. {q.question}</legend>
            {q.why && <p className="text-[12px] text-ink-3">{q.why}</p>}
            <div role={q.multi ? 'group' : 'radiogroup'} aria-label={q.question} className="flex flex-wrap gap-2">
              {q.options.map((o) => {
                const on = p.keys.includes(o.key)
                return (
                  <button key={o.key} type="button" role={q.multi ? 'checkbox' : 'radio'} aria-checked={on} data-testid="question-option" onClick={() => setPicks((s) => ({ ...s, [q.id]: choose(s[q.id], q, o.key) }))}
                    className={cn('min-h-[44px] max-w-full rounded-xl px-3 py-2 text-left text-[13px] ring-1 ring-inset transition-colors duration-150 cursor-pointer md:min-h-9',
                      on ? 'bg-brand-50 font-semibold text-ink ring-brand-500/60' : 'text-ink-2 ring-line hover:bg-hover hover:text-ink')}>
                    {o.text}{o.recommended && <span className="ml-1.5 rounded-full bg-sunken px-1.5 py-0.5 text-[10.5px] font-semibold text-ink-2">Suggested</span>}
                  </button>)
              })}
              {q.allow_other && (
                <button type="button" role={q.multi ? 'checkbox' : 'radio'} aria-checked={p.useOther} data-testid="question-other" onClick={() => setPicks((s) => ({ ...s, [q.id]: chooseOther(s[q.id], q) }))}
                  className={cn('min-h-[44px] rounded-xl px-3 py-2 text-left text-[13px] ring-1 ring-inset transition-colors duration-150 cursor-pointer md:min-h-9',
                    p.useOther ? 'bg-brand-50 font-semibold text-ink ring-brand-500/60' : 'text-ink-2 ring-line hover:bg-hover hover:text-ink')}>Other</button>)}
            </div>
            {q.allow_other && p.useOther && (
              <input value={p.other} maxLength={1000} autoFocus aria-label={`Your own answer to: ${q.question}`} placeholder="Type your answer" data-testid="question-other-text"
                onChange={(e) => setPicks((s) => ({ ...s, [q.id]: { ...(s[q.id] || emptyPick()), other: e.target.value } }))}
                className="h-11 w-full rounded-lg border border-line bg-surface px-3 text-[13px] text-ink outline-none focus:border-[rgb(var(--brand-600))] md:h-9" />)}
          </fieldset>)
      })}
      <footer className="flex flex-wrap items-center gap-2">
        <button type="button" disabled={!ready} onClick={() => send(answersMessage(qs, picks))} data-testid="question-submit"
          className="min-h-[44px] rounded-full bg-[rgb(var(--fill))] px-4 text-[13px] font-semibold text-white disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer md:min-h-9">Submit answers</button>
        <button type="button" disabled={disabled || sent} onClick={() => send(skipMessage)} data-testid="question-skip"
          className="min-h-[44px] rounded-full px-3 text-[12.5px] font-semibold text-ink-2 hover:bg-hover disabled:opacity-40 cursor-pointer md:min-h-9">Skip, use your judgement</button>
        {!ready && !sent && qs.some((q) => !isAnswered(picks[q.id])) && <span className="text-[12px] text-ink-3">{qs.filter((q) => !isAnswered(picks[q.id])).length} left to answer</span>}
      </footer>
    </section>
  )
}
