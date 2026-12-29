// ui.pane.open's answer, and what a `requireResume` caller (a chat's wake) is told. Such a
// caller must get the pane back on its saved conversation or nothing: a pane that opened on
// a fresh session is never reported as realized to it, and every answer says which session
// the pane was launched on so the caller can check it is the one it asked for.

/** Outcomes that mean a CLI now runs the saved conversation (or already did). */
const RESUMED_OUTCOMES = new Set(['opened', 'already-open'])

/** A realize that was already running answers for whoever started it, which may not have
 *  required the saved conversation: a fresh open is a refusal for one that does. */
export function joinedRealizeOutcome<T extends string>(outcome: T, requireResume: boolean): T | 'fresh-refused' {
  return requireResume && outcome === 'fresh' ? 'fresh-refused' : outcome
}

export interface PaneOpenAnswer {
  realized: boolean
  reason: string
  paneId: string
  /** The session the pane was launched on: '' for a fresh one, null when not known. */
  launchedSessionId: string | null
}

export function paneOpenAnswer(opts: {
  paneId: string
  reason: string
  realized: boolean
  requireResume: boolean
  launchedSessionId: string | undefined
}): PaneOpenAnswer {
  const reason = joinedRealizeOutcome(opts.reason, opts.requireResume)
  const realized = opts.realized && (!opts.requireResume || RESUMED_OUTCOMES.has(reason))
  return { realized, reason, paneId: opts.paneId, launchedSessionId: opts.launchedSessionId ?? null }
}

/** The conversation an open pane is on now; '' or undefined when not known. A pane started
 *  fresh that only shows its saved conversation's id (`pinnedFromRestore`) is not on it, so
 *  it answers with what it was launched on. */
export function openPaneSessionId(
  pane: { launchedSessionId?: string; pinnedFromRestore?: boolean },
  sessionId: string,
): string | undefined {
  return pane.pinnedFromRestore ? pane.launchedSessionId : sessionId || pane.launchedSessionId
}

/** Wait out a realize still running for `pane`: under its own id, or under the placeholder id
 *  it replaced (a restore keys its realize by the placeholder). A restore marks the pane
 *  realized and registers it before it records the session it launched it on — it still
 *  awaits the backend's record in between — so an answer read in that gap carries no
 *  session, and a wake that requires the saved conversation refuses a pane that has it.
 *  Never rejects: a failed realize is answered from the pane as it stands. */
export async function realizeSettled(
  pane: { id: string; formerPaneIds?: readonly string[] },
  inFlight: (id: string) => Promise<unknown> | undefined,
): Promise<void> {
  for (const id of [pane.id, ...(pane.formerPaneIds ?? [])]) {
    const pending = inFlight(id)
    if (pending) await pending.catch(() => undefined)
  }
}

/** A pane as far as "who runs which conversation" goes: a realized pane's own session, or
 *  the session a placeholder would be restored onto (normalized either way). */
export interface SessionHolder {
  id: string
  agentKey: string
  sessionId: string
  realized: boolean
  restoring: boolean
}

/** Whether a pane other than `paneId` runs, is being restored onto, or is queued in this
 *  cold restore (`scheduled`) for the same conversation: opening `paneId` onto it too would
 *  put a second CLI on one session. */
export function sessionHeldElsewhere(
  holders: readonly SessionHolder[],
  paneId: string,
  agentKey: string,
  sessionId: string,
  scheduled: ReadonlySet<string>,
): boolean {
  if (!sessionId) return false
  return holders.some((h) => h.id !== paneId && h.agentKey === agentKey && h.sessionId === sessionId
    && (h.realized || h.restoring || scheduled.has(h.id)))
}

/** Whether a pane other than `paneId` runs this conversation now, or is being restored onto
 *  it. A pane stays realized after its CLI ended, so `ended` says which ones have. */
export function sessionRunningElsewhere(
  holders: readonly SessionHolder[], paneId: string, agentKey: string, sessionId: string, ended: (id: string) => boolean,
): boolean {
  const running = holders.filter((h) => h.restoring || (h.realized && !ended(h.id)))
  return sessionHeldElsewhere(running, paneId, agentKey, sessionId, new Set())
}

/** Conversations a chat's wake brought back, which a later restore must not open a second
 *  time. A wake claims its session when it starts and keeps it only when it opened; any
 *  other outcome lets restores of that session through again, as they are on main. */
export class WakeClaims {
  private readonly held = new Set<string>()
  private readonly byPane = new Map<string, string>()

  claim(paneId: string, sessionKey: string): void {
    this.held.add(sessionKey)
    this.byPane.set(paneId, sessionKey)
  }

  settle(paneId: string, outcome: string): void {
    const sessionKey = this.byPane.get(paneId)
    this.byPane.delete(paneId)
    if (sessionKey !== undefined && !RESUMED_OUTCOMES.has(outcome)) this.held.delete(sessionKey)
  }

  holds(sessionKey: string): boolean {
    return this.held.has(sessionKey)
  }
}
