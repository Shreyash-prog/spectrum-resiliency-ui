export {}
// Glean Bridge v1 - runs inside Glean's page. Finds the chat box, snapshots
// the conversation before a prompt is submitted (by the background worker,
// with trusted CDP key events), then follows the new answer until it is done.
declare const chrome: any

const DEFAULTS: Record<string, string> = {
  editor: '#chat-input .ql-editor[contenteditable="true"], #chat-input .ql-editor, [data-testid*="chat-input" i] [contenteditable="true"], textarea[placeholder*="Ask" i], [contenteditable="true"][role="textbox"]',
  // Glean's own answer markup first (the plain-text answer, then its bubble), then generic fallbacks
  answerExact: '[data-ui-element="chat-assistant-content-bubble"] pre[aria-label="Assistant Response"]',
  answer: '[data-ui-element="chat-assistant-content-bubble"] pre[aria-label="Assistant Response"], [data-ui-element="chat-assistant-content-bubble"], [data-message-role="assistant"], [data-testid*="assistant" i], [data-testid*="ai-response" i], [class*="assistant" i] [class*="markdown" i], [class*="markdown" i], [role="article"]',
  stop: 'button[aria-label*="stop" i], [data-testid*="stop" i]',
  send: 'button[aria-label*="send" i], button[aria-label*="submit" i], button[aria-label="Ask" i], button[aria-label*="ask glean" i], [data-testid*="send" i], [data-testid*="submit" i], button[type="submit"]',
  fileInput: 'input[type="file"]',
  login: 'input[type="password"], [data-testid*="login" i], form[action*="login" i]',
}
// a fresh id per page load: lets the worker tell the new page from the one being navigated away from
const PAGE = Math.random().toString(36).slice(2)
let SEL = { ...DEFAULTS }
let before = new Set<Element>()
let lastPrompt = ''
const cancelled = new Set<string>()

chrome.runtime.onMessage.addListener((m: any, _s: any, reply: (r: any) => void) => {
  const run = (p: Promise<any>) => { p.then(reply, (e) => reply({ error: e?.message || String(e) })); return true }
  switch (m?.type) {
    case 'status': reply(status()); return false
    case 'prepare': return run(prepare(m.selectors))
    case 'waitInputHas': return run(waitInputHas(m.sample))
    case 'attachFile': return run(attachFile(m))
    case 'submitted': return run(submitted(m.sample, m.waitMs))
    case 'sendButton': reply(sendButton(m.click)); return false
    case 'wait': return run(waitAnswer(m.jobId, m.endMarker, m.timeoutMs))
    case 'cancel': cancelled.add(m.jobId); reply({ ok: true }); return false
  }
  return false
})

function q<T extends Element = HTMLElement>(sel: string): T | null { try { return document.querySelector<T>(sel) } catch { return null } }
function qa(sel: string): Element[] { try { return Array.from(document.querySelectorAll(sel)) } catch { return [] } }
const text = (el: Element | null) => ((el as HTMLElement)?.innerText || el?.textContent || '').replace(/[ \t]+\n/g, '\n').trim()
/** What is typed in the chat box: a textarea/input keeps it in .value, a rich editor in its text. */
const boxText = (el: Element | null) => (el && 'value' in (el as any) && typeof (el as any).value === 'string' ? (el as HTMLTextAreaElement).value : text(el))
function visible(el: Element) { const r = el.getBoundingClientRect(); if (!r.width || !r.height) return false; const s = getComputedStyle(el); return s.display !== 'none' && s.visibility !== 'hidden' }

function status() {
  const editor = q(SEL.editor)
  const signedIn = editor ? true : q(SEL.login) || /login|signin|sso|auth/i.test(location.pathname) ? false : null
  return { ready: !!editor && visible(editor), signedIn, url: location.origin + location.pathname, page: PAGE }
}

async function prepare(selectors?: Record<string, string>) {
  if (selectors) SEL = { ...DEFAULTS, ...selectors }
  const editor = q(SEL.editor)
  if (!editor) throw new Error('Glean chat box not found')
  editor.scrollIntoView({ block: 'center' })
  editor.focus()
  before = new Set(qa(SEL.answer))
  return { ok: true }
}

async function waitInputHas(sample: string) {
  lastPrompt = sample
  const want = sample.replace(/\s+/g, ' ').trim().slice(-20)
  const end = Date.now() + 4000
  while (Date.now() < end) {
    if (boxText(q(SEL.editor)).replace(/\s+/g, ' ').includes(want)) return { ok: true }
    await sleep(60)
  }
  return { ok: true, unverified: true }          // submit anyway; Quill may render lazily
}

/** Did the prompt leave the box? (the box emptied, or an answer started) */
async function submitted(sample: string, waitMs = 1500) {
  const want = sample.replace(/\s+/g, ' ').trim().slice(-20)
  const end = Date.now() + waitMs
  while (Date.now() < end) {
    const ed = q(SEL.editor)
    if (!ed || !boxText(ed).replace(/\s+/g, ' ').includes(want) || newAnswer()) return { ok: true }
    await sleep(100)
  }
  return { ok: false }
}

/** The send / Ask button nearest the chat box: its centre for a trusted click, or click it here. */
function sendButton(click?: boolean) {
  const ed = q(SEL.editor)
  const er = ed?.getBoundingClientRect()
  const named = qa('button, [role="button"]').filter((b) => /^(ask|send|submit)$/i.test(text(b)) || /^(ask|send|submit)/i.test(b.getAttribute('aria-label') || ''))
  const cands = [...new Set([...qa(SEL.send), ...named])]
    .filter((b) => visible(b) && !(b as HTMLButtonElement).disabled && b.getAttribute('aria-disabled') !== 'true' && !b.closest('nav'))
  if (!cands.length) return { found: false }
  const dist = (b: Element) => { if (!er) return 0; const r = b.getBoundingClientRect(); return Math.hypot(r.left + r.width / 2 - (er.right), r.top + r.height / 2 - er.bottom) }
  const btn = cands.sort((a, b) => dist(a) - dist(b))[0] as HTMLElement
  btn.scrollIntoView({ block: 'nearest' })
  const r = btn.getBoundingClientRect()
  if (click) btn.click()
  return { found: true, x: r.left + r.width / 2, y: r.top + r.height / 2, label: text(btn) || btn.getAttribute('aria-label') || '' }
}

async function attachFile(m: { name: string; base64: string; mime: string }) {
  const bytes = Uint8Array.from(atob(m.base64), (c) => c.charCodeAt(0))
  const file = new File([bytes], m.name, { type: m.mime })
  const dt = new DataTransfer()
  dt.items.add(file)
  const input = q<HTMLInputElement>(SEL.fileInput)
  if (input) {
    input.files = dt.files
    input.dispatchEvent(new Event('change', { bubbles: true }))
  } else {
    const target = q(SEL.editor) || document.body
    for (const type of ['dragenter', 'dragover', 'drop']) target.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }))
  }
  // wait until Glean shows the file name (upload chip) or 8 s pass
  const end = Date.now() + 8000
  while (Date.now() < end && !document.body.innerText.includes(m.name)) await sleep(200)
  await sleep(600)
  return { ok: true }
}

function newAnswer(): Element | null {
  const tail = lastPrompt.replace(/\s+/g, ' ').trim().slice(-30)
  const fresh = qa(SEL.answer).filter((el) => !before.has(el) && visible(el) && !el.closest('#chat-input') && !(q(SEL.editor)?.contains(el)))
    .filter((el) => { const t = text(el); return t.length > 0 && !(tail && t.replace(/\s+/g, ' ').endsWith(tail)) })
  // Glean's plain-text answer element is the cleanest source when it is there
  const exact = fresh.filter((el) => { try { return el.matches(SEL.answerExact) } catch { return false } })
  if (exact.length) return exact[exact.length - 1]
  if (fresh.length) {
    // the outermost of the newest group (nested markdown nodes match too)
    const last = fresh[fresh.length - 1]
    return fresh.find((el) => el.contains(last) && el !== last && text(el).length < text(last).length * 3) || last
  }
  return null
}

async function waitAnswer(jobId: string, endMarker: string | undefined, timeoutMs: number) {
  const start = Date.now()
  let el: Element | null = null
  while (!el) {
    if (cancelled.has(jobId)) throw new Error('Cancelled')
    if (Date.now() - start > Math.min(timeoutMs, 90_000)) throw new Error('Glean did not start answering. The prompt may not have been submitted.')
    el = newAnswer()
    if (!el) await sleep(150)
  }
  let last = ''
  let changed = Date.now()
  let sent = 0
  while (true) {
    if (cancelled.has(jobId)) { (q(SEL.stop) as HTMLElement | null)?.click(); throw new Error('Cancelled') }
    const cur: Element = newAnswer() || el
    el = cur
    const t = text(cur)
    if (t !== last) { last = t; changed = Date.now() }
    if (Date.now() - sent > 600) { chrome.runtime.sendMessage({ type: 'partial', jobId, text: repair(t) }); sent = Date.now() }
    if (endMarker && t.includes(endMarker)) break
    const streaming = !!q(SEL.stop)
    const quiet = Date.now() - changed
    if (t.length && ((!streaming && quiet > 1200) || quiet > 6000)) break
    if (Date.now() - start > timeoutMs) throw new Error('Glean kept answering past the time limit.')
    await sleep(200)
  }
  return { text: repair(last) }
}

/** Glean renders answers as Markdown, which eats the asterisk in COUNT(*): put it back.
 *  (Only COUNT: SUM(*) / AVG(*) are not valid SQL, so an empty SUM() is left for the SQL Validator.) */
function repair(t: string) { return t.replace(/\bCOUNT\(\s*\)/gi, (m) => `${m.slice(0, 5)}(*)`) }

function sleep(ms: number) { return new Promise((r) => setTimeout(r, ms)) }
