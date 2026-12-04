import { afterEach, describe, expect, it } from 'vitest'
import { cancelTask, dismissTask, getTask, markTaskSeen, onTaskFinished, resetTasks, startTask } from './backgroundTasks'

afterEach(() => resetTasks())

describe('background tasks', () => {
  it('keeps running and keeps its answer when nobody is watching', async () => {
    let finish: (v: string) => void = () => undefined
    const p = startTask('claude', 'Claude is writing tests', '/ai/s2tm', () => new Promise<string>((r) => { finish = r }))
    expect(getTask('claude')?.status).toBe('running')
    finish('answer'); await p
    expect(getTask('claude')).toMatchObject({ status: 'done', result: 'answer', seen: false })     // waits for the person to open it
    markTaskSeen('claude'); expect(getTask('claude')?.seen).toBe(true)
    dismissTask('claude'); expect(getTask('claude')).toBeUndefined()
  })
  it('cancel stops it and records it as cancelled, not as an error', async () => {
    const p = startTask('q', 'SQL analysis', '/investigate/sql', (sig) => new Promise<string>((_, rej) => sig.addEventListener('abort', () => rej(new Error('aborted')))))
    cancelTask('q')
    await expect(p).rejects.toThrow('aborted')
    expect(getTask('q')?.status).toBe('cancelled')
  })
  it('a failure is kept with its message; a running task is never dismissed', async () => {
    const p = startTask('x', 'x', '/x', () => Promise.reject(new Error('boom')))
    await expect(p).rejects.toThrow('boom')
    expect(getTask('x')).toMatchObject({ status: 'error', error: 'boom' })
    startTask('y', 'y', '/y', () => new Promise(() => undefined)); dismissTask('y')
    expect(getTask('y')?.status).toBe('running')
  })
  it('tells listeners when a task finishes, and an older run never overwrites a newer one', async () => {
    const seen: string[] = []; const off = onTaskFinished((t) => seen.push(`${t.id}:${t.status}`))
    let first: (v: string) => void = () => undefined
    const p1 = startTask('same', 'one', '/a', () => new Promise<string>((r) => { first = r }))
    const p2 = startTask('same', 'two', '/a', async () => 'second')
    await p2; first('first'); await p1
    expect(getTask('same')).toMatchObject({ label: 'two', result: 'second' })
    expect(seen).toEqual(['same:done'])
    off()
  })
})
