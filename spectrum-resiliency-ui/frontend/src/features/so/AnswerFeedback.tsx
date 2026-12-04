// Helpful / Not helpful on an answer: the choice stays visible (filled thumb, tinted clay, ring, aria-pressed), toggles off when pressed again,
// switches when the other is pressed, shows at once and rolls back if saving fails, and comes back when the chat is reopened.
import { useEffect, useState } from 'react'
import { ThumbsDown, ThumbsUp } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { cn } from '@/lib/utils'
import { asRating, feedbackToast, nextRating, type Rating } from './feedbackState'
import './answerActions.css'

export function AnswerFeedback({ messageId, initial }: { messageId: number; initial?: unknown }) {
  const [rating, setRating] = useState<Rating>(asRating(initial))
  const [pop, setPop] = useState<'up' | 'down' | null>(null)
  useEffect(() => { setRating(asRating(initial)) }, [initial, messageId])
  const press = (which: 1 | -1) => {
    const before = rating, after = nextRating(before, which)
    setRating(after); setPop(which === 1 ? 'up' : 'down'); window.setTimeout(() => setPop(null), 260)
    api('/copilot/feedback', { body: { message_id: messageId, rating: after } }).then(() => toast.success(feedbackToast(after)), () => { setRating(before); toast.error('Could not save feedback') })
  }
  const base = 'grid h-11 w-11 place-items-center rounded-full p-1 text-ink-3 transition-colors cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[rgb(var(--brand-500))]'
  return (
    <span className="flex gap-1" role="group" aria-label="Was this answer helpful?" data-testid="answer-feedback">
      <button type="button" aria-label="Helpful" aria-pressed={rating === 1} title="Helpful" data-testid="fb-up" data-selected={rating === 1}
        className={cn(base, 'hover:text-ok', rating === 1 && 'bg-brand-50 text-brand-600 ring-2 ring-brand-500/60 hover:text-brand-600', pop === 'up' && 'fb-pop')} onClick={() => press(1)}>
        <ThumbsUp className="h-4 w-4" fill={rating === 1 ? 'currentColor' : 'none'} aria-hidden /></button>
      <button type="button" aria-label="Not helpful" aria-pressed={rating === -1} title="Not helpful" data-testid="fb-down" data-selected={rating === -1}
        className={cn(base, 'hover:text-bad', rating === -1 && 'bg-warn/15 text-warn ring-2 ring-warn/60 hover:text-warn', pop === 'down' && 'fb-pop')} onClick={() => press(-1)}>
        <ThumbsDown className="h-4 w-4" fill={rating === -1 ? 'currentColor' : 'none'} aria-hidden /></button>
    </span>
  )
}
