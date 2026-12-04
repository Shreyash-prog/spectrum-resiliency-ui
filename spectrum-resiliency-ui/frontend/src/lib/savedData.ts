// Everything the app keeps in this browser for the person: typed text, results, parsed workbooks, running-job ids, the instant-paint cache.
// One place to clear it, used at sign-out, when a session has ended on its own (expired, or the cookie is gone), and by 'Clear saved page data' in the user menu.
import { clear as clearPersisted } from '@/lib/queryPersist'
import { forgetAllProfiles } from '@/features/ai/verity/progress'
import { forgetVerity } from '@/features/ai/verity/verityRun'
import { forgetAllState } from '@/lib/persistentState'
import { resetTasks } from '@/lib/backgroundTasks'

export function clearSavedPageData(): void {
  for (const f of [clearPersisted, forgetAllState, resetTasks, forgetVerity, forgetAllProfiles]) { try { f() } catch { /* a cleaner that fails must not stop the others */ } }
}
