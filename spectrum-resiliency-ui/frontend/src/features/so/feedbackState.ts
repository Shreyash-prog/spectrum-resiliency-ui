// Thumbs up/down on an answer: exactly one of up, down or neither. Clicking the chosen thumb again clears it; clicking the other one switches.
export type Rating = -1 | 0 | 1
export const asRating = (v: unknown): Rating => (Number(v) > 0 ? 1 : Number(v) < 0 ? -1 : 0)
export const nextRating = (current: Rating, clicked: 1 | -1): Rating => (current === clicked ? 0 : clicked)
export const feedbackToast = (r: Rating): string => (r === 1 ? 'Thanks, feedback recorded' : r === -1 ? 'Feedback recorded' : 'Feedback removed')
