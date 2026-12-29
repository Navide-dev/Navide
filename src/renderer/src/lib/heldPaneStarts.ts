// Panes whose folder the user has not allowed yet (backend folder_start). The
// pane stays where it is, nothing runs in it, and it starts by itself once the
// user allows the folder; everything that comes after a start waits with it.

import type { HeldStart } from '../platform/terminal/ports/terminalDock'

/** What useTerminal exposes for it. */
export interface HeldPaneRef {
  startHeld: HeldStart | null
  sessionId: string | null
  startHeldNow(byUser: boolean): Promise<void>
  declineHeldStart(): void
}

export interface HeldPane {
  messagingName?: string
  origin?: string
  roleKey?: string
  kickoffPrompt: string
  kickoffStatus: 'none' | 'pending' | 'sent' | 'failed' | 'unverified'
}

export interface HeldPaneStartsDeps {
  ref(paneId: string): HeldPaneRef | undefined
  pane(paneId: string): HeldPane | undefined
  /** The pane stopped preparing: it waits for the user. */
  onHeld(paneId: string): void
  /** Resolves once a CLI that just started takes text. */
  startupDone(paneId: string): Promise<void>
  /** An ACP pane that waits (lib/acpHost.ts keeps those). */
  acpWaits(paneId: string): boolean
  /** Queue a message; from '' is Navide itself. */
  send(name: string, task: string, from: string): void
  /** `waits`: the user is being asked about the folder; not so once they said no. */
  mayAnswer(terminalId: string, paneId: string): Promise<{ allowed: boolean; path?: string; waits?: boolean } | null>
  /** Answer the CLI's own question about its folder. */
  answerTrust(paneId: string): void
  /** Whether a watch on the pane's screen answers it already, once it may. */
  trustWatched(paneId: string): boolean
  changed(): void
  sleep(ms: number): Promise<void>
  /** Start panes that need not wait any more, a few at a time (startWaiting). */
  startInTurn(paneIds: string[]): void
  /** Whether startInTurn still has the pane to start. */
  inTurn(paneId: string): boolean
}

/** An answer can arrive before the start it is for has been refused. */
const JUST_ALLOWED_MS = 10_000

/** A start can be refused after the word that Guard went off: each pane is tried
 *  once more by itself. */
export function createLateStarts() {
  let offAt = 0
  let tried = new Set<string>()
  return {
    /** Guard went off; `waiting` are started for that already. */
    guardOff(waiting: string[]): void {
      offAt = Date.now()
      tried = new Set(waiting)
    },
    due(paneId: string): boolean {
      if (Date.now() - offAt >= JUST_ALLOWED_MS || tried.has(paneId)) return false
      tried.add(paneId)
      return true
    },
  }
}

export function createHeldPaneStarts(deps: HeldPaneStartsDeps) {
  /** Pane id to what follows its start. */
  const held = new Map<string, () => void>()
  const allowedAt = new Map<string, number>()
  /** Panes whose CLI asks about its folder while the user is asked first, with that folder. */
  const trust = new Map<string, string>()
  /** Those of them the user has a card for: not one whose folder they refused. */
  const carded = new Set<string>()
  const late = createLateStarts()

  function state(paneId: string): HeldStart['state'] | null {
    return deps.ref(paneId)?.startHeld?.state ?? null
  }

  /** Resolves once the pane has started or is closed, or the user refused; at
   *  once for any other pane. */
  async function settled(paneId: string): Promise<void> {
    while (held.has(paneId) && state(paneId) !== 'declined') {
      if (!deps.pane(paneId)) {
        held.delete(paneId)
        return
      }
      await deps.sleep(500)
    }
  }

  /** The start of `paneId` waits, or was refused; `settle` runs once it has started. */
  function hold(paneId: string, settle: () => void): void {
    const pane = deps.pane(paneId)
    if (!pane) return
    held.set(paneId, settle)
    deps.onHeld(paneId)
    if (pane.kickoffPrompt && pane.origin !== 'pipeline' && !pane.roleKey && queueTask(paneId, pane.kickoffPrompt)) {
      pane.kickoffPrompt = ''
      pane.kickoffStatus = 'none'
    }
    const start = deps.ref(paneId)?.startHeld
    if (start?.state !== 'waiting') return
    if (Date.now() - (allowedAt.get(start.path) ?? 0) < JUST_ALLOWED_MS) void startNow(paneId)
    else if (late.due(paneId)) deps.startInTurn([paneId])
  }

  /** The task of a pane that waits goes to its message queue, which outlives a
   *  restart of Navide and sends it once. False when the pane does not wait. */
  function queueTask(paneId: string, task: string, from = ''): boolean {
    const name = deps.pane(paneId)?.messagingName
    if (!task || !name || !(state(paneId) === 'waiting' || deps.acpWaits(paneId))) return false
    deps.send(name, task, from)
    return true
  }

  async function startNow(paneId: string): Promise<void> {
    const settle = held.get(paneId)
    const pane = deps.pane(paneId)
    const ref = deps.ref(paneId)
    if (!settle || !pane || !ref?.startHeld) return
    const kickoffStatus = pane.kickoffStatus
    // Shuts the message queue until the CLI's own launch prompt is out of the way.
    pane.kickoffStatus = 'pending'
    try {
      await ref.startHeldNow(false)
      pane.kickoffStatus = kickoffStatus
      if (ref.startHeld) {
        if (late.due(paneId)) deps.startInTurn([paneId])
        return
      }
      held.delete(paneId)
      settle()
      if (pane.kickoffStatus !== 'pending') {
        pane.kickoffStatus = 'pending'
        await deps.startupDone(paneId)
        pane.kickoffStatus = kickoffStatus
      }
    } finally {
      deps.changed()
    }
  }

  /** The user answered for `path` (folder_start.changed). */
  function answered(path: string, answer: string): void {
    const allowed = answer === 'approved'
    if (allowed) allowedAt.set(path, Date.now())
    for (const paneId of [...held.keys()]) {
      const ref = deps.ref(paneId)
      if (ref?.startHeld?.path !== path) continue
      if (allowed) void startNow(paneId)
      else ref.declineHeldStart()
    }
    for (const [paneId, folder] of [...trust]) {
      if (folder !== path) continue
      trust.delete(paneId)
      if (allowed) deps.answerTrust(paneId)
    }
  }

  /** The backend is back without its cards, or one ran out: every waiting start
   *  is asked for again. */
  function askAgain(): void {
    for (const paneId of waiting()) if (!deps.inTurn(paneId)) void startNow(paneId)
    answerTrusts()
  }

  function waiting(): string[] {
    return [...held.keys()].filter((paneId) => state(paneId) === 'waiting')
  }

  function answerTrusts(): void {
    for (const paneId of [...trust.keys()]) {
      trust.delete(paneId)
      deps.answerTrust(paneId)
    }
  }

  /** Guard went off, so no pane has to wait: those returned are to be started in
   *  turn. A CLI that only asks about its folder runs already and is answered here. */
  function guardOff(): string[] {
    const due = waiting()
    late.guardOff(due)
    for (const paneId of [...trust.keys()]) {
      if (!carded.has(paneId)) continue
      trust.delete(paneId)
      if (!deps.trustWatched(paneId)) deps.answerTrust(paneId)
    }
    return due
  }

  /** A pane's turn: it may have started, or been refused or closed, by now. */
  async function startWaiting(paneId: string): Promise<void> {
    if (state(paneId) === 'waiting') await startNow(paneId)
  }

  /** Whether Navide may answer the question this pane's CLI asks about its
   *  folder. No: the user is asked first, and it is answered once they allow it. */
  async function mayAnswer(paneId: string): Promise<boolean> {
    const terminalId = deps.ref(paneId)?.sessionId
    if (!terminalId) return false
    try {
      const reply = await deps.mayAnswer(terminalId, paneId)
      if (reply?.allowed === false && late.due(paneId)) return await mayAnswer(paneId)
      if (reply?.allowed === false) trust.set(paneId, reply.path ?? '')
      if (reply?.waits) carded.add(paneId)
      else carded.delete(paneId)
      return reply?.allowed === true
    } catch {
      return false  // not connected: the keys could not be sent either
    }
  }

  return { state, settled, hold, queueTask, answered, askAgain, guardOff, startWaiting, mayAnswer, trustWaits: (id: string) => trust.has(id) }
}
