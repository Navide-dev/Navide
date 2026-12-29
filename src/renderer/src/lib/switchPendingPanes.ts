import { reactive } from 'vue'

/** Where a pane stands while a switch the user made has not reached it. */
export type SwitchPendingState =
  | 'queued' // next in line, or tried and tried again by itself
  | 'waiting-turn'
  | 'background' // only background work left: never restarted by itself
  | 'needs-user' // an answer or unsent text on it: moves by itself afterwards
  | 'failed' // could not be moved: from now on tried only now and then
  | 'no-resume' // its conversation cannot be resumed: reopening it moves nothing
  | 'newer-conversation' // held back for a newer conversation: goes on once that is settled
  | 'background-stopped' // moved; its background work ended with the old process

export interface SwitchPendingPane {
  agentKey: string
  workspace: string
  target: string
  state: SwitchPendingState
  since: number
  attempts: number
  /** Failed tries that count toward SWITCH_MAX_FAILURES: any but a wait for the
   *  pane itself, or on the user's own switch those that had closed it. */
  failures: number
  /** Its last try had closed it, so what is closed now was not the user's doing. */
  closed?: boolean
  /** Nobody at the window asked for it. */
  unattended?: boolean
  /** The user or an agent asked for this switch: typed text and a question are
   *  taken along, so the pane does not wait for the user over them. */
  asked?: boolean
  notBefore: number
  told: boolean
  /** The user pressed "switch now": its background work may be stopped. */
  consent: boolean
  turnEnded: boolean
  logged: Set<string>
}

/** The wait before each next try; the last one repeats. */
export const SWITCH_RETRY_MS = [2_000, 10_000, 60_000]
/** After this many failures the user is told, and the pane is tried less often. */
export const SWITCH_MAX_FAILURES = 5
/** The wait between those later tries. */
export const SWITCH_SLOW_RETRY_MS = 10 * 60_000
const TOLD = new Set<SwitchPendingState>(['background', 'needs-user', 'failed', 'no-resume', 'newer-conversation'])
/** A state must last this long before the user is told about it. */
export const SWITCH_ATTENTION_DELAY_MS = 3_000
const RETRIED = new Set(['busy', 'locked', 'probe-failed', 'error'])
const NO_RESUME = new Set(['no-session', 'not-resumable'])
const GONE = new Set(['missing-pane', 'spawn-failed'])
/** What an activity event that opens a turn is called (app.py _USER_PROMPT_DETAILS). */
const PROMPT_DETAILS = new Set(['user', 'prompt', 'user_message'])

/** Each pane a user's account switch still has to reach, until it is there. */
export function createSwitchPendingPanes(deps: {
  log: (paneId: string, workspace: string, line: string) => void
  attention: (count: number, agentKey: string, target: string) => void
  now?: () => number
  setTimer?: (fn: () => void, ms: number) => unknown
}) {
  const now = deps.now ?? Date.now
  const setTimer = deps.setTimer ?? ((fn, ms) => setTimeout(fn, ms))
  const panes = reactive(new Map<string, SwitchPendingPane>())
  const successors = new Map<string, string>()
  let timer: unknown = null

  /** One line per state and reason: a repeated failure is not logged again. */
  function write(id: string, pane: SwitchPendingPane, what: string): void {
    if (pane.logged.has(what)) return
    pane.logged.add(what)
    deps.log(id, pane.workspace, `${what} target=${pane.target.slice(0, 8)} try=${pane.attempts}`)
  }

  function tellLater(): void {
    timer ??= setTimer(() => {
      timer = null
      const due = [...panes.values()].filter((p) => !p.told && TOLD.has(p.state))
      for (const p of due) p.told = true
      for (const key of new Set(due.map((p) => `${p.agentKey}\n${p.target}`))) {
        const group = due.filter((p) => `${p.agentKey}\n${p.target}` === key)
        deps.attention(group.length, group[0].agentKey, group[0].target)
      }
    }, SWITCH_ATTENTION_DELAY_MS)
  }

  function mark(id: string, state: SwitchPendingState, reason = ''): void {
    const pane = panes.get(id)
    if (!pane) return
    pane.state = state
    write(id, pane, reason ? `${state} reason=${reason}` : state)
    if (!pane.told && TOLD.has(state)) tellLater()
  }

  const spent = (pane: SwitchPendingPane): boolean => pane.failures >= SWITCH_MAX_FAILURES

  /** The pane that stands in this one's place now: one restarted more than
   *  once is followed to the last, over no more steps than there are records. */
  function successor(id: string): string | undefined {
    let to = successors.get(id)
    for (let next = to && successors.get(to), steps = 0; next && steps < successors.size; next = successors.get(next), steps++) to = next
    return to
  }

  return {
    has: (id: string) => panes.has(id),
    /** Listed, and not out of quick tries on another account: only a switch,
     *  not another check of the same one, starts those over. */
    follows: (id: string, target: string): boolean => {
      const pane = panes.get(id)
      return !!pane && (!spent(pane) || pane.target === target)
    },
    get: (id: string) => panes.get(id),
    mark,
    drop: (id: string) => { panes.delete(id) },
    prune(alive: ReadonlySet<string>): void {
      for (const id of panes.keys()) if (!alive.has(id)) panes.delete(id)
      // One in between may be closed while the pane after it lives.
      const over = [...successors.keys()].filter((from) => !alive.has(successor(from)!))
      for (const from of over) successors.delete(from)
    },
    /** A switch reaches for this pane; a newer one replaces the older target. */
    track(id: string, pane: Pick<SwitchPendingPane, 'agentKey' | 'workspace' | 'target' | 'unattended' | 'asked'>): void {
      const prior = panes.get(id)
      if (prior?.target === pane.target && prior.state !== 'background-stopped' && !spent(prior)) {
        if (pane.asked) prior.asked = true
        // The user now asks for it too.
        if (prior.unattended && !pane.unattended) Object.assign(prior, { unattended: false, failures: 0 })
        return
      }
      panes.set(id, { ...pane, state: 'queued', since: now(), attempts: 0, failures: 0, notBefore: 0, told: false, consent: false, turnEnded: false, logged: new Set() })
      mark(id, 'queued')
    },
    /** It waits for the pane itself, not for a retry: once free it goes at once. */
    wait(id: string, state: SwitchPendingState): void {
      const pane = panes.get(id)
      if (!pane || spent(pane)) return
      pane.notBefore = 0
      pane.attempts = 0
      if (pane.state !== state) mark(id, state)
    },
    due: (id: string) => now() >= (panes.get(id)?.notBefore ?? 0),
    consent(id: string): void {
      const pane = panes.get(id)
      if (pane) pane.consent = true
    },
    replaced(from: string, to: string): void {
      const pane = panes.get(from)
      if (!pane) return
      panes.delete(from)
      panes.set(to, pane)
      successors.set(from, to)
    },
    /** A restart that is not this switch's put a new pane in its place: nothing
     *  is left for the switch to do with it, and its old id is no failure. */
    movedElsewhere(from: string, to: string): void {
      panes.delete(from)
      successors.set(from, to)
    },
    /** The pane a restart put in this one's place. */
    successor,
    /** A restart onto `target` begins; a target changed later shows in finish. */
    begin(id: string, target: string): void {
      const pane = panes.get(id)
      if (pane) pane.target = target
    },
    /** How that restart went. `again` is the pane to restart once more. */
    finish(
      from: string, failure: string | undefined, target: string,
      seen: { needsUser: boolean; stoppedBackground: boolean; closed?: boolean },
    ): { again?: string; failed: boolean } {
      const id = successors.get(from) ?? from
      const pane = panes.get(id)
      // Another restart of the same pane already put a new one in its place.
      if (failure === 'missing-pane' && id !== from) return { failed: false }
      if (!pane) return { failed: failure !== undefined }
      // Gone while it waited its turn, closed or reopened by someone else: no news.
      if (failure === 'missing-pane' && pane.unattended) {
        panes.delete(id)
        return { failed: false }
      }
      // Another pane runs its conversation, on the account that one is moved to.
      if (failure === 'open-elsewhere') {
        panes.delete(id)
        return { failed: false }
      }
      if (failure === undefined) {
        if (pane.target !== target) return { again: id, failed: false }
        write(id, pane, `moved after=${Math.round((now() - pane.since) / 1000)}s`)
        if (seen.stoppedBackground) mark(id, 'background-stopped')
        else panes.delete(id)
        return { failed: false }
      }
      if (failure !== 'busy' && failure !== 'session-drifted' && (pane.unattended || seen.closed)) pane.failures++
      pane.closed = seen.closed
      if (RETRIED.has(failure)) {
        const quick = SWITCH_RETRY_MS[Math.min(pane.attempts++, SWITCH_RETRY_MS.length - 1)]
        pane.notBefore = now() + (spent(pane) && failure !== 'busy' ? SWITCH_SLOW_RETRY_MS : quick)
        // "Switch now" was about the work it had then, not what it has at a later try.
        if (spent(pane)) pane.consent = false
        mark(id, spent(pane) ? 'failed' : failure !== 'busy' ? 'queued' : seen.needsUser ? 'needs-user' : 'waiting-turn', failure)
        return { again: id, failed: false }
      }
      mark(id, failure === 'session-drifted' ? 'newer-conversation' : NO_RESUME.has(failure) ? 'no-resume' : 'failed', failure)
      if (GONE.has(failure)) panes.delete(id)
      // It waits for the user's choice; its mark and the reminder say so.
      return { failed: failure !== 'session-drifted' }
    },
    /** "Background work stopped" stays through the turn that carries the work
     *  on, and leaves with the prompt that opens the next one. */
    turn(id: string, event: string | undefined, detail = ''): void {
      const pane = panes.get(id)
      if (pane?.state !== 'background-stopped') return
      if (event === 'turn_complete') pane.turnEnded = true
      else if (pane.turnEnded && PROMPT_DETAILS.has(detail)) panes.delete(id)
    },
  }
}
