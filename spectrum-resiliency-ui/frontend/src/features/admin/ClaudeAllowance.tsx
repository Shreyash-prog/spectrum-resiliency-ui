// Admin only: each person's Claude usage this month (tokens and dollars) and the monthly dollar limit that is enforced for them.
// People themselves see tokens and a percent of their allowance and never a dollar amount (the server strips the dollar fields).
import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { Button, Card, CardHeader, Input, Skeleton } from '@/components/ui/core'
import { fmtTokens, tokenBreakdown, useClaudeBudget, type ClaudeBudgetResp } from '@/features/so/analysisSources'

const usd = (n: number) => `$${n.toFixed(2)}`

export function ClaudeAllowance() {
  const q = useClaudeBudget('admin')
  const qc = useQueryClient()
  const b = q.data
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [newUser, setNewUser] = useState('')
  const save = useMutation({
    mutationFn: (v: { email: string; usd: number }) => api<ClaudeBudgetResp>('/copilot/budget', { method: 'PUT', body: { budget_usd: v.usd, ...(v.email ? { email: v.email } : {}) } }),
    onSuccess: (d, v) => { qc.setQueryData(['copilot-budget', 'admin'], d); qc.invalidateQueries({ queryKey: ['copilot-budget'], exact: true }); setDraft((x) => Object.fromEntries(Object.entries(x).filter(([k]) => k !== v.email))); toast.success(v.email === '*default*' ? 'Default limit saved' : v.email ? `Limit saved for ${v.email}` : 'Team limit saved') },
    onError: (e) => toast.error((e as Error).message),
  })
  if (!b?.is_admin) return null
  const max = b.max_budget_usd ?? 0
  const ok = (s: string) => s !== '' && Number.isFinite(Number(s)) && Number(s) >= 0 && Number(s) <= max
  const edit = (email: string, current: number) => {
    const val = draft[email] ?? String(current)
    return (
      <form className="flex items-center gap-1.5" onSubmit={(e) => { e.preventDefault(); if (ok(val)) save.mutate({ email, usd: Number(val) }) }}>
        <span aria-hidden>$</span>
        <Input type="number" min={0} max={max} step="1" aria-label={`Monthly limit in US dollars for ${email === '*default*' ? 'everyone without their own' : email || 'the team'}`} value={val}
          onChange={(e) => setDraft((x) => ({ ...x, [email]: e.target.value }))} className="h-8 w-24 px-1.5 text-[12px]" />
        <Button type="submit" size="sm" variant="primary" disabled={!ok(val) || draft[email] === undefined} loading={save.isPending && save.variables?.email === email}>Save</Button>
      </form>)
  }
  return (
    <Card className="mt-4" data-testid="claude-allowance">
      <CardHeader title="Claude allowance" description={`Monthly limits in US dollars, enforced on the server. People see only tokens and a percent of their allowance. Ceiling ${usd(max)}. ${b.scope === 'org' ? 'The whole team shares one pool.' : 'Each person has their own.'}`} />
      <div className="space-y-3 p-4 text-[13px]">
        <div className="flex flex-wrap items-center gap-3"><span className="text-ink-2">{b.scope === 'org' ? 'Team pool' : 'Default for everyone'}</span>
          {b.scope === 'org' ? edit('', b.budget_usd ?? 0) : edit('*default*', b.default_budget_usd ?? 0)}</div>
        {b.scope === 'user' && (
          <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); const em = newUser.trim().toLowerCase(); if (em) { save.mutate({ email: em, usd: b.default_budget_usd ?? 0 }); setNewUser('') } }}>
            <Input aria-label="Email of the person to give their own limit" placeholder="name@company.com" value={newUser} onChange={(e) => setNewUser(e.target.value)} className="h-8 w-64 text-[12px]" />
            <Button type="submit" size="sm" disabled={!newUser.trim()}>Give own limit</Button>
          </form>)}
        {q.isLoading ? <Skeleton className="h-24 w-full" /> : (
          <div className="overflow-x-auto"><table className="w-full min-w-[640px] text-left text-[12.5px]">
            <thead className="text-ink-3"><tr><th className="py-1.5 pr-3 font-semibold">Person</th><th className="pr-3 font-semibold">Tokens this month</th><th className="pr-3 font-semibold">Spent</th><th className="pr-3 font-semibold">Of allowance</th><th className="font-semibold">Monthly limit</th></tr></thead>
            <tbody>{(b.by_user || []).map((u) => (
              <tr key={u.actor} className="border-t border-line align-middle">
                <td className="py-1.5 pr-3">{u.actor}{u.has_own_limit && <span className="ml-1.5 text-[11px] text-ink-3">own limit</span>}</td>
                <td className="pr-3 tabular" title={tokenBreakdown(u.tokens)}>{fmtTokens(u.tokens.total)}</td>
                <td className="pr-3 tabular">{usd(u.cost_usd)}</td>
                <td className="pr-3 tabular">{Math.round(u.percent)}%</td>
                <td>{b.scope === 'user' ? edit(u.actor, u.limit_usd) : <span className="tabular">{usd(u.limit_usd)}</span>}</td>
              </tr>))}
              {!(b.by_user || []).length && <tr><td colSpan={5} className="py-3 text-ink-3">No Claude use recorded this month.</td></tr>}</tbody>
          </table></div>)}
      </div>
    </Card>
  )
}
