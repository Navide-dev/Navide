import { LOOP_FAILOVER_RESUME_TIMEOUT_MS, loopFailoverResumeStep } from './loopFailoverResume'
import type { SwitchCarry } from './switchCarryOver'

/** A "carry on" owed to a pane the usage limit stopped: typed once the pane
 *  is back at its prompt on the new account. */
export interface PendingContinue {
  text: string
  /** When the current wait began: arming, or the last rebuild. */
  armedAt: number
  /** It tells the pane to carry on after its usage limit, not only of what a
   *  restart cut off. */
  atLimit: boolean
  /** What it tells was cut off, for the text of a restart before it is sent. */
  carry?: SwitchCarry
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
    pending.set(paneId, { text, armedAt: now, atLimit: true })
  }

  /** What the text just armed is about. */
  function describe(paneId: string, atLimit: boolean, carry: SwitchCarry): void {
    const entry = pending.get(paneId)
    // Typed text goes back by itself (createCarriedDrafts).
    if (entry) Object.assign(entry, { atLimit, carry: { ...carry, draft: null } })
  }

  function rekey(oldId: string, newId: string, now: number): void {
    const entry = pending.get(oldId)
    if (!entry || oldId === newId) return
    pending.delete(oldId)
    // The new process gets the whole wait to come back to its prompt, and the
    // text itself: a send under way was to the old one.
    pending.set(newId, { ...entry, armedAt: now, sending: false })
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
    describe,
    rekey,
    tick,
    drop: (paneId: string): void => { pending.delete(paneId) },
    /** What the pane is owed, for a message of its own to say; not one already
     *  being typed. It stays owed, to a pane restarted meanwhile too, until
     *  `settle` hears that the message went in. */
    lend(paneId: string): PendingContinue | undefined {
      const entry = pending.get(paneId)
      if (!entry || entry.sending) return undefined
      entry.sending = true
      return entry
    },
    settle(paneId: string, entry: PendingContinue, sent: boolean, now: number): void {
      if (pending.get(paneId) !== entry) return
      if (sent) pending.delete(paneId)
      else Object.assign(entry, { sending: false, armedAt: now })
    },
    has: (paneId: string) => pending.has(paneId),
    text: (paneId: string) => pending.get(paneId)?.text,
    atLimit: (paneId: string) => pending.get(paneId)?.atLimit === true,
    carry: (paneId: string) => pending.get(paneId)?.carry,
    ids: () => [...pending.keys()],
    size: () => pending.size,
  }
}
