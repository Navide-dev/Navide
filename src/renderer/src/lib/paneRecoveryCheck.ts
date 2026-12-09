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
