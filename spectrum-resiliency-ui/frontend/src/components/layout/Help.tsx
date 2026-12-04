// Page help: what each page is for, how to read it, and what the colours mean.
// Opened from the sidebar's Help button or with the "?" key.
import { useEffect, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'
import { BookOpen, FileDown, Keyboard, Lightbulb, Palette } from 'lucide-react'
import { Drawer } from '@/components/ui/overlay'
import { Kbd } from '@/components/ui/core'

type Swatch = { cls: string; label: string }
type Help = { title: string; purpose: string; read: string[]; tips?: string[]; colors?: Swatch[] }

const OK: Swatch = { cls: 'bg-ok', label: 'Good: passed, valid or inside the expected range' }
const WARN: Swatch = { cls: 'bg-warn', label: 'Worth a look: a warning or a moderate change' }
const BAD: Swatch = { cls: 'bg-bad', label: 'Needs action: failed, blocked or a harmful change' }
const BRAND: Swatch = { cls: 'bg-brand-500', label: 'Neutral information, or something edited by you' }

const PAGES: [RegExp, Help][] = [
  [/^\/dashboard/, {
    title: 'Dashboard', purpose: 'A snapshot of every config in the selected environment and of recent changes.',
    read: ['The tiles count configs by framework, how many are active, and how many have lint errors or warnings.', 'Recent changes lists who changed which config and when; click one to open it.', 'The environment chip at the top right decides which database you are looking at.'],
    colors: [OK, WARN, BAD],
  }],
  [/^\/configs\/(eh|s3)\/(new|edit)/, {
    title: 'Config editor', purpose: 'Create or change one config. Essentials come first; everything else is under Advanced.',
    read: ['The banner shows how complete the config is. Click a missing chip to jump to that field.', '“Auto” next to a field means it was filled from your other answers. Type over it to pin your own value; Re-link puts it back on auto.', 'The panel on the right previews the CONFIG_JSON, the SQL script, the checks and (when editing) your changes.', 'Test run simulates the job step by step and, if you choose, checks tables and columns on the database.'],
    tips: ['Configs with errors can’t be saved or downloaded as INSERT SQL; the Checks tab says why.', 'Hide the preview to give the DQ rules table more room.', 'Clone copies the config and appends _copy to every name, so nothing is overwritten.'],
    colors: [OK, WARN, BAD, BRAND],
  }],
  [/^\/configs\//, {
    title: 'Config list', purpose: 'Every config of one framework, 10 per page.',
    read: ['Health shows errors (red) and warnings (amber) found by the checker.', 'Tick rows to get SQL, compare, bulk update, clone, activate, deactivate or delete them together.', 'Ticking the header selects the page; the bar then offers to select every matching row.'],
    tips: ['Start from a pattern creates a new config from the most common shapes in your team.', 'Press Ctrl+K anywhere to jump to a config by name.'],
    colors: [OK, WARN, BAD],
  }],
  [/^\/studio\/pipeline/, {
    title: 'Pipeline builder', purpose: 'Draft EH loads, files exports and S3 copies together and insert them in one transaction.',
    read: ['Columns run left to right in the order data moves: source table, EH load, warehouse table, files export, S3 destination, S3 copy. Hover the ⓘ next to a column name for what it holds.', 'Hover any box to light up its whole chain; the rest fades. Click a job box to read what it will do, in plain words, and edit it in a form.', 'The + buttons add a files export for a warehouse table, or an S3 copy from an S3 folder.', 'The moving dots show the direction data flows. Lines connect stages that share a table or an S3 path.', 'A green dot on a box means it is valid and ready; red means errors or a name that already exists; grey means it already exists in the database.', 'Click a box to rename it, change its table, open its JSON or test it.'],
    tips: ['Add existing configs to see where new stages plug into what already runs. Existing configs are never changed here.', 'Insert is all or nothing: if any config fails, none are inserted.'],
    colors: [OK, BAD, { cls: 'bg-ink-3', label: 'Already in the database' }],
  }],
  [/^\/studio\/multi-create/, {
    title: 'Multi-create', purpose: 'Draft many configs of one framework at once from table names, clones or a JSON file.',
    read: ['Step 1: choose how to start - table names, clones or a JSON file - and pick a pattern.', 'Step 2: each row is a draft. “What it does” shows where it reads and writes; Edit opens the full form with every section, essentials first.', '“Apply to all drafts” sets a value (for example the alert email) on every draft at once.', 'Step 3: Validate all checks every draft the way the database would; Create writes them together.'],
    tips: ['Download INSERT SQL stays locked until every row passes its checks.', 'CONFIG_JSON longer than 4,000 characters is split into 3,999-character TO_CLOB pieces automatically.'],
    colors: [OK, BAD],
  }],
  [/^\/studio\/compare/, {
    title: 'Compare configs', purpose: 'Put two or three configs side by side, align them, and save the changes.',
    read: ['Amber cells differ from the base column (marked with a crown). Blue cells are values you edited, with the old value underneath.', 'The bar under each name shows how much of that config matches the base.', 'Hover a cell to edit it, copy its value to the other configs, undo, or remove the key.', 'Match base copies every differing value from the base into that column.'],
    tips: ['Saving checks each config’s last-updated time, so you never overwrite someone else’s change.', 'Turn off “Only differences” to see every key.'],
    colors: [{ cls: 'bg-warn', label: 'Differs from the base' }, { cls: 'bg-brand-500', label: 'Edited by you, not saved yet' }],
  }],
  [/^\/studio\/ai-generate/, {
    title: 'Generate with AI', purpose: 'Draft new configs, UPDATE statements or DELETE statements from sample configs and your own requirements, with the AI engine you chose (Claude or Kiro).',
    read: ['Step 1: choose up to ten existing configs as samples, or paste or upload sample configs. What will be sent lists every sample by name with its size; a sample that does not fit is named, never dropped silently.', 'Step 2: type the requirements. For several configs, list one target per line; you get one draft per target, generated a few at a time, and what was generated is kept if a later request fails.', 'New configs come back as drafts. Open one in the form to edit it: fields the AI filled carry an AI mark until you change them, and fields it was not sure about are highlighted.', 'Save all valid saves only drafts that pass their checks, one at a time through the normal save, and shows a result for each. A name that already exists is flagged and never overwritten.', 'UPDATE and DELETE statements appear in a script you can edit, copy and download. Each one must name its row by key and touch only the config table; the others are refused and listed with the reason.'],
    tips: ['Passwords, tokens and keys are removed from samples before anything is sent, and are never generated.', 'S3 paths and GPG settings always come from the selected environment, not from the model.', 'Nothing on this page runs a statement or saves a config by itself.'],
    colors: [OK, WARN, BAD],
  }],
  [/^\/studio\/sql/, {
    title: 'SQL studio', purpose: 'Turn selected configs into INSERT, UPDATE, MERGE or DELETE scripts. Nothing here touches the database.',
    read: ['Many configs at once: open Select with SQL + changes file. Write a SELECT that returns WORKFLOW_NM, MAPPING_NM, JOB_NM (any filters, JSON_VALUE on CONFIG_JSON works), upload or paste the changes (CSV config_path,value[,op], JSON {"path": value}, or lines path = value), preview what changes per config, then load them into the script. Up to 500 configs; the SELECT runs read-only.', 'Edit any row before generating; the script updates as you go. You can also edit the script by hand.', 'The header counts lines, TO_CLOB pieces and the longest line. Turn on SQL*Plus-safe lines for SQL*Plus.', 'The Check column shows whether each config passes. INSERT, UPDATE and MERGE are locked while any config has errors.'],
    colors: [OK, WARN, BAD],
  }],
  [/^\/studio\/bulk-update/, {
    title: 'Bulk update', purpose: 'Apply the same change to many configs, with a preview of every diff first.',
    read: ['Add one or more operations: set, unset, find and replace, or merge JSON.', 'Preview shows each config’s before and after. Rows with errors are skipped and never written.'],
    colors: [OK, BAD],
  }],
  [/^\/dq\/trending/, {
    title: 'DQ trending', purpose: 'How many rows each load rejected over time, and which days stand out.',
    read: ['Pick a detection method. Each one compares a day only with the days before it, and the shaded band is the range it expects.', 'Red bars with ▲ are rises in rejected rows (bad). Green bars with ▼ are falls (good). Blue bars are inside the band.', 'Lighter shades mean a moderate change; full colour means a strong one.', '“What the method found” explains the strongest finding in plain words and suggests what to do. Click a flagged day to see sample rows.', 'Every threshold takes any value: pick a quick choice or type your own number in the Other box (it applies when you pause or press Enter). History used sets how many earlier days each day is compared with. Critical when reject % is above sets when a day turns critical, for this page only.', 'While a query runs, the last chart stays on screen, dimmed, with a running clock on top; the bar across the top of the window shows anything still loading.'],
    tips: ['Robust z-score is a good default: one bad day can’t distort it.', 'Use Day-of-week baseline for loads with quiet weekends, and SPC rules to catch slow drifts.'],
    colors: [{ cls: 'bg-bad', label: '▲ Rise in rejects - data got worse' }, { cls: 'bg-ok', label: '▼ Fall in rejects - data got better' }, { cls: 'bg-brand-500', label: 'Inside the expected band' }],
  }],
  [/^\/dq\/load/, {
    title: 'Load trending', purpose: 'Rows loaded per day against a cleaned baseline, and every column’s nulls, negatives, zeros and distinct values day by day.',
    read: ['A drop (red ▼) usually means missing data. A spike (amber ▲) can mean duplicates or a replay. Blue is inside the expected range.', 'The current open period is shown in grey and never scored.', 'Dates: Recent uses the last 7 days to 1 year. Custom range picks any From and To. Specific dates compares only the days you add, for example month-ends or the days around an incident.', 'Band width sets how far from expected a period may be before it is flagged (±2σ by default; type any value from 1 to 6). Baseline learns from: All earlier uses every complete period before the latest one; Last 7–90 uses only that many. The panel under the chart lists the exact days, any days set aside as not normal, and how the expected range is made.', 'View → Per column shows a grid of every column across those days. Use Select all for every column, then switch the measure (Null %, Neg %, Zero % or the counts). Curves draws a line per column; click one to see its lowest, highest, average and latest figures. Cells go from green (normal) to red (unusual), and “Columns that moved” lists the columns whose latest period moved more than the threshold you set (50% rise by default, 20% drop for Present and Distinct). For Null % you can also set the share that counts as fully red.'],
    tips: ['Distinct counts scan the most data. On very large tables, use fewer columns or a shorter range.', 'Download the per-column grid as an HTML report or as a CSV of all measures.'],
    colors: [{ cls: 'bg-bad', label: '▼ Drop - fewer rows than expected' }, { cls: 'bg-warn', label: '▲ Spike - more rows than expected' }, { cls: 'bg-brand-500', label: 'Inside the expected range' }, { cls: 'bg-ink-3', label: 'In progress, not scored' }],
  }],
  [/^\/dq\/insights/, {
    title: 'Audit insights', purpose: 'Run outcomes across all jobs: success rates, failures and slow runs.',
    read: ['The scorecard ranks jobs; click a row to drill into its runs.', 'Tabs split the view by outcome, duration and error type.'],
    colors: [OK, WARN, BAD],
  }],
  [/^\/ai\/reliability/, {
    title: 'AI data reliability', purpose: 'Verity Loop: the AI engine (the AI engine or Kiro, your choice) plans checks, writes read-only SQL and critiques the results; the Studio sizes the data, fact-checks the AI engine, repairs and guards the SQL, runs it, forecasts with Python models and builds the report. Step by step: profile, prompt, review and run yourself.',
    read: ['How many tests: nobody picks a number. The Studio reads the table profile and lists the areas that must be covered (key uniqueness, columns that must be filled, reference keys, measures, flags, dates, start/end pairs, daily volume); the AI engine plans as many tests as it takes to cover them, Fact-check sends any uncovered area back to the AI engine, and the Critic\'s missing checks become extra tests. A safety ceiling grows with the table. The Coverage card shows which test covers which area, counting only tests that ran.', 'If a the AI engine step fails it is retried once; if it still fails, the run carries on and the report lists the step under Steps that did not finish.', 'Click a test to see what it checks, why it matters, how to read the result, the SQL and sample rows.', 'Pick a table and Start the loop. The Pulse Board on the right (and the pulse line in the sidebar, on any page) shows the step reached: the wire in use crackles, finished wires stay lit, every station shows its time and count.', 'Big tables: when a table has more rows than the scan limit, Scope pauses and asks for a date window (or picks the most recent days that fit). Every query must stay inside it; the SQL Validator adds the filter or sends the query back.', 'the AI engine is not trusted blindly: Fact-check removes planned checks on columns that do not exist, flags numbers that are not in the profile, and keeps only findings proven by a failing test. The SQL Validator fixes non-Oracle syntax, rejects invented columns and asks Oracle to parse each statement before it runs.', 'The Forecaster uses Python models (Holt-Winters, IsolationForest, Theil-Sen) for the volume forecast, unusual days and column drift. Its sentences quote only computed numbers.', 'Download the report as HTML, PDF, Excel or PowerPoint.', 'The Prompt panel shows exactly what the AI engine receives, with its version.', 'Each test has a category, severity, the SQL, what was expected and a plain-English reason for the result.', 'Discrepancies list what differs between source and target, with evidence and a recommendation. “Confirmed” means a test run proved it.'],
    colors: [{ cls: 'bg-ok', label: 'Test passed' }, { cls: 'bg-bad', label: 'Test failed or critical discrepancy' }, { cls: 'bg-warn', label: 'Error running the test, or medium severity' }],
  }],
  [/^\/ai\/s2tm/, {
    title: 'S2TM testing', purpose: 'Upload any requirement document (Word, Excel, PDF, CSV or text). The Studio and the AI engine find discrepancies and recommend fixes, the AI engine drafts missing logic, the Studio writes reconciliation SQL, you review and approve it, then it runs read-only.',
    read: ['The S2TM circuit at the top follows the six steps. While a step works, current runs along the trace into the next chip; finished traces stay lit; when the run finishes the return trace closes the loop and a surge goes round it. The Run chip turns red if any test failed. Click a chip to jump to that step.', 'Discrepancies come from two places: Studio checks (missing source or logic, type and length mismatches, NOT NULL without default, vague wording, duplicates, names not in the database) and the AI engine. The AI engine items that cite rows or names not in the document are marked unverified.', 'Write logic for: rows without logic, every row (the AI engine also corrects existing logic) or none. Logic can be an SQL expression or a full SELECT. Use it applies a checked suggestion to the mapping row.', 'Schemas and database links: replace any schema and add a link per schema; the SQL is rewritten. Links must exist for the connection.', 'Per table you can add source and target filters for big tables and choose the key columns used to match rows.', 'Every statement can be edited or left out. Check all with the SQL Validator, then approve; any later edit cancels the approval and the run is refused.', 'Results show each test case with PASS or FAIL, the SQL that ran and what was observed. Download as HTML, PDF, Excel or PowerPoint.', 'The the AI engine test builder tab keeps the earlier workbook flow.'],
    colors: [OK, WARN, BAD],
  }],
  [/^\/dq\/compare/, {
    title: 'Data compare', purpose: 'Compare the column profile of two extracts: the same table in two environments, two date ranges, or two different tables. Or profile a single table on its own.',
    read: ['Each side has its own environment, connection, schema, table and any number of date filters on different date columns.', 'The profile counts rows and, per column, the null, negative and zero percentages (and distinct values when switched on).', 'A column is flagged when any metric differs by more than the threshold in percentage points. Columns present on one side only are listed for deployment review.', 'Big tables without a filter are refused with a request for a date filter.', 'Download the report as HTML (interactive, like the EDIE report), PDF, Excel or PowerPoint.'],
    colors: [{ cls: 'bg-ok', label: 'Matches' }, { cls: 'bg-[#ff2d87]', label: 'Differs beyond the threshold' }, { cls: 'bg-warn', label: 'Only on one side' }],
  }],
  [/^\/admin\/users/, {
    title: 'Users and access', purpose: 'Approve sign-ups, set roles per environment, onboard legacy users and handle reset requests.',
    read: ['A global role applies everywhere; environment roles (for example DEV:EDITOR, QA:VIEWER) narrow it per database.', 'Onboard legacy users creates accounts with 72-hour activation links that you copy and send.'],
    tips: ['The last active admin can’t be demoted or disabled.'],
  }],
  [/^\/admin\/registry/, {
    title: 'Field registry', purpose: 'Every CONFIG_JSON key the frameworks read, how the Studio shows it, and how it fills itself.',
    read: ['Shown as: essential keys appear up front; advanced keys sit under Advanced.', 'Status: active (in use), supported but unused, deprecated (no longer read by the code), unknown to code.', 'Fills itself from: a default, a rule based on other fields, or a lookup learned from stored configs.', 'Scan now reads the framework code and stored configs and adds or retires keys. It also runs every day.'],
    colors: [OK, WARN, BAD],
  }],
  [/^\/admin\/audit/, {
    title: 'Audit log', purpose: 'Who uses the Studio and what they changed.',
    read: ['Overview shows people active now and today, active hours, changes and failure rate. Activity counts actual use, not just sign-ins.',
      'Daily use answers "did this person actually use the Studio today?" for everyone on a chosen day: Worked in the Studio, Used it, Looked in briefly, or Didn’t use it, with an hour-by-hour strip. Click a person to see their day action by action.', 'People lists each user’s last activity, time spent, sessions and top features. Click a person to see their timeline.', 'Audit trail is every change, filterable by person, action, environment, outcome and date. Expand a row to see its diff.'],
    colors: [OK, WARN, BAD],
  }],
  [/^\/admin\/connections/, {
    title: 'Connections', purpose: 'The databases each environment uses, and a quick connection test.',
    read: ['Test runs a read-only query and reports the time it took. Passwords are never shown.'],
  }],
]

export function helpFor(pathname: string): Help {
  return PAGES.find(([re]) => re.test(pathname))?.[1] || {
    title: 'Spectrum Resiliency Studio', purpose: 'Manage resiliency framework configs, data quality and access in one place.',
    read: ['Use the sidebar to move between configs, data quality, AI tools and administration.'],
  }
}

function Block({ icon, title, children }: { icon: ReactNode; title: string; children: ReactNode }) {
  return (
    <section className="mb-6">
      <h3 className="mb-2 flex items-center gap-2 text-[14px] font-bold">{icon}{title}</h3>
      {children}
    </section>
  )
}

export function HelpDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { pathname } = useLocation()
  const h = helpFor(pathname)
  return (
    <Drawer open={open} onClose={onClose} title={h.title} description={h.purpose} width="max-w-md">
      <div data-testid="help-drawer">
        <Block icon={<BookOpen className="h-4 w-4 text-brand-600" />} title="How to read this page">
          <ul className="space-y-2">{h.read.map((r) => <li key={r} className="flex gap-2 text-[13.5px] leading-relaxed text-ink-2"><span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-brand-500" />{r}</li>)}</ul>
        </Block>
        {h.colors && (
          <Block icon={<Palette className="h-4 w-4 text-brand-600" />} title="What the colours mean">
            <ul className="space-y-2">{h.colors.map((c) => <li key={c.label} className="flex items-center gap-2.5 text-[13.5px] text-ink-2"><span className={`h-3.5 w-3.5 shrink-0 rounded ${c.cls}`} />{c.label}</li>)}</ul>
          </Block>
        )}
        {h.tips && (
          <Block icon={<Lightbulb className="h-4 w-4 text-brand-600" />} title="Tips">
            <ul className="space-y-2">{h.tips.map((t) => <li key={t} className="rounded-lg bg-sunken px-3 py-2 text-[13px] text-ink-2">{t}</li>)}</ul>
          </Block>
        )}
        <Block icon={<Keyboard className="h-4 w-4 text-brand-600" />} title="Shortcuts">
          <ul className="space-y-1.5 text-[13px] text-ink-2">
            <li className="flex items-center gap-2"><Kbd>Ctrl</Kbd><Kbd>K</Kbd> Search configs and pages</li>
            <li className="flex items-center gap-2"><Kbd>?</Kbd> Open this help</li>
            <li className="flex items-center gap-2"><Kbd>Esc</Kbd> Close dialogs and panels</li>
          </ul>
        </Block>
        <Block icon={<FileDown className="h-4 w-4 text-brand-600" />} title="Reports">
          <p className="text-[13px] leading-relaxed text-ink-2">Pages with a <b>Download report</b> button give you a branded HTML report you can email or print to PDF, plus CSV for spreadsheets. Reports open with the verdict, then the numbers, then the reasoning and the detail.</p>
        </Block>
      </div>
    </Drawer>
  )
}

/** "?" opens help unless the person is typing. */
export function useHelpShortcut(open: () => void) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement
      if (e.key !== '?' || t.closest('input, textarea, select, [contenteditable="true"], .cm-editor')) return
      e.preventDefault(); open()
    }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [open])
}
