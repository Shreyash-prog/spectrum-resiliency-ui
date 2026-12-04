export {}
declare const chrome: any
const $ = (id: string) => document.getElementById(id) as HTMLElement
chrome.runtime.sendMessage({ type: 'popup-status' }, (s: any) => {
  if (!s) return
  $('studio').textContent = s.studio; $('user').textContent = s.user; $('glean').textContent = s.baseUrl
  $('fp').textContent = s.fp; $('ver').textContent = s.version; $('queue').textContent = s.busy ? `busy, ${s.queued} waiting` : 'idle'
})
$('run').addEventListener('click', () => {
  const b = $('run') as HTMLButtonElement; const out = $('out')
  b.disabled = true; out.style.display = 'block'; out.textContent = 'Asking Glean…'
  chrome.runtime.sendMessage({ type: 'popup-run', prompt: ($('prompt') as HTMLTextAreaElement).value }, (r: any) => {
    b.disabled = false
    out.innerHTML = ''
    if (r?.ok) { const ok = document.createElement('div'); ok.className = 'ok'; ok.textContent = `Answered in ${(r.ms / 1000).toFixed(1)} s`; out.append(ok, document.createTextNode(r.result)) }
    else out.textContent = 'Failed: ' + (r?.error || 'no response')
  })
})
