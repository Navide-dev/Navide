import { reactive } from 'vue'

/**
 * Panes whose conversation was copied to the login they run on now, after
 * Claude Code said the session belonged to another account
 * (lib/accountMismatch.ts). The pane badges it until the user dismisses the
 * badge. Window-local and in memory.
 */
export interface AccountCopiedMark {
  /** The account's display name, '' when it has none to show. */
  account: string
  at: number
}

const marks = reactive(new Map<string, AccountCopiedMark>())

export function markAccountCopied(paneId: string, account: string, now = Date.now()): void {
  marks.set(paneId, { account, at: now })
}

export function accountCopiedMark(paneId: string | undefined): AccountCopiedMark | undefined {
  return paneId ? marks.get(paneId) : undefined
}

export function clearAccountCopied(paneId: string): void {
  marks.delete(paneId)
}
