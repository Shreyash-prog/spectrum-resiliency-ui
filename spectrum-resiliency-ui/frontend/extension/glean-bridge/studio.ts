export {}
// Glean Bridge v1 - relay injected only into the Studio that issued this copy.
// Announces itself to the page and passes sealed messages both ways. It never
// sees plaintext: the page and the background worker encrypt end to end.
declare const chrome: any
const VERSION = '1.0.3'

function hello() {
  chrome.runtime.sendMessage({ type: 'hello-info' }, (c: any) => {
    if (chrome.runtime.lastError || !c) return
    window.postMessage({ __gb: 'hello', version: VERSION, user: c.user, fp: c.fp, studio: c.studio }, location.origin)
  })
}

window.addEventListener('message', (e: MessageEvent) => {
  if (e.source !== window || e.origin !== location.origin) return
  const d = e.data
  if (!d || typeof d !== 'object') return
  if (d.__gb === 'probe') { hello(); return }
  if (d.__gb === 'req' && d.id && d.env) {
    chrome.runtime.sendMessage({ type: 'studio-req', env: d.env }, (r: any) => {
      const err = chrome.runtime.lastError?.message
      window.postMessage({ __gb: 'res', id: d.id, ...(err ? { error: err } : r) }, location.origin)
    })
  }
})

// streamed partial answers
chrome.runtime.onMessage.addListener((m: any) => {
  if (m?.type === 'progress') window.postMessage({ __gb: 'progress', id: m.id, env: m.env }, location.origin)
  return false
})

hello()
