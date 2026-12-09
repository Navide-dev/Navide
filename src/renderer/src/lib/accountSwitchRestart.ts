import { FOLLOW_SWITCH_AGENT } from './accountFollowSwitch'

/**
 * One pane's restart for a forced account switch (plan fb667e, scheme A).
 *
 * A claude switch moves no credential: the pane is rebuilt through the resume
 * path onto the new account's own dir, keeping its scrollback, name and
 * bindings (the rebuild hands its identity to the replacement). A pane that
 * was mid-turn loses that turn; it is told apart so the user hears about it —
 * the badge, the toast and the bound chats — instead of finding a half-done
 * answer later. A pane the usage limit had stopped is told to carry on once it
 * is back, as an automatic switch's restart already does.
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
  /** The pane is stopped at its usage limit (the limit menu, or the limit
   *  sentence lit) right now. Optional: callers without it never continue. */
  atLimit?: (paneId: string) => boolean
  /** Called once per pane the usage limit had stopped, after it came back on
   *  the new account: tell it (and whoever opened it) to carry on. */
  resumedFromLimit?: (newPaneId: string, previousPaneId: string) => void
  /** Called as soon as a pane the usage limit had stopped has its
   *  replacement, before the resumed CLI repaints its history: that repaint
   *  shows the old limit banner again, which is not the new account's. */
  replacedAtLimit?: (newPaneId: string, previousPaneId: string) => void
}

export async function restartPaneForAccountSwitch(
  paneId: string,
  agentKey: string,
  deps: SwitchRestartDeps,
): Promise<string | undefined> {
  const claude = agentKey === FOLLOW_SWITCH_AGENT
  const wasRunning = claude && deps.running(paneId)
  const wasAtLimit = claude && (deps.atLimit?.(paneId) ?? false)
  let replacement: string | null = null
  const failure = await deps.rebuild(paneId, {
    suppressBusyToast: true,
    forceWhenRunning: true,
    ...(claude ? { preserveScrollback: true } : {}),
    ...(wasRunning ? { offerContinue: true } : {}),
    onReplaced: (id) => {
      replacement = id
      if (wasAtLimit) deps.replacedAtLimit?.(id, paneId)
    },
  })
  if (failure === undefined && wasRunning && replacement) deps.interrupted(replacement, paneId)
  if (failure === undefined && wasAtLimit) deps.resumedFromLimit?.(replacement ?? paneId, paneId)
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
