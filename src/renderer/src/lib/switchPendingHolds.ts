/** The longest a pane waiting for its switch restart holds its messages: past
 *  this they go to the pane as it is — late at worst, never lost. */
export const SWITCH_PENDING_HOLD_MAX_MS = 15 * 60_000

/**
 * Panes an account switch has planned to restart but that still run on the
 * old account. A message typed into one would be answered by the old
 * process, on the account that just ran out (12-12 11:32: a chat message hit
 * the limit again that way), so delivery waits until the pane is back on the
 * new one. Counted: a later switch planning the same pane again keeps it held
 * when the earlier plan settles.
 */
export function createSwitchPendingHolds(now: () => number = Date.now) {
  const held = new Map<string, { count: number; since: number }>()

  return {
    add(paneId: string): void {
      const prior = held.get(paneId)
      held.set(paneId, { count: (prior?.count ?? 0) + 1, since: now() })
    },
    release(paneId: string): void {
      const prior = held.get(paneId)
      if (!prior) return
      if (prior.count <= 1) held.delete(paneId)
      else held.set(paneId, { ...prior, count: prior.count - 1 })
    },
    has(paneId: string): boolean {
      const entry = held.get(paneId)
      if (!entry) return false
      if (now() - entry.since >= SWITCH_PENDING_HOLD_MAX_MS) {
        held.delete(paneId)
        return false
      }
      return true
    },
  }
}
