/**
 * After an account switch, an app restore or a backend restart, every pane the
 * event touched is checked on its own (plan 0-2-55_72703f G4): its CLI is
 * alive, on the right account, not parked on a dialog, and its queued messages
 * move. A problem gets one remedy; what is still wrong a little later is told
 * to the user, pane by pane. 12-09 03:45: a switch left ~50 panes on Claude's
 * account dialog for six hours, and nothing looked.
 */

/** How long after the event the panes are looked at: a resumed CLI reloads
 *  its transcript first, and a queued switch restarts busy panes later. */
export const PANE_CHECK_DELAY_MS = 90_000
/** How long a remedy gets before the pane is looked at again. */
export const PANE_RECHECK_MS = 30_000

export type PaneProblem =
  | 'exited'
  | 'still-starting'
  | 'account-dialog'
  | 'limit-menu'
  | 'login-expired'
  | 'wrong-account'
  | 'queue-stuck'
  | 'resume-menu' // stopped on Claude's resume menu, which Navide did not answer

export type PaneRemedy = 'reopen' | 'answer-dialog' | 'leave-menu' | 'pump'

export interface PaneCheckInput {
  /** The pane's badge status (displayStatus, else the PTY status). */
  status: string | undefined
  /** The CLI's PTY is there. */
  hasPty: boolean
  /** Dead before the event, and so not the event's doing: left alone. */
  deadBefore: boolean
  /** Claude Code's "This session belongs to another account" is up. */
  accountDialog: boolean
  /** Claude's usage-limit menu is up while the pane is not out of quota: a
   *  menu the switch should have taken away. */
  staleLimitMenu: boolean
  /** The CLI printed that its login expired. */
  loginExpired: boolean
  /** A pane that follows the live account runs on another one, while idle
   *  (a busy one is restarted once it is idle). */
  wrongAccount: boolean
  /** Messages waiting for this pane. */
  queued: number
  /** Nothing holds delivery to it (deliveryHoldKey is null). */
  deliveryOpen: boolean
}

/** What is wrong with one pane, most fundamental first. */
export function paneProblems(input: PaneCheckInput): PaneProblem[] {
  const dead = !input.hasPty || input.status === 'exited' || input.status === 'error'
  if (dead) return input.deadBefore ? [] : ['exited']
  if (input.status === 'starting') return ['still-starting']
  const out: PaneProblem[] = []
  if (input.accountDialog) out.push('account-dialog')
  if (input.staleLimitMenu) out.push('limit-menu')
  if (input.loginExpired) out.push('login-expired')
  if (input.wrongAccount) out.push('wrong-account')
  // Open and still waiting: the queue is not moving.
  if (input.queued > 0 && input.deliveryOpen) out.push('queue-stuck')
  return out
}

/** The one remedy a problem gets; null when only the user can fix it. */
export function remedyFor(problem: PaneProblem): PaneRemedy | null {
  switch (problem) {
    case 'exited':
    case 'wrong-account':
      return 'reopen'
    case 'account-dialog':
      return 'answer-dialog'
    case 'limit-menu':
      return 'leave-menu'
    case 'queue-stuck':
      return 'pump'
    default:
      return null
  }
}

/** The remedies for a pane's problems, each once, in order. */
export function remediesFor(problems: readonly PaneProblem[]): PaneRemedy[] {
  const out: PaneRemedy[] = []
  for (const problem of problems) {
    const remedy = remedyFor(problem)
    if (remedy && !out.includes(remedy)) out.push(remedy)
  }
  return out
}

export interface UnrecoveredPane {
  name: string
  problems: PaneProblem[]
}

/** One line per pane, "name: what is wrong", for the notice. `label` turns a
 *  problem into the user's words. */
export function unrecoveredLines(rows: readonly UnrecoveredPane[], label: (p: PaneProblem) => string, sep: string): string {
  return rows.map((row) => `${row.name}${sep}${row.problems.map(label).join(', ')}`).join('\n')
}

/** How long a switch's snapshot of dead panes stands for later events of the
 *  same switch (its queued restarts, its settle). */
export const SWITCH_SNAPSHOT_TTL_MS = 30 * 60_000

export interface SwitchSnapshot {
  at: number
  dead: ReadonlySet<string>
  /** A check for this switch has run: the next switch that begins is a new
   *  one, and takes a snapshot of its own. */
  checked: boolean
}

/** A switch of `agentKey` ('' when it names no CLI) began: remember the panes
 *  dead at that moment. A fresh snapshot no check has used yet belongs to the
 *  same switch (a queued one is seen at its request and again when it
 *  applies) and is kept; a checked or stale one is replaced. */
export function noteSwitchStart(
  snapshots: Map<string, SwitchSnapshot>,
  agentKey: string | undefined,
  deadNow: Iterable<string>,
  now: number,
): void {
  const key = agentKey || ''
  const kept = snapshots.get(key)
  if (kept && !kept.checked && now - kept.at < SWITCH_SNAPSHOT_TTL_MS) return
  snapshots.set(key, { at: now, dead: new Set(deadNow), checked: false })
}

/** A check for `agentKey`'s switch ran. Its snapshot stays for later events
 *  of that switch (a settle), until the next switch begins. */
export function markSwitchChecked(snapshots: Map<string, SwitchSnapshot>, agentKey: string | undefined): void {
  const kept = snapshots.get(agentKey || '')
  if (kept) kept.checked = true
}

/** The panes dead before the switch a check is for: that CLI's fresh
 *  snapshot ('' for a switch naming none; another CLI's says nothing about
 *  it), or the panes dead now when there is none. */
export function deadBeforeSwitch(
  snapshots: ReadonlyMap<string, SwitchSnapshot>,
  agentKey: string | undefined,
  deadNow: Iterable<string>,
  now: number,
): ReadonlySet<string> {
  const snap = snapshots.get(agentKey || '')
  return snap && now - snap.at < SWITCH_SNAPSHOT_TTL_MS ? snap.dead : new Set(deadNow)
}
