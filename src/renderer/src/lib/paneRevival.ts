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
 * Waves hold panes by id, and a hold follows a pane to the id that replaces it
 * (transfer, called where the queue is handed over): a rebuild or a realize
 * gives the pane a new id on every attempt, and its messaging name can change
 * on the way too (a `-N` suffix, a rename mid-wave).
 */

/** One wave's hold. Released once its background retries are over, or at once
 *  when the wave itself throws (heldThrough). */
export interface RevivalHold {
  release(): void
}

/** The panes waves are still bringing back. */
export interface RevivalHolds {
  hold(paneIds: Iterable<string>): RevivalHold
  /** The pane under `fromId` is now `toId`: every hold on it follows. */
  transfer(fromId: string, toId: string): void
  has(paneId: string): boolean
}

export function createRevivalHolds(): RevivalHolds {
  const active = new Set<Set<string>>()
  return {
    hold(paneIds) {
      const ids = new Set([...paneIds].filter(Boolean))
      active.add(ids)
      return { release: () => { active.delete(ids) } }
    },
    transfer(fromId, toId) {
      if (!fromId || !toId || fromId === toId) return
      for (const ids of active) {
        if (ids.delete(fromId)) ids.add(toId)
      }
    },
    has(paneId) {
      for (const ids of active) if (ids.has(paneId)) return true
      return false
    },
  }
}

/** Run a wave under `hold`: kept when the wave finishes (its retries release
 *  it), released when the wave throws, since nothing would release it then. */
export async function heldThrough<T>(hold: RevivalHold, wave: () => Promise<T>): Promise<T> {
  try {
    return await wave()
  } catch (err) {
    hold.release()
    throw err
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
  pane: { id: string; realized?: boolean } | undefined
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
  const reviving = c.revivingIds.some((ids) => ids.has(c.pane!.id)) || c.holds.has(c.pane.id)
  return paneQueueEnded({ realized: !!c.pane.realized, acp: c.acp, status: c.status, reviving })
}

/** Run a rebuild's spawn with the pane's queue (and so its revival hold)
 *  parked under `parkedKey`, the rebuild-hold key. The replacement's hand-over
 *  moves it on to the new id. A spawn that returns null or throws leaves the
 *  old pane in the list for the next retry, so `handBack(parkedKey, paneId)`
 *  returns it there to keep waiting; whether the pane is really gone is then
 *  for paneExitedFor to say. */
export async function spawnOrHandBack(
  handBack: (fromId: string, toId: string) => void,
  parkedKey: string,
  paneId: string,
  spawn: () => Promise<string | null>,
): Promise<string | null> {
  let id: string | null
  try {
    id = await spawn()
  } catch (err) {
    handBack(parkedKey, paneId)
    throw err
  }
  if (!id) handBack(parkedKey, paneId)
  return id
}
