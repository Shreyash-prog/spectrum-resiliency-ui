// The one-time move from an old Cox sign-in to the Spectrum email: shown over the sign-in card after the server has
// verified the Cox ID and password. The person confirms their Spectrum email and sets a new password; the server
// renames the account (role and history stay) and signs them in.
import { useEffect, useMemo, useState } from 'react'
import { api } from '@/lib/api'
import { useAuth, type MoveRequired } from '@/lib/auth'

type Strength = { ok: boolean; score?: number; issues: string[] }

export function MoveAccount({ move, onDone, onCancel }: { move: MoveRequired; onDone: () => void; onCancel: () => void }) {
  const { completeMove } = useAuth()
  const [email, setEmail] = useState('')   // not pre-filled: a Spectrum address does not have to look like the Cox ID, so the person types their own
  const [pw, setPw] = useState('')
  const [pw2, setPw2] = useState('')
  const [show, setShow] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [strength, setStrength] = useState<Strength | null>(null)

  const domainOk = useMemo(() => { const d = email.trim().toLowerCase().split('@')[1]; return !!d && move.domains.includes(d) }, [email, move.domains])
  useEffect(() => {
    if (!pw) { setStrength(null); return }
    const t = setTimeout(() => {
      api<Strength>('/auth/password-strength', { body: { password: pw, email } }).then(setStrength).catch(() => setStrength(null))
    }, 250)
    return () => clearTimeout(t)
  }, [pw, email])
  const match = !!pw && pw === pw2
  const ready = domainOk && !!strength?.ok && match && !busy

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!ready) return
    setBusy(true); setError('')
    try { await completeMove(move.ticket, email.trim().toLowerCase(), pw); onDone() } catch (err) { setError((err as Error).message || 'The move did not complete.'); setBusy(false) }
  }

  return (
    <div className="si-move" role="dialog" aria-modal="true" aria-labelledby="si-move-h" data-testid="move-account">
      <p className="kick">One more step</p>
      <h2 id="si-move-h">Move to your Spectrum account</h2>
      <p className="lead">{move.name ? `Hi ${move.name.split(' ')[0]}. ` : ''}Your Cox ID <b>{move.old_email}</b> has access. From now on you'll sign in with your Spectrum email, and your role, workspaces and history come with you.</p>
      <form onSubmit={submit} noValidate>
        <label htmlFor="mv-email">Spectrum email</label>
        <div className="field" data-light><input id="mv-email" name="spectrum-email" type="email" autoComplete="off" autoCapitalize="none" spellCheck={false} autoFocus value={email} onChange={(e) => setEmail(e.target.value)} placeholder={`first.last@${move.domains[0] || 'spectrum.com'}`} data-testid="move-email" /></div>
        {!email && <p className="hint">Type your own Spectrum address. It does not have to match your Cox ID.</p>}
        {email && !domainOk && <p className="hint bad">Use an address ending in {move.domains.map((d) => `@${d}`).join(' or ')}.</p>}
        <label htmlFor="mv-pw">New password</label>
        <div className="field" data-light><input id="mv-pw" type={show ? 'text' : 'password'} autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} data-testid="move-password" />
          <button type="button" className="eye-btn" aria-label={show ? 'Hide passwords' : 'Show passwords'} aria-pressed={show} onClick={() => setShow(!show)}>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" /><circle cx="12" cy="12" r="3" /></svg></button></div>
        {pw && strength && !strength.ok && <ul className="hint bad" data-testid="move-issues">{strength.issues.slice(0, 3).map((i) => <li key={i}>{i}</li>)}</ul>}
        {pw && strength?.ok && <p className="hint good">Strong password.</p>}
        <label htmlFor="mv-pw2">Confirm new password</label>
        <div className="field" data-light><input id="mv-pw2" type={show ? 'text' : 'password'} autoComplete="new-password" value={pw2} onChange={(e) => setPw2(e.target.value)} data-testid="move-password2" /></div>
        {pw2 && !match && <p className="hint bad">The passwords don't match.</p>}
        {error && <p className="hint bad" role="alert">{error}</p>}
        <button className="go" type="submit" disabled={!ready} aria-busy={busy || undefined} data-testid="move-submit" data-light><span className="label">{busy ? 'Moving your account…' : 'Move my account and sign in'}</span></button>
        <button type="button" className="back" onClick={onCancel}>Back to sign in</button>
      </form>
    </div>
  )
}
