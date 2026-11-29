import { reactive } from 'vue'

/**
 * Panes an account switch restarted in the middle of a turn (plan fb667e,
 * scheme A: a claude switch re-points the pane at the target account's own
 * dir and restarts it with --resume). The pane badges it until the user
 * dismisses the badge; the conversation itself was resumed, only the turn that
 * was running is gone. Window-local and in memory: a later restart of the app
 * has nothing to report.
 */
export interface SwitchInterruptedMark {
  /** The account the pane runs on now, as shown to the user. */
  account: string
  at: number
}

const marks = reactive(new Map<string, SwitchInterruptedMark>())

export function markSwitchInterrupted(paneId: string, account: string, now = Date.now()): void {
  marks.set(paneId, { account, at: now })
}

export function switchInterruptedMark(paneId: string | undefined): SwitchInterruptedMark | undefined {
  return paneId ? marks.get(paneId) : undefined
}

export function clearSwitchInterrupted(paneId: string): void {
  marks.delete(paneId)
}
