/* eslint-disable @typescript-eslint/no-explicit-any */
import { useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Copy, Download, KeyRound, Network, PlugZap, ScanSearch, ShieldOff, Upload, UserCheck, UserPlus } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { envTone, useEnv } from '@/lib/env'
import type { Field as RegField, Fw } from '@/lib/registry'
import { cn, copyText, fmtDate, timeAgo } from '@/lib/utils'
import { downloadCsv } from '@/lib/report'
import { Badge, Button, Card, CardHeader, EmptyState, Field, Input, Segmented, Select, Skeleton, Switch, Tabs, Textarea } from '@/components/ui/core'
import { Drawer, Modal } from '@/components/ui/overlay'
import { MultiSelect } from '@/components/ui/select'
import { DataTable, type Column } from '@/components/ui/table'
import { PageHeader } from '@/components/layout/Shell'
import { useRegistry } from '@/features/configs/hooks'
import { ClaudeAllowance } from './ClaudeAllowance'

// =========================================================================== Users & access

type U = { email: string; display_name: string; role: string; status: string; env_roles: string | null; created_at: string; approved_by?: string; last_login?: string; source?: 'queued'; oracle_error?: string }

function EnvRolesEditor({ user, envs, onSave }: { user: U; envs: string[]; onSave: (v: string) => void }) {
  const parse = (s: string | null) => Object.fromEntries((s || '').split(',').filter((x) => x.includes(':')).map((x) => x.split(':').map((y) => y.trim().toUpperCase())))
  const [map, setMap] = useState<Record<string, string>>(parse(user.env_roles))
  const [scoped, setScoped] = useState(!!user.env_roles)
  return (
    <div className="space-y-3">
      <Switch checked={scoped} onChange={setScoped} label={scoped ? 'Access limited to the environments below' : `Same role (${user.role}) in every environment`} />
      {scoped && envs.map((e) => (
        <div key={e} className="flex items-center gap-3">
          <span className={cn('chip w-16 justify-center ring-1 ring-inset', envTone(e).chip)}>{e}</span>
          <Segmented size="sm" ariaLabel={`Role in ${e}`} value={map[e] || ''} onChange={(v) => setMap({ ...map, [e]: v })} options={[{ value: '', label: 'No access' }, { value: 'VIEWER', label: 'Viewer' }, { value: 'EDITOR', label: 'Editor' }, { value: 'ADMIN', label: 'Admin' }]} />
        </div>
      ))}
      <Button variant="primary" size="sm" onClick={() => onSave(scoped ? Object.entries(map).filter(([, r]) => r).map(([e, r]) => `${e}:${r}`).join(',') : '')}>Save access</Button>
    </div>
  )
}

/** Approve (role and environments in one step) or reject (with a reason) a request that is waiting for an administrator. */
function DecideModal({ state, envs, onClose, onDone }: { state: { u: U; mode: 'approve' | 'reject' } | null; envs: string[]; onClose: () => void; onDone: () => void }) {
  const [role, setRole] = useState('viewer')
  const [scoped, setScoped] = useState(false)
  const [map, setMap] = useState<Record<string, string>>({})
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const u = state?.u
  const envRoles = scoped ? Object.entries(map).filter(([, r]) => r).map(([e, r]) => `${e}:${r}`).join(',') : ''
  const go = async () => {
    if (!u || !state) return
    setBusy(true); setError('')
    try {
      if (state.mode === 'approve') await api(`/admin/users/${encodeURIComponent(u.email)}/approve`, { body: { role, env_roles: envRoles || null } })
      else await api(`/admin/users/${encodeURIComponent(u.email)}/reject`, { body: { reason } })
      toast.success(state.mode === 'approve' ? `Approved ${u.email}` : `Rejected ${u.email}`)
      setRole('viewer'); setScoped(false); setMap({}); setReason('')
      onDone()
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return (
    <Modal open={!!state} onClose={onClose} title={state?.mode === 'reject' ? 'Reject this request' : 'Approve this request'}
      description={u ? `${u.display_name || u.email} · ${u.email}` : undefined}
      footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button variant={state?.mode === 'reject' ? 'danger' : 'primary'} loading={busy} disabled={state?.mode === 'approve' && scoped && !envRoles} onClick={go} data-testid="decide-confirm">{state?.mode === 'reject' ? 'Reject request' : 'Approve and create the account'}</Button></>}>
      {state?.mode === 'approve' ? (
        <div className="space-y-4">
          {u?.source === 'queued' && <p className="rounded-lg bg-sunken px-3 py-2 text-[12.5px] text-ink-2">This request was kept in Spectrum because the accounts database could not take it{u.oracle_error ? ` (${u.oracle_error})` : ''}. Approving creates the account there.</p>}
          <div><div className="mb-1.5 text-[12.5px] font-semibold text-ink-2">Role</div>
            <Segmented ariaLabel="Role" value={role} onChange={setRole} options={[{ value: 'viewer', label: 'Viewer' }, { value: 'editor', label: 'Editor' }, { value: 'admin', label: 'Admin' }]} /></div>
          <div className="space-y-2.5">
            <Switch checked={scoped} onChange={setScoped} label={scoped ? 'Access limited to the environments below' : 'Same role in every environment'} />
            {scoped && envs.map((e) => (
              <div key={e} className="flex items-center gap-3">
                <span className={cn('chip w-16 justify-center ring-1 ring-inset', envTone(e).chip)}>{e}</span>
                <Segmented size="sm" ariaLabel={`Role in ${e}`} value={map[e] || ''} onChange={(v) => setMap({ ...map, [e]: v })} options={[{ value: '', label: 'No access' }, { value: 'VIEWER', label: 'Viewer' }, { value: 'EDITOR', label: 'Editor' }, { value: 'ADMIN', label: 'Admin' }]} />
              </div>))}
          </div>
          {error && <p role="alert" className="rounded-lg bg-bad/10 px-3 py-2 text-[13px] font-medium text-bad">{error}</p>}
        </div>
      ) : (
        <div className="space-y-3">
          <Field label="Reason (kept in the audit log)" htmlFor="rej-reason"><Textarea id="rej-reason" value={reason} onChange={(e) => setReason(e.target.value)} rows={3} placeholder="For example: not on the team" /></Field>
          {error && <p role="alert" className="rounded-lg bg-bad/10 px-3 py-2 text-[13px] font-medium text-bad">{error}</p>}
        </div>
      )}
    </Modal>
  )
}

export function UsersPage() {
  const qc = useQueryClient()
  const { user: me } = useAuth()
  const [tab, setTab] = useState<'users' | 'bulk' | 'onboard' | 'resets' | 'events' | 'moves'>('users')
  const [q, setQ] = useState('')
  const [status, setStatus] = useState<string[]>([])
  const [edit, setEdit] = useState<U | null>(null)
  const [decide, setDecide] = useState<{ u: U; mode: 'approve' | 'reject' } | null>(null)
  const [link, setLink] = useState<{ email: string; link: string } | null>(null)
  const users = useQuery({ queryKey: ['admin-users'], queryFn: () => api<{ users: U[]; environments: string[] }>('/admin/users') })
  const legacy = useQuery({ queryKey: ['admin-legacy'], queryFn: () => api<{ candidates: { email: string; name: string; role: string }[] }>('/admin/users/legacy-candidates'), enabled: tab === 'onboard' })
  const resets = useQuery({ queryKey: ['admin-resets'], queryFn: () => api<{ requests: { email: string; ts: string }[] }>('/admin/users/reset-requests'), enabled: tab === 'resets' })
  const events = useQuery({ queryKey: ['admin-events'], queryFn: () => api<{ events: any[] }>('/admin/users/audit', { query: { limit: 500 } }), enabled: tab === 'events' })
  type Move = { old_email: string; new_email: string; moved_at: number; data: string; attempts: number; error: string; ip: string }
  type MoveReq = { id: number; old_email: string; new_email: string; created_at: number; ip: string }
  const moves = useQuery({ queryKey: ['admin-moves'], queryFn: () => api<{ moves: Move[]; requests: MoveReq[]; requires_approval: boolean }>('/admin/users/recent-moves'), enabled: tab === 'moves' })
  const [pickLegacy, setPickLegacy] = useState<Set<string>>(new Set())
  const [onboarded, setOnboarded] = useState<any[] | null>(null)
  const envs = users.data?.environments || ['DEV', 'QA', 'PROD']
  const refresh = () => qc.invalidateQueries({ queryKey: ['admin-users'] })
  const act = async (fn: () => Promise<unknown>, ok: string) => { try { await fn(); toast.success(ok); refresh() } catch (e) { toast.error((e as Error).message) } }
  const rows = (users.data?.users || []).filter((u) => (!q || `${u.email} ${u.display_name}`.toLowerCase().includes(q.toLowerCase())) && (!status.length || status.includes(u.status)))
  const pending = (users.data?.users || []).filter((u) => u.status === 'pending').length
  const resetLink = async (email: string) => {
    try { const r = await api<{ link: string }>(`/admin/users/${encodeURIComponent(email)}/reset-link`, { method: 'POST' }); setLink({ email, link: r.link }) } catch (e) { toast.error((e as Error).message) }
  }
  const cols: Column<U>[] = [
    { key: 'u', header: 'User', sort: (u) => u.display_name, cell: (u) => <div><div className="font-semibold">{u.display_name}{u.email === me?.email && <Badge tone="brand" className="ml-2">you</Badge>}</div><div className="text-[12px] text-ink-3">{u.email}</div></div> },
    { key: 's', header: 'Status', sort: (u) => u.status, cell: (u) => <span className="inline-flex flex-wrap items-center gap-1"><Badge tone={u.status === 'active' ? 'ok' : u.status === 'pending' ? 'warn' : 'neutral'} dot>{u.status}</Badge>{u.source === 'queued' && <span title="The accounts database could not take this request, so it was kept in Spectrum. Approving creates the account." className="rounded-full bg-sunken px-2 py-0.5 text-[11px] font-semibold text-ink-2" data-testid="queued-badge">queued locally</span>}</span> },
    {
      key: 'r', header: 'Role', sort: (u) => u.role, cell: (u) => (
        <Select aria-label={`Role for ${u.email}`} value={u.role.toLowerCase()} disabled={u.email === me?.email || u.status === 'pending'} className="h-8 w-28 text-[13px]"
          onChange={(e) => act(() => api(`/admin/users/${encodeURIComponent(u.email)}/role`, { method: 'PATCH', body: { role: e.target.value } }), 'Role updated')}>
          <option value="viewer">Viewer</option><option value="editor">Editor</option><option value="admin">Admin</option>
        </Select>
      ),
    },
    { key: 'e', header: 'Environments', cell: (u) => <button className="flex flex-wrap gap-1 text-left cursor-pointer" onClick={() => setEdit(u)} aria-label={`Edit environments for ${u.email}`}>{u.role.toLowerCase() === 'admin' ? <Badge tone="navy">all (admin)</Badge> : u.env_roles ? u.env_roles.split(',').map((p) => <span key={p} className={cn('chip ring-1 ring-inset', envTone(p.split(':')[0]).chip)}>{p.replace(':', ' ').toLowerCase()}</span>) : <Badge tone="neutral">all as {u.role.toLowerCase()}</Badge>}</button> },
    { key: 'l', header: 'Last sign-in', sort: (u) => u.last_login || '', cell: (u) => <span className="text-[12.5px] text-ink-3">{timeAgo(u.last_login)}</span> },
    {
      key: 'a', header: <span className="sr-only">Actions</span>, cell: (u) => (
        <div className="flex justify-end gap-1">
          {u.status === 'pending' && <Button size="sm" variant="primary" icon={<UserCheck className="h-3.5 w-3.5" />} onClick={() => setDecide({ u, mode: 'approve' })} data-testid="approve-open">Approve</Button>}
          {u.status === 'pending' && <Button size="sm" variant="ghost" icon={<ShieldOff className="h-3.5 w-3.5" />} onClick={() => setDecide({ u, mode: 'reject' })} data-testid="reject-open">Reject</Button>}
          {u.status !== 'pending' && <Button size="sm" variant="ghost" icon={<KeyRound className="h-3.5 w-3.5" />} onClick={() => resetLink(u.email)}>Reset link</Button>}
          {u.email !== me?.email && u.status === 'active' && <Button size="sm" variant="ghost" aria-label="Disable user" icon={<ShieldOff className="h-3.5 w-3.5" />} onClick={() => act(() => api(`/admin/users/${encodeURIComponent(u.email)}/status`, { method: 'PATCH', body: { status: 'disabled' } }), `Disabled ${u.email}`)} />}
          {u.status === 'disabled' && <Button size="sm" variant="ghost" icon={<CheckCircle2 className="h-3.5 w-3.5" />} onClick={() => act(() => api(`/admin/users/${encodeURIComponent(u.email)}/status`, { method: 'PATCH', body: { status: 'active' } }), `Re-enabled ${u.email}`)}>Enable</Button>}
        </div>
      ),
    },
  ]
  return (
    <div>
      <PageHeader title="Users & access" description="Approve sign-ups and set roles per environment." />
      <Card>
        <Tabs value={tab} onChange={setTab} tabs={[{ value: 'users', label: 'Users', count: users.data?.users.length }, { value: 'bulk', label: 'Reset links' }, { value: 'onboard', label: 'Onboard legacy users' }, { value: 'moves', label: 'Recent moves' }, { value: 'resets', label: 'Reset requests' }, { value: 'events', label: 'Sign-in events' }]} />
        {tab === 'users' && (<>
          {pending > 0 && <div className="mx-4 mt-3 rounded-lg bg-warn/10 px-3 py-2 text-[13px] text-warn">{pending} account{pending === 1 ? '' : 's'} waiting for approval.</div>}
          <div className="flex flex-wrap gap-2 p-3"><Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find people" className="max-w-xs" aria-label="Find people" /><MultiSelect className="w-48" label="Status" options={['active', 'pending', 'disabled'].map((v) => ({ value: v }))} value={status} onChange={setStatus} /></div>
          {users.isLoading ? <div className="p-4"><Skeleton className="h-64 w-full" /></div> : <DataTable rows={rows} columns={cols} rowKey={(u) => u.email} label="Users" resetKey={`${q}|${status}`} />}
        </>)}
        {tab === 'moves' && (
          <div className="p-5" data-testid="recent-moves">
            <p className="mb-3 max-w-3xl text-[13.5px] text-ink-2">People who moved from their Cox ID to a Spectrum email. The move does not prove the address is theirs (nothing is emailed), so check these and undo a wrong one: the account goes back to the Cox ID with its data.
              {moves.data?.requires_approval ? ' Approval is on: a move waits here until you approve it.' : ''}</p>
            {moves.isLoading ? <Skeleton className="h-32 w-full" /> : (<>
              {!!moves.data?.requests.length && (
                <div className="mb-4 space-y-2"><h3 className="text-[14px] font-bold">Waiting for your approval</h3>{moves.data.requests.map((r) => (
                  <div key={r.id} className="flex flex-wrap items-center gap-2 rounded-lg border border-line px-3 py-2 text-[13px]"><span className="min-w-0 flex-1 truncate"><b>{r.old_email}</b> to <b>{r.new_email}</b> <span className="text-ink-3">· {timeAgo(new Date(r.created_at * 1000).toISOString())} · {r.ip || 'unknown address'}</span></span>
                    <Button size="sm" variant="primary" onClick={() => act(async () => { await api(`/admin/users/move-requests/${r.id}/approve`, { method: 'POST' }); moves.refetch() }, 'Move approved')}>Approve</Button>
                    <Button size="sm" variant="ghost" onClick={() => act(async () => { await api(`/admin/users/move-requests/${r.id}/reject`, { method: 'POST', body: { reason: 'Not confirmed' } }); moves.refetch() }, 'Move rejected')}>Reject</Button></div>))}</div>
              )}
              {!moves.data?.moves.length ? <EmptyState icon={<CheckCircle2 />} title="No moves yet" body="Nobody has moved from a Cox ID to a Spectrum email." /> : (
                <ul className="divide-y divide-line rounded-xl border border-line">{moves.data.moves.map((m) => (
                  <li key={m.new_email} className="flex flex-wrap items-center gap-2 px-4 py-2.5 text-[13px]"><span className="min-w-0 flex-1 truncate"><b>{m.old_email}</b> to <b>{m.new_email}</b> <span className="text-ink-3">· {timeAgo(new Date(m.moved_at * 1000).toISOString())}{m.ip ? ` · ${m.ip}` : ''}</span></span>
                    {m.data !== 'done' && <span title={m.error || 'The Spectrum data follows at the next sign-in, or run bin/so move-repair'}><Badge tone="warn">data pending</Badge></span>}
                    <Button size="sm" variant="ghost" onClick={() => { if (window.confirm(`Undo the move? ${m.new_email} goes back to ${m.old_email}.`)) void act(async () => { await api('/admin/users/recent-moves/revert', { method: 'POST', body: { new_email: m.new_email } }); moves.refetch() }, 'Move undone') }}>Undo</Button></li>))}</ul>
              )}
            </>)}
          </div>
        )}
        {tab === 'bulk' && <BulkResetLinks users={users.data?.users || []} me={me?.email} />}
        {tab === 'onboard' && (
          <div className="p-5">
            <p className="mb-4 max-w-3xl text-[13.5px] text-ink-2">These people are listed in access_control.yaml but have no Studio account, so they could only sign in with email. Onboarding creates an active account that keeps their role and gives you a 72-hour activation link for each to set a password.</p>
            {legacy.isLoading ? <Skeleton className="h-32 w-full" /> : !legacy.data?.candidates.length ? <EmptyState icon={<CheckCircle2 />} title="Everyone is onboarded" body="No legacy-only users left." /> : (<>
              <ul className="mb-4 divide-y divide-line rounded-xl border border-line">{legacy.data.candidates.map((c) => (
                <li key={c.email}><label className="flex cursor-pointer items-center gap-3 px-4 py-2.5"><input type="checkbox" className="h-4 w-4 accent-[rgb(var(--brand-600))]" checked={pickLegacy.has(c.email)} onChange={() => { const n = new Set(pickLegacy); if (n.has(c.email)) n.delete(c.email); else n.add(c.email); setPickLegacy(n) }} />
                  <span className="flex-1"><b>{c.name}</b> <span className="text-ink-3">{c.email}</span></span><Badge tone={c.role === 'admin' ? 'navy' : 'brand'}>{c.role}</Badge></label></li>
              ))}</ul>
              <div className="flex gap-2"><Button size="sm" onClick={() => setPickLegacy(new Set(legacy.data!.candidates.map((c) => c.email)))}>Select all</Button>
                <Button variant="primary" icon={<UserPlus className="h-4 w-4" />} disabled={!pickLegacy.size} onClick={async () => {
                  try { const r = await api<{ results: any[] }>('/admin/users/onboard-legacy', { body: { emails: [...pickLegacy] } }); setOnboarded(r.results); setPickLegacy(new Set()); qc.invalidateQueries({ queryKey: ['admin-legacy'] }); refresh() } catch (e) { toast.error((e as Error).message) }
                }}>Onboard {pickLegacy.size}</Button></div>
            </>)}
            {onboarded && (
              <div className="mt-5 space-y-2"><h3 className="font-bold">Activation links (shown once - copy them now)</h3>{onboarded.map((r) => (
                <div key={r.email} className="flex flex-wrap items-center gap-2 rounded-lg border border-line px-3 py-2 text-[13px]"><span className="w-64 truncate font-semibold">{r.email}</span>
                  {r.ok ? <><code className="mono min-w-0 flex-1 truncate text-ink-2">{r.link}</code><Button size="sm" icon={<Copy className="h-3.5 w-3.5" />} onClick={async () => toast[(await copyText(r.link)) ? 'success' : 'error']('Link copied')}>Copy</Button></> : <span className="text-bad">{r.error}</span>}</div>
              ))}</div>
            )}
          </div>
        )}
        {tab === 'resets' && (
          <div className="p-5">{resets.isLoading ? <Skeleton className="h-24 w-full" /> : !resets.data?.requests.length ? <p className="text-[13px] text-ink-3">No reset requests in the last week.</p> : (
            <ul className="divide-y divide-line rounded-xl border border-line">{resets.data.requests.map((r) => <li key={r.email} className="flex items-center gap-3 px-4 py-2.5"><span className="flex-1 font-semibold">{r.email}</span><span className="text-[12.5px] text-ink-3">{timeAgo(r.ts)}</span><Button size="sm" icon={<KeyRound className="h-3.5 w-3.5" />} onClick={() => resetLink(r.email)}>Issue link</Button></li>)}</ul>
          )}</div>
        )}
        {tab === 'events' && (events.isLoading ? <div className="p-4"><Skeleton className="h-64 w-full" /></div> :
          <DataTable rows={events.data?.events || []} label="Events" dense rowKey={(e) => `${e.ts}${e.action}${e.email}${e.ip_address}`} columns={[
            { key: 't', header: 'When', sort: (e) => e.ts, cell: (e) => <span className="whitespace-nowrap text-[12.5px]">{fmtDate(e.ts)}</span> },
            { key: 'u', header: 'User', cell: (e) => e.email || <span className="text-ink-3">-</span> },
            { key: 'a', header: 'Event', sort: (e) => e.action, cell: (e) => <Badge tone={/FAIL|BLOCK|DENIED|BAD/.test(e.action) ? 'bad' : /SUCCESS|OK|APPROVED/.test(e.action) ? 'ok' : 'neutral'}>{e.action}</Badge> },
            { key: 'i', header: 'IP', cell: (e) => <span className="mono">{e.ip_address}</span> },
            { key: 'd', header: 'Details', cell: (e) => <span className="text-[12px] text-ink-3 line-clamp-1">{e.details}</span> },
          ]} />)}
      </Card>
      <ClaudeAllowance />
      <DecideModal state={decide} envs={envs} onClose={() => setDecide(null)} onDone={() => { setDecide(null); refresh() }} />
      <Drawer open={!!edit} onClose={() => setEdit(null)} title="Environment access" description={edit?.email}>
        {edit && <EnvRolesEditor user={edit} envs={envs} onSave={(v) => act(() => api(`/admin/users/${encodeURIComponent(edit.email)}/env-roles`, { method: 'PATCH', body: { env_roles: v || null } }), 'Access updated').then(() => setEdit(null))} />}
      </Drawer>
      <Modal open={!!link} onClose={() => setLink(null)} title="One-time reset link" description={`For ${link?.email} - valid for 15 minutes, works once.`}>
        <Textarea readOnly value={link?.link || ''} rows={3} className="font-mono text-[12px]" />
        <Button className="mt-3" variant="primary" icon={<Copy className="h-4 w-4" />} onClick={async () => toast[(await copyText(link!.link)) ? 'success' : 'error']('Link copied')}>Copy link</Button>
      </Modal>
    </div>
  )
}

// One-time reset links for many people at once - the easy way to move everyone
// from the old app: they open the link, choose a password and sign in.
function BulkResetLinks({ users, me }: { users: U[]; me?: string }) {
  const eligible = users.filter((u) => u.status !== 'disabled' && u.email !== me)
  const [pick, setPick] = useState<Set<string>>(new Set())
  const [find, setFind] = useState('')
  const [hours, setHours] = useState('72')
  const [busy, setBusy] = useState(false)
  const [out, setOut] = useState<{ results: any[]; expires_hours: number } | null>(null)
  const shown = eligible.filter((u) => !find || `${u.email} ${u.display_name}`.toLowerCase().includes(find.toLowerCase()))
  const toggle = (e: string) => { const n = new Set(pick); if (n.has(e)) n.delete(e); else n.add(e); setPick(n) }
  const ok = (out?.results || []).filter((r) => r.ok)
  const generate = async () => {
    setBusy(true)
    try { setOut(await api('/admin/users/reset-links', { body: { emails: [...pick], hours: Number(hours) } })); setPick(new Set()) } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }
  return (
    <div className="p-5" data-testid="bulk-reset">
      <p className="mb-4 max-w-3xl text-[13.5px] text-ink-2">Give people a link to choose their own password. Each link works once and stops working after the time you pick. Send each person only their own link, for example by Teams or email.</p>
      <div className="mb-3 flex flex-wrap items-end gap-2">
        <Input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find people" className="max-w-xs" aria-label="Find people to reset" />
        <Button size="sm" onClick={() => setPick(new Set(shown.map((u) => u.email)))} data-testid="bulk-select-all">Select all{find ? ' matching' : ''}</Button>
        <Button size="sm" onClick={() => setPick(new Set(eligible.filter((u) => !u.last_login).map((u) => u.email)))}>Never signed in</Button>
        {pick.size > 0 && <Button size="sm" variant="ghost" onClick={() => setPick(new Set())}>Clear</Button>}
        <div className="ml-auto"><Field label="Links last"><Segmented ariaLabel="Links last" value={hours} onChange={setHours} options={[{ value: '24', label: '1 day' }, { value: '72', label: '3 days' }, { value: '168', label: '7 days' }]} /></Field></div>
      </div>
      <ul className="mb-4 max-h-[340px] divide-y divide-line overflow-auto rounded-xl border border-line">{shown.map((u) => (
        <li key={u.email}><label className="flex cursor-pointer items-center gap-3 px-4 py-2.5">
          <input type="checkbox" className="h-4 w-4 accent-[rgb(var(--brand-600))]" checked={pick.has(u.email)} onChange={() => toggle(u.email)} aria-label={`Reset link for ${u.email}`} />
          <span className="flex-1"><b>{u.display_name}</b> <span className="text-ink-3">{u.email}</span></span>
          <span className="text-[12px] text-ink-3">{u.last_login ? `signed in ${timeAgo(u.last_login)}` : 'never signed in'}</span>
          <Badge tone={u.status === 'active' ? 'ok' : 'warn'}>{u.status}</Badge></label></li>
      ))}{!shown.length && <li className="px-4 py-3 text-[13px] text-ink-3">Nobody matches.</li>}</ul>
      <Button variant="primary" icon={<KeyRound className="h-4 w-4" />} disabled={!pick.size || busy} loading={busy} onClick={generate} data-testid="bulk-generate">Create {pick.size || ''} reset link{pick.size === 1 ? '' : 's'}</Button>
      {out && (
        <div className="mt-5" data-testid="bulk-results">
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <h3 className="font-bold">{ok.length} link{ok.length === 1 ? '' : 's'}, valid for {out.expires_hours / 24 >= 1 ? `${out.expires_hours / 24} day${out.expires_hours === 24 ? '' : 's'}` : `${out.expires_hours} hours`} - copy them now, they are shown once</h3>
            <div className="ml-auto flex gap-2">
              <Button size="sm" icon={<Copy className="h-3.5 w-3.5" />} onClick={async () => toast[(await copyText(ok.map((r) => `${r.email}\t${r.link}`).join('\n'))) ? 'success' : 'error']('All links copied')}>Copy all</Button>
              <Button size="sm" icon={<Download className="h-3.5 w-3.5" />} onClick={() => downloadCsv('reset_links', ['email', 'name', 'link', 'valid_hours'], ok.map((r) => [r.email, r.name, r.link, out.expires_hours]))} data-testid="bulk-csv">CSV</Button>
            </div>
          </div>
          <div className="space-y-1.5">{out.results.map((r) => (
            <div key={r.email} className="flex flex-wrap items-center gap-2 rounded-lg border border-line px-3 py-2 text-[13px]"><span className="w-64 truncate font-semibold">{r.email}</span>
              {r.ok ? <><code className="mono min-w-0 flex-1 truncate text-ink-2">{r.link}</code><Button size="sm" icon={<Copy className="h-3.5 w-3.5" />} onClick={async () => toast[(await copyText(r.link)) ? 'success' : 'error']('Link copied')}>Copy</Button></> : <span className="text-bad">{r.error}</span>}</div>
          ))}</div>
        </div>
      )}
    </div>
  )
}

// =========================================================================== Field registry & scanner

export function RegistryPage() {
  const qc = useQueryClient()
  const { user } = useAuth()
  const admin = user?.role === 'ADMIN'
  const { data: reg, isLoading } = useRegistry()
  const history = useQuery({ queryKey: ['scan-history'], queryFn: () => api<{ scans: any[] }>('/studio/scan/history') })
  const [fw, setFw] = useState<Fw>('eh')
  const [q, setQ] = useState('')
  const [tiers, setTiers] = useState<string[]>([])
  const [statuses, setStatuses] = useState<string[]>([])
  const [sections, setSections] = useState<string[]>([])
  const [edit, setEdit] = useState<RegField | null>(null)
  const [draft, setDraft] = useState<Partial<RegField>>({})
  const [scanOpen, setScanOpen] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [apply, setApply] = useState(true)
  const [files, setFiles] = useState<{ eh?: File; s3?: File }>({})
  const [report, setReport] = useState<any>(null)
  const fields = useMemo(() => (reg?.frameworks[fw].fields || []).filter((f) =>
    (!q || `${f.path} ${f.label}`.toLowerCase().includes(q.toLowerCase())) && (!tiers.length || tiers.includes(f.tier)) &&
    (!statuses.length || statuses.includes(f.status)) && (!sections.length || sections.includes(f.section))), [reg, fw, q, tiers, statuses, sections])
  const secs = reg?.frameworks[fw].sections || []
  const counts = useMemo(() => { const c: Record<string, number> = {}; (reg?.frameworks[fw].fields || []).forEach((f) => { c[f.status] = (c[f.status] || 0) + 1 }); return c }, [reg, fw])

  const runScan = async () => {
    setScanning(true)
    try {
      const fd = new FormData()
      fd.append('apply', String(apply))
      if (files.eh) fd.append('eh_source', files.eh)
      if (files.s3) fd.append('s3_source', files.s3)
      const r = await api<any>('/studio/scan', { form: fd })
      setReport(r)
      qc.invalidateQueries({ queryKey: ['registry'] }); qc.invalidateQueries({ queryKey: ['scan-history'] })
      toast.success(`Scan finished: ${r.changes} change(s)${r.applied ? ' applied' : ''}`)
    } catch (e) { toast.error((e as Error).message) } finally { setScanning(false) }
  }
  const saveField = async () => {
    if (!edit) return
    try { await api(`/studio/registry/${fw}/field`, { method: 'PATCH', query: { path: edit.path }, body: { changes: draft } }); toast.success('Field updated - forms use it right away'); setEdit(null); qc.invalidateQueries({ queryKey: ['registry'] }) } catch (e) { toast.error((e as Error).message) }
  }
  const cols: Column<RegField>[] = [
    { key: 'p', header: 'Key path', sort: (f) => f.path, cell: (f) => <div className="max-w-[360px]"><div className="truncate font-mono text-[12.5px] font-semibold">{f.path}</div><div className="truncate text-[12px] text-ink-3">{f.label}</div></div> },
    { key: 's', header: 'Section', sort: (f) => f.section, cell: (f) => <span className="text-[12.5px]">{secs.find((s) => s.id === f.section)?.label || f.section}</span> },
    { key: 't', header: 'Shown as', sort: (f) => f.tier, cell: (f) => <Badge tone={f.tier === 'major' ? 'brand' : 'neutral'}>{f.tier === 'major' ? 'essential' : 'advanced'}</Badge> },
    { key: 'st', header: 'Status', sort: (f) => f.status, cell: (f) => <Badge tone={f.status === 'active' ? 'ok' : f.status === 'deprecated' ? 'warn' : f.status === 'orphan' ? 'bad' : 'info'}>{f.status === 'available' ? 'supported, unused' : f.status}</Badge> },
    { key: 'u', header: 'Used by', sort: (f) => f.usage_pct ?? -1, cell: (f) => f.usage_pct == null ? <span className="text-ink-3">-</span> : <div className="flex items-center gap-2"><div className="h-1.5 w-16 overflow-hidden rounded-full bg-sunken"><div className="h-full bg-brand-500" style={{ width: `${f.usage_pct}%` }} /></div><span className="text-[12px] tabular text-ink-3">{Math.round(f.usage_pct)}%</span></div> },
    { key: 'd', header: 'Fills itself from', cell: (f) => f.derive ? <span className="mono text-ink-2 line-clamp-1">{f.derive}</span> : f.derive_fn ? <span className="mono">{f.derive_fn}()</span> : f.default !== undefined ? <span className="text-[12px] text-ink-3">default {JSON.stringify(f.default).slice(0, 30)}</span> : <span className="text-ink-3">-</span> },
  ]
  const last = history.data?.scans?.[0]
  return (
    <div>
      <PageHeader title="Field registry" description="Every config key the frameworks read, and how it is shown."
        actions={admin && <Button variant="primary" icon={<ScanSearch className="h-4 w-4" />} onClick={() => setScanOpen(true)} data-testid="scan-now">Scan now</Button>} />
      <div className="mb-5 grid gap-4 md:grid-cols-4">
        {[['Active', counts.active || 0, 'ok'], ['Supported, unused', counts.available || 0, 'info'], ['Deprecated', counts.deprecated || 0, 'warn'], ['Unknown to code', counts.orphan || 0, 'bad']].map(([l, v, t]) => (
          <Card key={l as string} className="p-4"><div className="text-[12.5px] font-semibold text-ink-3">{l}</div><div className={cn('mt-1 text-[26px] font-extrabold tabular', t === 'bad' && (v as number) > 0 && 'text-bad')}>{v as number}</div></Card>
        ))}
      </div>
      <Card className="mb-5 p-4 text-[13px] text-ink-2">
        <div className="flex flex-wrap items-center gap-2"><ScanSearch className="h-4 w-4 text-brand-600" /><b className="text-ink">Last scan:</b>
          {last ? <>{fmtDate(last.started_at)} by {last.triggered_by} - {last.changes} change(s){last.applied ? ', applied' : ', not applied'}{(last.errors || []).length > 0 && <Badge tone="bad">{last.errors.length} error(s)</Badge>}</> : 'never'}
          <span className="text-ink-3">· Scheduled daily at {(reg as any)?.scanner?.daily_at || '02:30'} · auto-apply {(reg as any)?.scanner?.auto_apply === false ? 'off' : 'on'}</span></div>
      </Card>
      <Card>
        <div className="flex flex-wrap items-center gap-2 border-b border-line p-3">
          <Segmented ariaLabel="Framework" value={fw} onChange={setFw} options={[{ value: 'eh', label: 'Exception handling' }, { value: 's3', label: 'Files export' }]} />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a key" className="max-w-xs" aria-label="Find a key" />
          <MultiSelect className="w-44" label="Shown" options={[{ value: 'major', label: 'Essential' }, { value: 'advanced', label: 'Advanced' }]} value={tiers} onChange={setTiers} />
          <MultiSelect className="w-48" label="Status" options={['active', 'available', 'deprecated', 'orphan'].map((v) => ({ value: v }))} value={statuses} onChange={setStatuses} />
          <MultiSelect className="w-52" label="Section" options={secs.map((s) => ({ value: s.id, label: s.label }))} value={sections} onChange={setSections} />
        </div>
        {isLoading ? <div className="p-4"><Skeleton className="h-64 w-full" /></div> :
          <DataTable rows={fields} columns={cols} rowKey={(f) => f.path} label="Fields" resetKey={`${fw}|${q}|${tiers}|${statuses}|${sections}`} onRowClick={admin ? (f) => { setEdit(f); setDraft({}) } : undefined} />}
      </Card>
      <Drawer open={!!edit} onClose={() => setEdit(null)} title="Edit field" description={<span className="font-mono">{edit?.path}</span>}
        footer={<><Button onClick={async () => { await api(`/studio/registry/${fw}/field`, { method: 'DELETE', query: { path: edit!.path } }); toast.success('Reset to the curated definition'); setEdit(null); qc.invalidateQueries({ queryKey: ['registry'] }) }}>Reset</Button><Button variant="primary" onClick={saveField}>Save</Button></>}>
        {edit && (
          <div className="space-y-4">
            <Field label="Label"><Input defaultValue={edit.label} onChange={(e) => setDraft({ ...draft, label: e.target.value })} /></Field>
            <Field label="Help text"><Textarea defaultValue={edit.help} onChange={(e) => setDraft({ ...draft, help: e.target.value })} rows={3} /></Field>
            <div className="grid grid-cols-2 gap-4">
              <Field label="Shown as"><Select defaultValue={edit.tier} onChange={(e) => setDraft({ ...draft, tier: e.target.value as any })}><option value="major">Essential</option><option value="advanced">Advanced</option></Select></Field>
              <Field label="Status"><Select defaultValue={edit.status} onChange={(e) => setDraft({ ...draft, status: e.target.value as any })}>{['active', 'available', 'deprecated', 'orphan'].map((s) => <option key={s}>{s}</option>)}</Select></Field>
              <Field label="Section"><Select defaultValue={edit.section} onChange={(e) => setDraft({ ...draft, section: e.target.value })}>{secs.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}</Select></Field>
              <Field label="Default (JSON)"><Input defaultValue={edit.default !== undefined ? JSON.stringify(edit.default) : ''} onChange={(e) => { try { setDraft({ ...draft, default: e.target.value ? JSON.parse(e.target.value) : undefined }) } catch { /* keep typing */ } }} className="font-mono text-[13px]" /></Field>
            </div>
            <Field label="Derivation template" hint="{path}, {$entity}, filters: lower, upper, strip_suffix:X, map:A=x,M=y, rstrip:/ - {{ }} for literal braces"><Input defaultValue={edit.derive} onChange={(e) => setDraft({ ...draft, derive: e.target.value || undefined })} className="font-mono text-[13px]" /></Field>
            {edit.code_ref && <p className="text-[12px] text-ink-3">Read by the framework at {edit.code_ref}</p>}
          </div>
        )}
      </Drawer>
      <Modal open={scanOpen} onClose={() => { setScanOpen(false); setReport(null) }} size="lg" title="Scan the frameworks" description="Reads every stored config and (when configured or uploaded) the framework Python files, then adds new keys and retires removed ones."
        footer={!report && <><Button onClick={() => setScanOpen(false)}>Cancel</Button><Button variant="primary" icon={<ScanSearch className="h-4 w-4" />} loading={scanning} onClick={runScan}>Run scan</Button></>}>
        {!report ? (
          <div className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              {(['eh', 's3'] as const).map((k) => (
                <Field key={k} label={`${k === 'eh' ? 'EH' : 'Ora2S3'} framework .py (optional)`} hint="Uses the configured path when empty">
                  <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-dashed border-line px-3 py-2.5 text-[13px] text-ink-2 hover:border-brand-500"><Upload className="h-4 w-4" />{files[k]?.name || 'Choose file'}<input type="file" accept=".py" className="hidden" onChange={(e) => setFiles({ ...files, [k]: e.target.files?.[0] })} /></label>
                </Field>
              ))}
            </div>
            <Switch checked={apply} onChange={setApply} label="Apply changes to the registry right away" />
          </div>
        ) : (
          <div className="space-y-4">
            <p className="text-[13.5px]"><b>{report.changes}</b> change(s) in {report.duration_ms} ms{report.applied ? ' - applied.' : ' - not applied.'}</p>
            {(report.errors || []).map((e: string) => <p key={e} className="rounded-lg bg-bad/10 px-3 py-1.5 text-[12.5px] text-bad">{e}</p>)}
            {(['eh', 's3'] as const).map((k) => { const d = report.frameworks[k]; return (
              <div key={k} className="rounded-xl border border-line p-3">
                <div className="mb-2 font-bold">{k === 'eh' ? 'Exception handling' : 'Files export'} <span className="font-normal text-ink-3">· {d.configs_scanned} configs · {d.code_scanned ? `${d.code_keys} keys in code` : 'code not scanned'}</span></div>
                {d.added.length ? <div className="mb-1 text-[12.5px]"><b className="text-ok">Added</b> {d.added.map((a: any) => <code key={a.path} className="mono mr-2">{a.path}</code>)}</div> : null}
                {d.retired.length ? <div className="mb-1 text-[12.5px]"><b className="text-warn">Retired</b> {d.retired.map((a: any) => <code key={a.path} className="mono mr-2">{a.path}</code>)}</div> : null}
                {!d.added.length && !d.retired.length && !d.revived.length && <p className="text-[12.5px] text-ink-3">Registry already matches.</p>}
              </div>
            ) })}
          </div>
        )}
      </Modal>
    </div>
  )
}

// =========================================================================== Audit log

// usage-analytics-v1: usage analytics + audit trail live in AuditPages.tsx
export { AuditLogPage } from './AuditPages'

// =========================================================================== Connections

export function ConnectionsPage() {
  const { envs } = useEnv()
  const [results, setResults] = useState<Record<string, { status: string; error?: string }>>({})
  const test = async (env: string, connection: string) => {
    setResults((r) => ({ ...r, [`${env}/${connection}`]: { status: 'TESTING' } }))
    try { const r = await api<any>('/metadata/test-connection', { method: 'POST', query: { env, connection }, env }); setResults((x) => ({ ...x, [`${env}/${connection}`]: r })) }
    catch (e) { setResults((x) => ({ ...x, [`${env}/${connection}`]: { status: 'FAIL', error: (e as Error).message } })) }
  }
  return (
    <div>
      <PageHeader title="Connections" description="Oracle connections per environment. Passwords are never shown." />
      <p data-testid="storage-statement" className="-mt-2 mb-4 text-[12.5px] text-ink-3">Learned data is stored on this server only; PROD and QA databases are read-only.</p>
      <div className="space-y-5">
        {Object.entries(envs).map(([env, info]) => (
          <Card key={env}>
            <CardHeader icon={<Network className="h-4 w-4" />} title={<span className="flex items-center gap-2">{info.label}<span className={cn('chip ring-1 ring-inset', envTone(env).chip)}>{env}</span>{!info.accessible && <Badge tone="neutral">no access</Badge>}</span>} />
            <div className="overflow-x-auto px-5 pb-5">
              <table className="w-full text-[13px]">
                <thead><tr className="border-b border-line text-left text-[12px] text-ink-3">{['Connection', 'Holds configs', 'Host / service', 'Schemas', ''].map((h) => <th key={h} className="py-2 pr-4 font-semibold">{h}</th>)}</tr></thead>
                <tbody>{info.connections.map((c) => { const r = results[`${env}/${c.name}`]; return (
                  <tr key={c.name} className="border-b border-line last:border-0">
                    <td className="py-2.5 pr-4"><div className="font-mono font-semibold">{c.name}</div><div className="text-[12px] text-ink-3">{c.label}</div></td>
                    <td className="pr-4">{c.is_metadata ? <Badge tone="brand">metadata DB</Badge> : <span className="text-ink-3">data only</span>}</td>
                    <td className="pr-4 font-mono text-[12px] text-ink-2">{c.host ? `${c.host}:${c.port}/${c.service_name}` : info.accessible ? 'TNS descriptor' : 'hidden'}</td>
                    <td className="pr-4"><div className="flex flex-wrap gap-1">{c.schemas.slice(0, 12).map((s) => <Badge key={s} tone="neutral">{s}</Badge>)}{c.schemas.length > 12 && <Badge tone="neutral">+{c.schemas.length - 12} more</Badge>}</div>
                      {c.all_schemas && <div className="mt-1 text-[12px] text-ink-3" data-testid="schemas-all">All schemas this account can read (service account)</div>}
                      {c.schemas_note && <div className="mt-1 text-[12px] text-warn" data-testid="schemas-note">{c.schemas_note}</div>}
                      {c.privileged_warning && <div className="mt-1 text-[12px] text-bad" data-testid="schemas-privileged">{c.privileged_warning}</div>}</td>
                    <td className="text-right">
                      {info.accessible && <Button size="sm" icon={<PlugZap className="h-3.5 w-3.5" />} loading={r?.status === 'TESTING'} onClick={() => test(env, c.name)}>Test</Button>}
                      {r && r.status !== 'TESTING' && <div className={cn('mt-1 text-[12px]', r.status === 'OK' ? 'text-ok' : 'text-bad')}>{r.status === 'OK' ? 'Connected' : r.error}</div>}
                    </td>
                  </tr>
                ) })}</tbody>
              </table>
            </div>
          </Card>
        ))}
      </div>
    </div>
  )
}
