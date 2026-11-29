import { FOLLOW_SWITCH_AGENT } from './accountFollowSwitch'

/**
 * One pane's restart for a forced account switch (plan fb667e, scheme A).
 *
 * A claude switch moves no credential: the pane is rebuilt through the resume
 * path onto the new account's own dir, keeping its scrollback, name and
 * bindings (the rebuild hands its identity to the replacement). A pane that
 * was mid-turn loses that turn; it is told apart so the user hears about it —
 * the badge, the toast and the bound chats — instead of finding a half-done
 * answer later.
 */
export interface SwitchRestartDeps {
  /** A turn is running in the pane right now. */
  running: (paneId: string) => boolean
  rebuild: (
    paneId: string,
    opts: {
      suppressBusyToast: true
      forceWhenRunning: true
      preserveScrollback?: boolean
      offerContinue?: boolean
      onReplaced: (newPaneId: string) => void
    },
  ) => Promise<string | undefined>
  /** Called once per pane whose running turn the restart cut off. */
  interrupted: (newPaneId: string, previousPaneId: string) => void
}

export async function restartPaneForAccountSwitch(
  paneId: string,
  agentKey: string,
  deps: SwitchRestartDeps,
): Promise<string | undefined> {
  const claude = agentKey === FOLLOW_SWITCH_AGENT
  const wasRunning = claude && deps.running(paneId)
  let replacement: string | null = null
  const failure = await deps.rebuild(paneId, {
    suppressBusyToast: true,
    forceWhenRunning: true,
    ...(claude ? { preserveScrollback: true } : {}),
    ...(wasRunning ? { offerContinue: true } : {}),
    onReplaced: (id) => { replacement = id },
  })
  if (failure === undefined && wasRunning && replacement) deps.interrupted(replacement, paneId)
  return failure
}

/**
 * Whether a forced switch of `agentKey` moves this pane. A claude pane fixed
 * to its own account (it does not follow the active one) stays where it is:
 * the backend does not count it either (ws_handlers._switch_reaches).
 */
export function switchMovesPane(paneId: string, agentKey: string, follows: (paneId: string) => boolean): boolean {
  return agentKey !== FOLLOW_SWITCH_AGENT || follows(paneId)
}
