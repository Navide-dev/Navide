// cli_open_agent(session_id) onto a conversation a pane of this workspace
// already held: that pane is brought back in place (same name, same slot, its
// queue, chat binding, jobs, aliases, commander identity and children moved to
// the new id by the replace path) instead of a second pane being opened beside
// it. G3: the IDA commander's "-續" pane inherited none of that.

/** A pane as far as resuming in place goes. */
export interface ResumeCandidate {
  id: string
  agentKey: string
  workspacePath: string
  /** Its messaging name. */
  name: string
  /** The session it runs, or a placeholder would be restored onto (normalized). */
  sessionId: string
  realized: boolean
  /** Its CLI failed to start or ended. */
  ended: boolean
}

/**
 * The pane to resume in place for a spawn asking for `sessionId` under `name`,
 * or null to open a new pane as before.
 *
 * A pane whose CLI still runs is never taken: that would end work in flight. A
 * placeholder is taken only for its own session, which is all it can reopen.
 * An exited pane is also taken by name, onto the asked-for session (the same
 * role resumed from another conversation, e.g. one from before a sign-in).
 */
export function findResumeHolder(
  panes: readonly ResumeCandidate[],
  ask: { agentKey: string; workspacePath: string; sessionId: string; name: string },
): ResumeCandidate | null {
  if (!ask.sessionId) return null
  const mine = panes.filter((p) => p.workspacePath === ask.workspacePath && p.agentKey === ask.agentKey)
  const bySession = mine.find((p) => p.sessionId === ask.sessionId && (p.realized ? p.ended : true))
  if (bySession) return bySession
  return mine.find((p) => p.realized && p.ended && !!ask.name && p.name === ask.name) ?? null
}
