import { setPersistUser } from '@/lib/persistentState'
import { setServerUtcOffset } from '@/lib/utils'
import { clearSavedPageData } from '@/lib/savedData'
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { stopBridge } from './gleanBridge'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { api, ApiError, setMoveRequiredHandler, setUnauthorizedHandler, store, USER_KEY } from './api'

export type Role = 'VIEWER' | 'EDITOR' | 'ADMIN'
export type Me = {
  email: string
  name: string
  role: Role
  env_roles?: string | null
  permissions: string[]
  env_access: Record<string, Role | ''>
  legacy?: boolean
  must_change_password?: boolean
  needs_migration?: boolean            // the account is due to move to its Spectrum email: the move step comes before anything else
  session_expires_at?: number
  session_minutes?: number
}

/** A Cox-ID sign-in on an account that must move to its Spectrum email (no session yet). */
export type MoveRequired = { code: 'MIGRATE'; ticket: string; old_email: string; name: string; domains: string[]; suggested: string; message: string }
export type LoginResult = { mustChange: boolean; migrate?: MoveRequired }
/** A signed-in account that is due to move asks for its move step (the same single-use ticket a Cox-ID sign-in gets). */
export const startMove = () => api<MoveRequired>('/auth/migrate-start', { method: 'POST', body: {} })

type AuthCtx = {
  user: Me | null
  loading: boolean
  expiresAt: number | null
  login: (email: string, password: string) => Promise<LoginResult>
  completeMove: (ticket: string, email: string, password: string) => Promise<void>
  logout: (reason?: string) => void
  refresh: () => Promise<void>
  renew: () => Promise<void>
  roleIn: (env: string) => Role | ''
  can: (perm: 'read' | 'create' | 'update' | 'delete' | 'view_audit' | 'manage_users', env: string) => boolean
  acceptToken: (token: string) => void
  expired: boolean
}

const Ctx = createContext<AuthCtx | null>(null)
const RANK: Record<string, number> = { VIEWER: 1, EDITOR: 2, ADMIN: 3 }
const PERM_MIN: Record<string, number> = { read: 1, create: 2, update: 2, delete: 2, view_audit: 2, manage_users: 3 }
export const RENEW_WINDOW_MS = 15 * 60 * 1000          // the session timer shows (and Renew works) only in the last 15 minutes
const WARN_BEFORE_MS = RENEW_WINDOW_MS

export function tokenExpiry(token: string | null): number | null {
  if (!token) return null
  try {
    const payload = JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')))
    return typeof payload.exp === 'number' ? payload.exp * 1000 : null
  } catch {
    return null
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate()
  const [user, setUser] = useState<Me | null>(null)
  const [loading, setLoading] = useState(true)
  const [expiresAt, setExpiresAt] = useState<number | null>(null)
  // Spectrum One: the session is an HttpOnly cookie, so the page learns about it from /auth/me.
  const [expired, setExpired] = useState(() => {
    store.set(USER_KEY, null)          // older builds cached the user + token in localStorage: clear them
    if (store.get('rs_signed_out') === 'expired') { store.set('rs_signed_out', null); return true }
    return false
  })
  const warned = useRef(false)

  const logout = useCallback((reason?: string) => {
    stopBridge()                     // forget this user's bridge key
    clearSavedPageData()             // everything the person had in progress or typed on a page goes with the session
    // what the person had running on the server stops and their finished jobs are forgotten, then the session ends
    api('/jobs/clear', { method: 'POST', body: {} }).catch(() => undefined).finally(() => { api('/auth/logout', { method: 'POST' }).catch(() => undefined) })
    store.setToken(null)
    store.set(USER_KEY, null)
    setUser(null)
    setExpiresAt(null)
    warned.current = false
    store.set('rs_signed_out', reason === 'expired' ? 'expired' : null)
    navigate(reason ? `/login?reason=${encodeURIComponent(reason)}` : '/login', { replace: true })
  }, [navigate])

  const refresh = useCallback(async () => {
    try {
      const me = await api<Me>('/auth/me')
      if (me.session_expires_at) setExpiresAt(me.session_expires_at * 1000)
      setServerUtcOffset((me as any).server_utc_offset_min)       // database timestamps carry no zone: see lib/utils timeAgo
      store.setToken('cookie')
      setExpired(false)
      store.set('rs_signed_out', null)
      me.role = (me.role || 'VIEWER').toUpperCase() as Role
      void setPersistUser(String((me as any).email || ''))      // before the state change, so pages that mount next already find this person's saved work
      setUser(me)
    } catch (e) {
      if ((e as { status?: number }).status === 401) {
        store.setToken(null)
        clearSavedPageData()         // no valid session (expired, or the cookie is gone): results and typed text saved for it must not stay readable in this browser
      }
      setUser(null)
    } finally {
      setLoading(false)
    }
  }, [])

  const acceptToken = useCallback((token: string) => {
    // the server now sets the session cookie itself; a token in a response body (old servers) is not stored
    store.setToken(token || 'cookie')
    warned.current = false
  }, [])

  const login = useCallback(async (email: string, password: string): Promise<LoginResult> => {
    let res: { token?: string; must_change_password?: boolean; session_expires_at?: number }
    try {
      res = await api<{ token?: string; must_change_password?: boolean; session_expires_at?: number }>('/auth/login', { body: { email, password } })
    } catch (e) {
      const d = e instanceof ApiError ? (e.detail as MoveRequired | undefined) : undefined
      if (e instanceof ApiError && e.status === 409 && d && d.code === 'MIGRATE') return { mustChange: false, migrate: d }
      throw e
    }
    acceptToken(res.token || 'cookie')
    if (res.session_expires_at) setExpiresAt(res.session_expires_at * 1000)
    await refresh()
    return { mustChange: !!res.must_change_password }
  }, [acceptToken, refresh])

  const completeMove = useCallback(async (ticket: string, email: string, password: string) => {
    const res = await api<{ token?: string; session_expires_at?: number }>('/auth/migrate', { body: { ticket, new_email: email, new_password: password } })
    acceptToken(res.token || 'cookie')
    if (res.session_expires_at) setExpiresAt(res.session_expires_at * 1000)
    await refresh()
  }, [acceptToken, refresh])

  useEffect(() => {
    setMoveRequiredHandler(() => refresh())       // a 428 from any call: read /auth/me again, which flags the move and sends the person to it
    return () => setMoveRequiredHandler(null)
  }, [refresh])

  useEffect(() => {
    setUnauthorizedHandler((msg) => {
      if (!store.token()) return
      store.setToken(null)
      toast.error(msg || 'Your session ended - please sign in again')
      logout('expired')
    })
    refresh()
  }, [logout, refresh])

  const renew = useCallback(async () => {
    const r = await api<{ session_expires_at?: number }>('/auth/renew', { body: {} })
    if (r.session_expires_at) { setExpiresAt(r.session_expires_at * 1000); warned.current = false }
  }, [])

  // Session clock: warn 15 minutes before the 6-hour session ends, then sign out.
  useEffect(() => {
    if (!expiresAt) return
    const tick = () => {
      const left = expiresAt - Date.now()
      if (left <= 0) {
        toast.message('Your 6-hour session has ended', { description: 'Please sign in again.' })
        logout('expired')
      } else if (left <= WARN_BEFORE_MS && !warned.current) {
        warned.current = true
        toast.warning(`Session ends in ${Math.ceil(left / 60000)} minutes`, {
          description: 'Renew it now to keep working without signing in again.',
          duration: 20000,
          action: { label: 'Renew session', onClick: () => { void renew().then(() => toast.success('Session renewed')).catch((e) => toast.error((e as Error).message)) } },
        })
      }
    }
    tick()
    const id = window.setInterval(tick, 15000)
    return () => window.clearInterval(id)
  }, [expiresAt, logout, renew])

  // Pick up role / access changes made by an admin without a re-login.
  useEffect(() => {
    if (!user) return
    const id = window.setInterval(() => { refresh() }, 5 * 60 * 1000)
    return () => window.clearInterval(id)
  }, [user, refresh])

  const value = useMemo<AuthCtx>(() => ({
    user, loading, expiresAt, login, completeMove, logout, refresh, renew, acceptToken, expired,
    roleIn: (env) => (user?.env_access?.[env] || '') as Role | '',
    can: (perm, env) => {
      const role = user?.env_access?.[env]
      return !!role && RANK[role] >= PERM_MIN[perm]
    },
  }), [user, loading, expiresAt, login, completeMove, logout, refresh, renew, acceptToken, expired])

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useAuth() {
  const c = useContext(Ctx)
  if (!c) throw new Error('useAuth outside AuthProvider')
  return c
}
