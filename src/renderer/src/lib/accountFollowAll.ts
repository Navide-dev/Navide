/**
 * "Every fixed pane follows the account again", asked for by an agent
 * (cli_account_switch follow_all): what this window does with each of its
 * fixed panes. One not opened yet only gets the follow mark; one that runs is
 * reopened, now or once it is free; the rest are left alone, with the reason.
 */
export interface FollowAllPane {
  paneId: string
  name: string
  workspacePath: string
  /** The account it is fixed to, by name. */
  from: string
  realized: boolean
  opening: boolean
  busy: boolean
  isLogin: boolean
  remote: boolean
  onKey: boolean
  hasConversation: boolean
  /** An account switch of this pane already waits. */
  queued: boolean
}

export type FollowAllRow = Pick<FollowAllPane, 'paneId' | 'name' | 'workspacePath' | 'from'> & { reason?: string }

export type FollowAllPlan = Record<'marked' | 'restarting' | 'waiting' | 'skipped', FollowAllRow[]>

/** `keyForNewPanes`: the user chose an API key for new panes. A pane that is
 *  opened later without an account of its own would start on it. */
export function planFollowAll(panes: readonly FollowAllPane[], keyForNewPanes: boolean): FollowAllPlan {
  const plan: FollowAllPlan = { marked: [], restarting: [], waiting: [], skipped: [] }
  for (const p of panes) {
    const { paneId, name, workspacePath, from } = p
    const reason = p.onKey ? 'api-key'
      : p.isLogin ? 'sign-in-pane'
        : p.remote ? 'remote-pane'
          : p.opening ? 'opening'
            : p.queued ? 'already-queued'
              : !p.realized && keyForNewPanes ? 'would-use-api-key'
                : p.realized && !p.hasConversation ? 'no-conversation' : undefined
    const row = { paneId, name, workspacePath, from, ...(reason ? { reason } : {}) }
    plan[reason ? 'skipped' : !p.realized ? 'marked' : p.busy ? 'waiting' : 'restarting'].push(row)
  }
  return plan
}
