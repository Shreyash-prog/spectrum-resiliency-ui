// Icons for the workspace cards and area sections (lucide, ISC licence, already used by the app).
import { Activity, BarChart3, BookOpenCheck, Boxes, ClipboardCheck, Cloud, CloudUpload, Code2, Columns3, Database, FileBarChart, FileSpreadsheet, Gauge, GitBranch,
  GitCompareArrows, HeartPulse, Home, Layers, LayoutDashboard, LineChart, Lock, Network, Orbit, Rows3, ScanSearch, ScrollText, Settings2, ShieldCheck, Siren,
  Sparkles, TestTubes, UserCog, Wand2, Waypoints, Workflow, type LucideIcon } from 'lucide-react'

export const ICONS: Record<string, LucideIcon> = {
  gear: Settings2, chart: LineChart, spark: Sparkles, shield: ShieldCheck, lock: Lock, pulse: Activity,
  cloud: Cloud, flow: Workflow, layers: Layers, wand: Wand2, code: Code2, columns: Columns3, check: ClipboardCheck, search: ScanSearch, grid: LayoutDashboard,
  rows: Rows3, gauge: Gauge, compare: GitCompareArrows, activity: BarChart3, database: Database, report: FileBarChart, sheet: FileSpreadsheet, tube: TestTubes,
  orbit: Orbit, branch: GitBranch, scroll: ScrollText, book: BookOpenCheck, users: UserCog, network: Network, heart: HeartPulse, upload: CloudUpload,
  boxes: Boxes, siren: Siren, home: Home, waypoints: Waypoints,
}
export function Icon({ name, className }: { name: string; className?: string }) { const C = ICONS[name] || Sparkles; return <C className={className} aria-hidden="true" /> }
