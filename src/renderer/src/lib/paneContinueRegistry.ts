import { LOOP_FAILOVER_RESUME_TIMEOUT_MS, loopFailoverResumeStep } from './loopFailoverResume'

/** A "carry on" owed to a pane the usage limit stopped: typed once the pane
 *  is back at its prompt on the new account. */
export interface PendingContinue {
  text: string
  /** When the current wait began: arming, or the last rebuild. */
  armedAt: number
  sending?: boolean
}

export interface PaneContinueTickDeps {
  exists: (paneId: string) => boolean
  limitLit: (paneId: string) => boolean
  promptFree: (paneId: string) => boolean
  /** Types the text; false when it did not go in. */
  send: (paneId: string, text: string) => Promise<boolean>
  /** Past the timeout, or a failed send: fall back to the Continue button. */
  giveUp: (paneId: string) => void
}

/**
 * The continues owed to panes, keyed by the pane's current id. A rebuild
 * hands the pane a new id; `rekey` moves what it is owed along with it, so a
 * second switch landing before the pane came back does not lose the continue
 * (the pane is then "at its limit, not yet resumed" until it is sent).
 */
export function createPaneContinueRegistry() {
  const pending = new Map<string, PendingContinue>()

  /** A pane re-armed (the next switch) is owed the newest text, once. */
  function arm(paneId: string, text: string, now: number): void {
    pending.set(paneId, { text, armedAt: now })
  }

  function rekey(oldId: string, newId: string, now: number): void {
    const entry = pending.get(oldId)
    if (!entry || oldId === newId) return
    pending.delete(oldId)
    // The new process gets the whole wait to come back to its prompt.
    pending.set(newId, { ...entry, armedAt: now })
  }

  function currentId(entry: PendingContinue): string | undefined {
    for (const [id, e] of pending) if (e === entry) return id
    return undefined
  }

  async function tick(now: number, deps: PaneContinueTickDeps): Promise<void> {
    for (const [paneId, entry] of [...pending]) {
      if (entry.sending || pending.get(paneId) !== entry) continue
      if (!deps.exists(paneId)) {
        // Mid-rebuild the pane is briefly under neither id; one that never
        // comes back is forgotten once the wait is over.
        if (now - entry.armedAt >= LOOP_FAILOVER_RESUME_TIMEOUT_MS) pending.delete(paneId)
        continue
      }
      const step = loopFailoverResumeStep({
        armedAt: entry.armedAt,
        now,
        limitLit: deps.limitLit(paneId),
        promptFree: deps.promptFree(paneId),
      })
      if (step === 'wait') continue
      if (step === 'give-up') {
        pending.delete(paneId)
        deps.giveUp(paneId)
        continue
      }
      entry.sending = true
      let ok = false
      try {
        ok = await deps.send(paneId, entry.text)
      } finally {
        const id = currentId(entry) ?? paneId
        if (pending.get(id) === entry) pending.delete(id)
        if (!ok) deps.giveUp(id)
      }
    }
  }

  return {
    arm,
    rekey,
    tick,
    has: (paneId: string) => pending.has(paneId),
    ids: () => [...pending.keys()],
    size: () => pending.size,
  }
}
