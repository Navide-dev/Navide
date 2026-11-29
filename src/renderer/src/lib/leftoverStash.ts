import { readonly, ref } from 'vue'

/** Prompts Navide cleared out of a pane's input box before typing a message
 *  (lib/claudeComposer.ts, owner 'restored'), kept so the person can put them
 *  back: from the toast (lib/leftoverToast.ts) or from this window's Messages
 *  panel. Renderer memory only — the text may be anything the person typed,
 *  so it is never persisted, logged or sent anywhere. An entry stays until it
 *  is restored or deleted, or its pane is closed. */
export interface LeftoverEntry {
  id: number
  paneId: string
  paneName: string
  text: string
  at: number
}

/** The newest entries kept per pane; older ones drop off. */
export const LEFTOVER_PER_PANE = 5

const entries = ref<LeftoverEntry[]>([])
let seq = 0
let restorer: ((paneId: string, text: string) => boolean) | null = null

/** Keep a cleared prompt; returns how many this pane now holds. */
function add(paneId: string, paneName: string, text: string): number {
  const mine = entries.value.filter((e) => e.paneId === paneId)
  const drop = new Set(mine.slice(0, Math.max(0, mine.length - LEFTOVER_PER_PANE + 1)).map((e) => e.id))
  entries.value = [...entries.value.filter((e) => !drop.has(e.id)), { id: ++seq, paneId, paneName, text, at: Date.now() }]
  return mine.length - drop.size + 1
}

function latest(paneId: string): LeftoverEntry | undefined {
  return entries.value.filter((e) => e.paneId === paneId).at(-1)
}

function remove(id: number): void {
  entries.value = entries.value.filter((e) => e.id !== id)
}

function clearPane(paneId: string): void {
  entries.value = entries.value.filter((e) => e.paneId !== paneId)
}

/** Paste an entry back into its pane's box (no Enter); it leaves the list
 *  only when the paste went through. */
function restore(id: number): boolean {
  const entry = entries.value.find((e) => e.id === id)
  if (!entry || !restorer?.(entry.paneId, entry.text)) return false
  remove(id)
  return true
}

/** App.vue hands over how to type into a pane's box. */
function setRestorer(fn: ((paneId: string, text: string) => boolean) | null): void {
  restorer = fn
}

function reset(): void {
  entries.value = []
  restorer = null
}

export const leftoverStash = {
  entries: readonly(entries),
  add,
  latest,
  remove,
  clearPane,
  restore,
  setRestorer,
  /** Tests only. */
  reset,
}
