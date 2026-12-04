// The six workspaces (cards) and the existing pages that live inside each one. A page belongs to exactly one
// area; inside an area the side rail lists only that area's pages, and leaving goes back to the cards.
export type AreaId = 'config' | 'dq' | 'agent' | 'rel' | 'ctrl' | 'health'
export type Section = { to: string; label: string; icon: string; match?: RegExp; hidden?: boolean; noTab?: boolean }   // noTab: listed in the left rail only, not in the header tab strip; hidden: still opens (links, bookmarks) but is not in the menu
export type Area = {
  id: AreaId; title: string; sub: string; word: [string, string]; c: string; c2: string; c3: string; icon: string; admin?: boolean
  blurb: string; items: string[]; sections: Section[]
}

export const AREAS: Area[] = [
  { id: 'config', title: 'Configurator', sub: 'Framework configuration', word: ['Con', 'fig'], c: '150 94 52', c2: '200 146 100', c3: '96 56 26', icon: 'gear',
    blurb: 'Create and change framework configurations safely.', items: ['Insert and update configs', 'Dry-run and compare before saving', 'Every change kept in the audit trail'],
    sections: [
      { to: '/configs/eh', label: 'EH configurations', icon: 'shield', match: /^\/configs\/eh/ },
      { to: '/configs/s3', label: 'S3 export', icon: 'cloud', match: /^\/configs\/s3/ },
      { to: '/studio/pipeline', label: 'Pipeline builder', icon: 'flow' },
      { to: '/studio/multi-create', label: 'Multi-create', icon: 'layers' },
      { to: '/studio/bulk-update', label: 'Bulk update', icon: 'wand' },
      { to: '/studio/sql', label: 'Config SQL studio', icon: 'code' },
      { to: '/studio/ai-generate', label: 'Generate with AI', icon: 'wand' },
      { to: '/studio/compare', label: 'Config comparison', icon: 'columns' },
      { to: '/admin/registry', label: 'Field registry', icon: 'search' },
      { to: '/dashboard', label: 'Configuration overview', icon: 'grid' },
    ] },
  { id: 'dq', title: 'Data Quality', sub: 'Trends and comparisons', word: ['Qual', 'ity'], c: '0 166 200', c2: '70 214 240', c3: '0 96 130', icon: 'chart',
    blurb: 'See errors, volumes and differences over time.', items: ['DQ and volume trending', 'Compare runs, days and environments', 'Load trending detail'],
    sections: [
      { to: '/monitor/exceptions', label: 'Error handling flow', icon: 'flow', hidden: true },
      { to: '/dq/trending', label: 'DQ trending', icon: 'chart' },
      { to: '/monitor/volumes', label: 'Volume trending', icon: 'rows' },
      { to: '/dq/load', label: 'Load trending detail', icon: 'gauge' },
      { to: '/dq/compare', label: 'Data comparison', icon: 'compare' },
      { to: '/intelligence/reports', label: 'Reports', icon: 'report', hidden: true },
    ] },
  { id: 'agent', title: 'Insight Agent', sub: 'Analysis, cited answers', word: ['In', 'sight'], c: '22 139 255', c2: '90 180 255', c3: '6 74 170', icon: 'spark',
    blurb: 'Ask questions in plain English and get cited answers.', items: ['Explains late or short loads', 'Reads Jira with your own token', 'Read-only, every answer cited'],
    sections: [
      { to: '/intelligence/analyst', label: 'Ask the agent', icon: 'spark' },
      { to: '/intelligence/skills', label: 'Skills', icon: 'book', noTab: true },
    ] },
  { id: 'rel', title: 'Data Reliability', sub: 'Standalone S2TM tests', word: ['Rel', 'iable'], c: '20 170 125', c2: '80 214 170', c3: '6 110 82', icon: 'shield',
    blurb: 'Prove source-to-target mappings hold, on demand.', items: ['Run S2TM tests standalone', 'Row, column and rule checks', 'Read-only SQL analysis'],
    sections: [
      { to: '/ai/s2tm', label: 'S2TM testing', icon: 'sheet' },
      { to: '/ai/reliability', label: 'Test and validate', icon: 'tube' },
      { to: '/investigate/sql', label: 'SQL analysis', icon: 'database' },
    ] },
  { id: 'ctrl', title: 'Control Room', sub: 'Audit and access', word: ['Con', 'trol'], c: '22 44 84', c2: '60 110 180', c3: '8 20 44', icon: 'lock', admin: true,
    blurb: 'Who did what, and who can do what.', items: ['Audit logs for every change', 'Users, roles and environments', 'Connections and system health'],
    sections: [
      { to: '/govern/audit', label: 'Audit trail', icon: 'scroll' },
      { to: '/admin/audit', label: 'Studio audit log', icon: 'book' },
      { to: '/admin/users', label: 'Users and roles', icon: 'users' },
      { to: '/admin/connections', label: 'Connections', icon: 'network' },
      { to: '/govern/health', label: 'System health', icon: 'heart' },
    ] },
  { id: 'health', title: 'Pipeline Health', sub: 'Transfers and run insights', word: ['Heal', 'th'], c: '255 112 67', c2: '255 160 110', c3: '196 62 30', icon: 'pulse',
    blurb: 'Is everything moving, and on time?', items: ['Every product against its window', 'File transfers, parts and done files', 'Incidents, run history and audit insights'],
    sections: [
      { to: '/horizon', label: 'Status', icon: 'gauge' },
      { to: '/monitor/exports', label: 'File transfers', icon: 'upload', match: /^\/monitor\/exports/ },
      { to: '/incidents', label: 'Incidents', icon: 'siren', match: /^\/incidents/ },
      { to: '/dq/insights', label: 'Run history and audit insights', icon: 'activity' },
      { to: '/products', label: 'Data products', icon: 'boxes', match: /^\/products/, hidden: true },
      { to: '/workspace', label: 'My workspace', icon: 'home', hidden: true },
    ] },
]

const hit = (s: Section, path: string) => (s.match ? s.match.test(path) : path === s.to || path.startsWith(s.to + '/'))
export function areaFor(path: string): Area | null { return AREAS.find((a) => a.sections.some((s) => hit(s, path))) || null }
export function sectionFor(area: Area, path: string): Section | undefined { return area.sections.find((s) => hit(s, path)) }
export const areaById = (id: string) => AREAS.find((a) => a.id === id)

/** The sections shown as header tabs: the left rail lists them all, the header leaves out the ones marked noTab. */
export const tabSections = (area: Area) => area.sections.filter((s) => !s.hidden && !s.noTab)
