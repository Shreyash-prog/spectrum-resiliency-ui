import { lazy, Suspense, useEffect, useRef, type ReactNode } from 'react'
import { createBrowserRouter, Navigate, Outlet, RouterProvider, useLocation, useSearchParams } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Toaster } from 'sonner'
import { AuthProvider, useAuth } from '@/lib/auth'
import { hydrate, watch as watchQueries } from '@/lib/queryPersist'
import { EnvProvider } from '@/lib/env'
import { SignInPage } from '@/features/spectrum/SignInPage'
import { WorkspacesPage } from '@/features/spectrum/WorkspacesPage'
import { AreaShell } from '@/features/spectrum/AreaShell'
import { Button, EmptyState, Skeleton } from '@/components/ui/core'
import { ChangePasswordPage, ForgotPasswordPage, ResetPasswordPage, SignupPage } from '@/features/auth/AuthPages'
import { Compass } from 'lucide-react'

const DesignSystemPage = lazy(() => import('@/features/so/DesignSystem'))
const DashboardPage = lazy(() => import('@/features/dashboard/Dashboard').then((m) => ({ default: m.DashboardPage })))
const ConfigListPage = lazy(() => import('@/features/configs/ConfigList').then((m) => ({ default: m.ConfigListPage })))
const ConfigEditorPage = lazy(() => import('@/features/configs/ConfigEditor').then((m) => ({ default: m.ConfigEditorPage })))
const MultiCreatePage = lazy(() => import('@/features/configs/MultiCreate').then((m) => ({ default: m.MultiCreatePage })))
const SqlStudioPage = lazy(() => import('@/features/configs/SqlStudio').then((m) => ({ default: m.SqlStudioPage })))
const AiGeneratePage = lazy(() => import('@/features/configs/AiGenerate').then((m) => ({ default: m.AiGeneratePage })))
const BulkUpdatePage = lazy(() => import('@/features/configs/BulkUpdate').then((m) => ({ default: m.BulkUpdatePage })))
const ComparePage = lazy(() => import('@/features/configs/Compare').then((m) => ({ default: m.ComparePage })))
const PipelinePage = lazy(() => import('@/features/configs/Pipeline').then((m) => ({ default: m.PipelinePage })))
const DqTrendingPage = lazy(() => import('@/features/dq/DqPages').then((m) => ({ default: m.DqTrendingPage })))
const LoadTrendingPage = lazy(() => import('@/features/dq/DqPages').then((m) => ({ default: m.LoadTrendingPage })))
const DataComparePage = lazy(() => import('@/features/dq/DataCompare').then((m) => ({ default: m.DataComparePage })))
const AuditInsightsPage = lazy(() => import('@/features/dq/DqPages').then((m) => ({ default: m.AuditInsightsPage })))
const AiReliabilityPage = lazy(() => import('@/features/ai/AiPages').then((m) => ({ default: m.AiReliabilityPage })))
const S2tmPage = lazy(() => import('@/features/ai/AiPages').then((m) => ({ default: m.S2tmPage })))
const UsersPage = lazy(() => import('@/features/admin/AdminPages').then((m) => ({ default: m.UsersPage })))
const RegistryPage = lazy(() => import('@/features/admin/AdminPages').then((m) => ({ default: m.RegistryPage })))
const AuditLogPage = lazy(() => import('@/features/admin/AdminPages').then((m) => ({ default: m.AuditLogPage })))
const so = () => import('@/features/so/CommandCenter')
const CommandCenterPage = lazy(() => so().then((m) => ({ default: m.CommandCenterPage })))
const ProductsPage = lazy(() => import('@/features/so/Products').then((m) => ({ default: m.ProductsPage })))
const ProductDetailPage = lazy(() => import('@/features/so/Products').then((m) => ({ default: m.ProductDetailPage })))
const IncidentsPage = lazy(() => import('@/features/so/Incidents').then((m) => ({ default: m.IncidentsPage })))
const IncidentWorkspace = lazy(() => import('@/features/so/Incidents').then((m) => ({ default: m.IncidentWorkspace })))
const LineagePage = lazy(() => import('@/features/so/Lineage').then((m) => ({ default: m.LineagePage })))
const SkillsPage = lazy(() => import('@/features/so/SkillsPage').then((m) => ({ default: m.SkillsPage })))
const CopilotPage = lazy(() => import('@/features/so/Copilot').then((m) => ({ default: m.CopilotPage })))
const gov = () => import('@/features/so/Govern')
const ApprovalsPage = lazy(() => gov().then((m) => ({ default: m.ApprovalsPage })))
const ReportsPage = lazy(() => gov().then((m) => ({ default: m.ReportsPage })))
const SystemHealthPage = lazy(() => gov().then((m) => ({ default: m.SystemHealthPage })))
const AuditTrailPage = lazy(() => gov().then((m) => ({ default: m.AuditTrailPage })))
const SqlAnalysisPage = lazy(() => gov().then((m) => ({ default: m.SqlAnalysisPage })))
const MyWorkspacePage = lazy(() => gov().then((m) => ({ default: m.MyWorkspacePage })))
const ExceptionFlowPage = lazy(() => import('@/features/experience/modules/ExceptionFlow').then((m) => ({ default: m.ExceptionFlowPage })))
const ExportsPage = lazy(() => import('@/features/experience/modules/Exports').then((m) => ({ default: m.ExportsPage })))
const VolumesPage = lazy(() => import('@/features/experience/modules/Volumes').then((m) => ({ default: m.VolumesPage })))
const ReliabilityMapPage = lazy(() => import('@/features/experience/modules/ReliabilityMap').then((m) => ({ default: m.ReliabilityMapPage })))
const ConnectionsPage = lazy(() => import('@/features/admin/AdminPages').then((m) => ({ default: m.ConnectionsPage })))

// Fetch every page's code once the browser is idle, so moving between pages never waits on a download.
const PAGE_CHUNKS = [() => import('@/features/admin/AdminPages'), () => import('@/features/ai/AiPages'), () => import('@/features/configs/BulkUpdate'), () => import('@/features/configs/Compare'), () => import('@/features/configs/ConfigEditor'), () => import('@/features/configs/ConfigList'), () => import('@/features/configs/MultiCreate'), () => import('@/features/configs/Pipeline'), () => import('@/features/configs/SqlStudio'), () => import('@/features/dashboard/Dashboard'), () => import('@/features/dq/DqPages'), () => import('@/features/so/CommandCenter'), () => import('@/features/so/Incidents'), () => import('@/features/so/Products'), () => import('@/features/so/Govern')]
// Loading and running a page's code is main-thread work, so it must never share a moment with the sign-in -> cards hand-over or
// a card opening (that is what made those hitch): wait until the transition is over (motion.ts marks it busy), then take one
// chunk per idle slot, and stop to wait again if a transition starts.
function prefetchPages() {
  const w = window as unknown as { requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => void; __soBusyUntil?: number }
  const idle = (cb: () => void) => { if (w.requestIdleCallback) w.requestIdleCallback(cb, { timeout: 2500 }); else setTimeout(cb, 300) }
  let i = 0
  const next = () => {
    if (i >= PAGE_CHUNKS.length) return
    const wait = (w.__soBusyUntil || 0) - performance.now()
    if (wait > 0 || document.hidden) { setTimeout(next, Math.max(400, wait + 200)); return }
    const load = PAGE_CHUNKS[i++]
    load().catch(() => undefined).finally(() => setTimeout(() => idle(next), 250))
  }
  setTimeout(() => idle(next), 3500)
}

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 30_000, refetchOnWindowFocus: false, retry: (n, e) => n < 1 && !String((e as Error).message).match(/40[134]/) } },
})

function Loading() {
  return <div className="space-y-4"><Skeleton className="h-10 w-72" /><Skeleton className="h-40 w-full" /><Skeleton className="h-72 w-full" /></div>
}

function Providers() {
  return (
    <AuthProvider>
      <EnvProvider>
        <Outlet />
      </EnvProvider>
    </AuthProvider>
  )
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { user, loading, expired } = useAuth()
  const loc = useLocation()
  const signedIn = !!user
  useEffect(() => { if (signedIn) prefetchPages() }, [signedIn])
  // last-known answers go back into the cache BEFORE the pages ask, so they paint at once and refetch in the background
  const hydratedFor = useRef('')
  if (user?.email && hydratedFor.current !== user.email) { hydratedFor.current = user.email; hydrate(queryClient, user.email) }
  useEffect(() => (user?.email ? watchQueries(queryClient, user.email) : undefined), [user?.email])
  if (loading) return <div className="grid min-h-screen place-items-center"><Skeleton className="h-12 w-48" /></div>
  if (!user) return <Navigate to={`/login?${expired ? 'reason=expired&' : ''}next=${encodeURIComponent(loc.pathname + loc.search)}`} replace />
  if (user.needs_migration) return <Navigate to={`/login?move=1&next=${encodeURIComponent(loc.pathname + loc.search)}`} replace />
  if (user.must_change_password && loc.pathname !== '/change-password') return <Navigate to="/change-password" replace />
  return <>{children}</>
}

function RequireAdmin({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  if (user?.role !== 'ADMIN') return <EmptyState title="Administrators only" body="Ask an administrator if you need access to this page." />
  return <>{children}</>
}

function LegacyEdit({ fw }: { fw: 'eh' | 's3' }) {
  const [sp] = useSearchParams()
  return sp.get('w') ? <Navigate to={`/configs/${fw}/edit?${sp.toString()}`} replace /> : <Navigate to={`/configs/${fw}`} replace />
}

function NotFound() {
  return <EmptyState icon={<Compass />} title="This page moved or doesn't exist" body="Bookmarks from the previous Studio redirect automatically; this one didn't match." action={<Button variant="primary" onClick={() => (window.location.href = '/')}>Back to all workspaces</Button>} />
}

const page = (el: ReactNode) => <Suspense fallback={<Loading />}>{el}</Suspense>

const router = createBrowserRouter([
  {
    element: <Providers />,
    children: [
      { path: '/login', element: <SignInPage /> },
      { path: '/', element: <RequireAuth><WorkspacesPage /></RequireAuth> },
      { path: '/workspaces', element: <Navigate to="/" replace /> },
      { path: '/signup', element: <SignupPage /> },
      { path: '/forgot-password', element: <ForgotPasswordPage /> },
      { path: '/reset-password', element: <ResetPasswordPage /> },
      { path: '/change-password', element: <RequireAuth><ChangePasswordPage /></RequireAuth> },
      {
        element: <RequireAuth><AreaShell /></RequireAuth>,
        children: [
          { path: '/horizon', element: page(<CommandCenterPage />) },
          { path: '/workspace', element: page(<MyWorkspacePage />) },
          { path: '/products', element: page(<ProductsPage />) },
          { path: '/products/:id', element: page(<ProductDetailPage />) },
          { path: '/incidents', element: page(<IncidentsPage />) },
          { path: '/incidents/:id', element: page(<IncidentWorkspace />) },
          { path: '/lineage', element: page(<LineagePage />) },
          { path: '/investigate/sql', element: page(<SqlAnalysisPage />) },
          { path: '/intelligence/analyst', element: page(<CopilotPage />) },
          { path: '/intelligence/skills', element: page(<SkillsPage />) },
          { path: '/intelligence/copilot', element: <Navigate to="/intelligence/analyst" replace /> },
          { path: '/command-center', element: <Navigate to="/horizon" replace /> },
          { path: '/intelligence/reports', element: page(<ReportsPage />) },
          { path: '/govern/design', element: page(<DesignSystemPage />) },
          { path: '/govern/approvals', element: page(<ApprovalsPage />) },
          { path: '/govern/audit', element: page(<AuditTrailPage />) },
          { path: '/govern/health', element: page(<SystemHealthPage />) },
          { path: '/monitor/exceptions', element: page(<ExceptionFlowPage />) },
          { path: '/monitor/exports', element: page(<ExportsPage />) },
          { path: '/monitor/volumes', element: page(<VolumesPage />) },
          { path: '/intelligence/reliability', element: page(<ReliabilityMapPage />) },
          { path: '/monitor/health', element: <Navigate to="/horizon" replace /> },
          { path: '/investigate/incident', element: <Navigate to="/incidents" replace /> },
          { path: '/copilot', element: <Navigate to="/intelligence/analyst" replace /> },
          { path: '/reports', element: <Navigate to="/intelligence/reports" replace /> },
          { path: '/dashboard', element: page(<DashboardPage />) },
          { path: '/configs/:fw', element: page(<ConfigListPage />) },
          { path: '/configs/:fw/new', element: page(<ConfigEditorPage />) },
          { path: '/configs/:fw/edit', element: page(<ConfigEditorPage />) },
          { path: '/studio/multi-create', element: page(<MultiCreatePage />) },
          { path: '/studio/sql', element: page(<SqlStudioPage />) },
          { path: '/studio/ai-generate', element: page(<AiGeneratePage />) },
          { path: '/studio/bulk-update', element: page(<BulkUpdatePage />) },
          { path: '/studio/compare', element: page(<ComparePage />) },
          { path: '/studio/pipeline', element: page(<PipelinePage />) },
          { path: '/dq/trending', element: page(<DqTrendingPage />) },
          { path: '/dq/load', element: page(<LoadTrendingPage />) },
          { path: '/dq/compare', element: page(<DataComparePage />) },
          { path: '/dq/insights', element: page(<AuditInsightsPage />) },
          { path: '/ai/reliability', element: page(<AiReliabilityPage />) },
          { path: '/ai/s2tm', element: page(<S2tmPage />) },
          { path: '/admin/users', element: page(<RequireAdmin><UsersPage /></RequireAdmin>) },
          { path: '/admin/registry', element: page(<RegistryPage />) },
          { path: '/admin/audit', element: page(<AuditLogPage />) },
          { path: '/admin/connections', element: page(<ConnectionsPage />) },
          // previous Studio URLs
          ...['/framework', '/overview', '/eh/dashboard', '/s3/dashboard', '/dashboard-old'].map((p) => ({ path: p, element: <Navigate to="/dashboard" replace /> })),
          ...['/eh/configs', '/configs', '/eh/delete', '/delete', '/eh/validation-rules', '/validation-rules'].map((p) => ({ path: p, element: <Navigate to="/configs/eh" replace /> })),
          { path: '/eh/create', element: <Navigate to="/configs/eh/new" replace /> },
          { path: '/create', element: <Navigate to="/configs/eh/new" replace /> },
          { path: '/eh/update', element: <LegacyEdit fw="eh" /> },
          { path: '/update', element: <LegacyEdit fw="eh" /> },
          { path: '/s3/configs', element: <Navigate to="/configs/s3" replace /> },
          { path: '/s3/create', element: <Navigate to="/configs/s3/new" replace /> },
          { path: '/s3/update', element: <LegacyEdit fw="s3" /> },
          { path: '/s3/delete', element: <Navigate to="/configs/s3" replace /> },
          { path: '/dq-trending', element: <Navigate to="/dq/trending" replace /> },
          { path: '/dq-trending/load', element: <Navigate to="/dq/load" replace /> },
          { path: '/dq-trending/insights', element: <Navigate to="/dq/insights" replace /> },
          { path: '/ai-reliability', element: <Navigate to="/ai/reliability" replace /> },
          { path: '/ai-reliability/s2tm', element: <Navigate to="/ai/s2tm" replace /> },
          { path: '/audit', element: <Navigate to="/admin/audit" replace /> },
          { path: '/connections', element: <Navigate to="/admin/connections" replace /> },
          { path: '/access', element: <Navigate to="/admin/users" replace /> },
          { path: '/admin', element: <Navigate to="/admin/users" replace /> },
          { path: '*', element: <NotFound /> },
        ],
      },
    ],
  },
])

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
      <Toaster position="top-right" offset="76px" richColors closeButton toastOptions={{ style: { fontFamily: 'inherit' } }} />
    </QueryClientProvider>
  )
}
