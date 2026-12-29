/** Whether a pane an account switch restarted is on its newest conversation. */
export type SwitchLanding =
  | 'latest'
  | 'newer' // a newer one goes on without it
  | 'unknown' // nobody could say, or the copy it went on in has not been named yet

/** What the backend said of each pane's conversation before its last restart,
 *  by the pane's current id: which one it was on, and whether a newer one was
 *  left (null: no answer). A switch is only done for a pane that is on it. */
export function createSwitchConversations() {
  const asked = new Map<string, { sessionId: string; newer: boolean | null }>()
  return {
    note(paneId: string, sessionId: string, newer: boolean | null): void {
      if (sessionId) asked.set(paneId, { sessionId, newer })
      else asked.delete(paneId)
    },
    rekey(oldId: string, newId: string): void {
      const entry = asked.get(oldId)
      asked.delete(oldId)
      if (entry && !asked.has(newId)) asked.set(newId, entry)
    },
    /** The conversation was copied on its way to another account: `to` is `from`. */
    copied(paneId: string, from: string | undefined, to: string): void {
      const entry = asked.get(paneId)
      if (entry && entry.sessionId === from) entry.sessionId = to
    },
    landing(paneId: string, now: { sessionId: string; copiedFrom?: string; newer?: boolean }): SwitchLanding {
      const entry = asked.get(paneId)
      if (now.newer || entry?.newer) return 'newer'
      return entry?.newer === false && !now.copiedFrom && now.sessionId === entry.sessionId ? 'latest' : 'unknown'
    },
  }
}
