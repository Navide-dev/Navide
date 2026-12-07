/**
 * paneRevival.ts
 *
 * Whether what is queued for a pane can still reach it. A pane whose CLI has
 * ended is not necessarily finished with: after a relaunch or a backend
 * restart, a wave brings interrupted panes back (rebuild or realize) and
 * retries the ones that fail (lib/interruptedRetry, ~65s). Its status reads
 * exited or error the whole time, and the rebuild hands its queue to the pane
 * that replaces it. Failing that queue as 'pane-exited' would lose the messages
 * or, once their senders resent them, deliver them twice.
 *
 * So a pane's queue is ended only when nothing is going to bring the pane back:
 * no wave holds it, it is not waiting in the PTY-lost batch, and no restore of
 * it is in flight. That covers a CLI that quit on its own, a crash loop (the
 * terminal stopped rebuilding it), and a pane whose retries ran out.
 *
 * Waves hold panes by messaging name, not id: a rebuild or a realize gives the
 * pane a new id on every attempt, while the name carries across.
 */

/** Names a wave is still bringing back. Counted, so two waves over the same
 *  pane release it only when both are done. */
export interface RevivalHolds {
  hold(names: Iterable<string>): void
  release(names: Iterable<string>): void
  has(name: string): boolean
}

export function createRevivalHolds(): RevivalHolds {
  const counts = new Map<string, number>()
  return {
    hold(names) {
      for (const name of names) if (name) counts.set(name, (counts.get(name) ?? 0) + 1)
    },
    release(names) {
      for (const name of names) {
        const left = (counts.get(name) ?? 0) - 1
        if (left > 0) counts.set(name, left)
        else counts.delete(name)
      }
    },
    has(name) {
      return counts.has(name)
    },
  }
}

export interface PaneQueueState {
  /** A restore placeholder is not ended: its queue waits for it to be opened. */
  realized: boolean
  /** An ACP pane answers for its own queue (acp.holdKey). */
  acp: boolean
  /** The pane's display status. */
  status: string | undefined
  /** A wave, the PTY-lost batch or a restore in flight is bringing it back. */
  reviving: boolean
}

/** True when nothing queued for this pane will ever be typed into it. */
export function paneQueueEnded(p: PaneQueueState): boolean {
  if (p.acp || !p.realized || p.reviving) return false
  return p.status === 'exited' || p.status === 'error'
}

export interface PaneExitedContext {
  /** The pane under that id in this window, if any. */
  pane: { id: string; realized?: boolean; messagingName?: unknown } | undefined
  acp: boolean
  status: string | undefined
  /** Id-keyed collections that mean "coming back": the PTY-lost batches, the
   *  restores in flight, the restores scheduled in this batch. */
  revivingIds: ReadonlyArray<{ has(id: string): boolean }>
  holds: RevivalHolds
}

/** The messaging queue's paneExited dep, as App.vue supplies it. */
export function paneExitedFor(c: PaneExitedContext): boolean {
  if (!c.pane) return false
  const name = typeof c.pane.messagingName === 'string' ? c.pane.messagingName : ''
  const reviving = c.revivingIds.some((ids) => ids.has(c.pane!.id)) || (!!name && c.holds.has(name))
  return paneQueueEnded({ realized: !!c.pane.realized, acp: c.acp, status: c.status, reviving })
}
