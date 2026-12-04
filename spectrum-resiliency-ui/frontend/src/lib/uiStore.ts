// UI state shared across the shell (Zustand): sidebar collapse, with the 1280px rule from the design guide —
// below 1280px the sidebar is icon-only unless the person opened it themselves.
import { create } from 'zustand'

const read = (k: string) => { try { return localStorage.getItem(k) } catch { return null } }
const write = (k: string, v: string) => { try { localStorage.setItem(k, v) } catch { /* private mode */ } }
export const NARROW = 1280

interface UiState { collapsed: boolean; userChose: boolean; setCollapsed: (v: boolean, byUser?: boolean) => void; fit: (width: number) => void }

export const useUi = create<UiState>((set, get) => ({
  collapsed: read('rs_sidebar') === '1',
  userChose: read('rs_sidebar') !== null,
  setCollapsed: (v, byUser = true) => { if (byUser) write('rs_sidebar', v ? '1' : '0'); set({ collapsed: v, userChose: byUser || get().userChose }) },
  fit: (width) => { if (!get().userChose) set({ collapsed: width < NARROW }) },
}))
