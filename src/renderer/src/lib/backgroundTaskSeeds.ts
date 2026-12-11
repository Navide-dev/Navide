/** A background task the backend kept for a pane rebuilt around a running CLI
 *  (a window reload), as agent_msg.register answers it: the age is counted
 *  from the task's latest sign of life (its start, or a later turn end). */
export interface RegisteredBackgroundTask {
  id: string
  age_ms: number
}

export interface BackgroundTaskSeed {
  id: string
  at: number
}

interface BackgroundTaskTarget {
  noteBackgroundTasks?: (kind: 'start' | 'end', ids: string[], at?: number) => void
}

/** The register answer's tasks as start times. */
export function backgroundTaskSeeds(
  tasks: RegisteredBackgroundTask[] | null | undefined,
  now: number,
): BackgroundTaskSeed[] {
  return (tasks ?? [])
    .filter((t) => typeof t?.id === 'string' && t.id !== '' && t.age_ms >= 0)
    .map((t) => ({ id: t.id, at: now - t.age_ms }))
}

/** Puts handed-back tasks into the pane's terminal, which may mount before or
 *  after the register answer arrives: what finds no terminal is held until
 *  one attaches, then given once. */
export function createBackgroundTaskSeeder() {
  const held = new Map<string, BackgroundTaskSeed[]>()
  const give = (target: BackgroundTaskTarget, seeds: BackgroundTaskSeed[]): void => {
    for (const seed of seeds) target.noteBackgroundTasks?.('start', [seed.id], seed.at)
  }
  return {
    offer(paneId: string, seeds: BackgroundTaskSeed[], target: BackgroundTaskTarget | null | undefined): void {
      if (!seeds.length) return
      if (target?.noteBackgroundTasks) give(target, seeds)
      else held.set(paneId, seeds)
    },
    attach(paneId: string, target: BackgroundTaskTarget | null | undefined): void {
      const seeds = held.get(paneId)
      if (!seeds || !target?.noteBackgroundTasks) return
      held.delete(paneId)
      give(target, seeds)
    },
    forget(paneId: string): void {
      held.delete(paneId)
    },
  }
}
