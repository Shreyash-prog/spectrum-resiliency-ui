import { describe, expect, it } from 'vitest'
import { allAnswered, answersMessage, choose, chooseOther, cleanQuestions, isAnswered } from './questions'

const raw = { set_id: 'a1', questions: [
  { id: 'q1', question: 'Which date column should I use?', options: [{ key: 'A', text: 'LOAD_DT', recommended: true }, { key: 'B', text: 'BUSINESS_DT' }], multi: false, allow_other: true },
  { id: 'q2', question: 'Which markets to include?', options: ['East', 'West'], multi: true },
  { id: 'q3', question: 'A question that has no options at all', options: [] },
  { id: 'q4', question: '', options: ['x'] },
] }

describe('clarifying questions', () => {
  it('never keeps a question with no options or no words, caps at 4 questions, keeps Other on by default', () => {
    const s = cleanQuestions(raw)!
    expect(s.questions.map((q) => q.id)).toEqual(['q1', 'q2'])
    expect(s.questions[1].options.map((o) => o.text)).toEqual(['East', 'West'])
    expect(s.questions[1].allow_other).toBe(true)
    const many = cleanQuestions({ questions: Array.from({ length: 7 }, (_, i) => ({ question: `Question number ${i}?`, options: ['a'] })) })!
    expect(many.questions).toHaveLength(4)
    expect(cleanQuestions({ questions: [{ question: 'Only an empty one?', options: [] }] })).toBeNull()
    expect(cleanQuestions(null)).toBeNull(); expect(cleanQuestions('x')).toBeNull()
  })
  it('single choice replaces, multi choice toggles, Other needs words', () => {
    const [q1, q2] = cleanQuestions(raw)!.questions
    let p = choose(undefined, q1, 'A'); p = choose(p, q1, 'B')
    expect(p.keys).toEqual(['B'])
    p = chooseOther(p, q1); expect(p.keys).toEqual([]); expect(isAnswered(p)).toBe(false)
    expect(isAnswered({ ...p, other: 'FILE_DT' })).toBe(true)
    let m = choose(undefined, q2, 'A'); m = choose(m, q2, 'B'); m = choose(m, q2, 'A')
    expect(m.keys).toEqual(['B'])
  })
  it('submits only when every question has an answer, and words the reply plainly', () => {
    const qs = cleanQuestions(raw)!.questions
    const picks = { q1: choose(undefined, qs[0], 'A') }
    expect(allAnswered(qs, picks)).toBe(false)
    const full = { ...picks, q2: { ...chooseOther(choose(undefined, qs[1], 'A'), qs[1]), other: 'South' } }
    expect(allAnswered(qs, full)).toBe(true)
    const msg = answersMessage(qs, full)
    expect(msg).toContain('1. Which date column should I use? LOAD_DT')
    expect(msg).toContain('2. Which markets to include? East; South')
  })
})
