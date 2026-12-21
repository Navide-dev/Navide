// The order and pace in which a window brings its panes back after an update
// restart (App.vue restoreAfterUpdate). 12-16: every workspace ran its own
// batch, and a batch slot was free again as soon as the CLI process existed, so
// 64 resumed CLIs booted within a minute on a 10-core Mac (load 7 → 26). Now
// all of a window's workspaces share one gate, a slot is held until the CLI is
// up (at most UPDATE_RESTART_SLOT_HOLD_MS), and the panes that were working
// when the app went down are let through first.

/** Lower goes first. */
export const UPDATE_RESTART_PRIORITY = {
  /** Was working when the app went down: it is told to continue. */
  interrupted: 0,
  /** Idle, in the workspace on screen. */
  onScreen: 1,
  /** Idle, in a workspace that is not on screen. */
  offScreen: 2,
} as const

/** How long one resumed pane keeps its slot while its CLI comes up. Past it the
 *  slot goes to the next pane and the report still waits for this one; bounded
 *  so a silent CLI cannot stretch the whole restore past the queued-message
 *  revival window (UPDATE_RESTART_REVIVE_WINDOW_MS). */
export const UPDATE_RESTART_SLOT_HOLD_MS = 20_000

/** CLIs started at once after an update restart: one per four cores, at least
 *  one, never more than the user's resume concurrency setting. */
export function updateRestartConcurrency(cores: number, userCap: number): number {
  const byCores = Number.isFinite(cores) && cores > 0 ? Math.floor(cores / 4) : 1
  return Math.max(1, Math.min(userCap, byCores))
}

export function updateRestartPriority(interrupted: boolean, onScreen: boolean): number {
  if (interrupted) return UPDATE_RESTART_PRIORITY.interrupted
  return onScreen ? UPDATE_RESTART_PRIORITY.onScreen : UPDATE_RESTART_PRIORITY.offScreen
}

/** At most `limit()` holders at once (read at each grant); a freed slot goes to
 *  the waiter with the lowest priority number, in arrival order within one.
 *  `acquire` resolves to this holder's release; calling it more than once
 *  releases once. */
export function createPriorityGate(limit: () => number): { acquire(priority: number): Promise<() => void> } {
  let active = 0
  let seq = 0
  const waiting: Array<{ priority: number; seq: number; start: () => void }> = []
  const pump = (): void => {
    while (waiting.length > 0 && active < Math.max(1, limit())) {
      let best = 0
      for (let i = 1; i < waiting.length; i++) {
        const w = waiting[i]
        const b = waiting[best]
        if (w.priority < b.priority || (w.priority === b.priority && w.seq < b.seq)) best = i
      }
      const [next] = waiting.splice(best, 1)
      active += 1
      next.start()
    }
  }
  return {
    acquire(priority: number): Promise<() => void> {
      return new Promise((resolve) => {
        waiting.push({
          priority,
          seq: seq++,
          start: () => {
            let released = false
            resolve(() => {
              if (released) return
              released = true
              active -= 1
              pump()
            })
          },
        })
        pump()
      })
    },
  }
}
