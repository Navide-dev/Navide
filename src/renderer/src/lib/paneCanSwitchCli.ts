/**
 * Whether a pane offers "Switch CLI": the pane menu item, the title-bar chip
 * and the chip under the Formatted view's input. A pane running a CLI only —
 * not a plain terminal, a sign-in pane or a restore placeholder.
 * ui.pane.setCli's own gates decide the rest.
 */
export function paneCanSwitchCli(pane: { agentKey: string; isLogin?: boolean; realized?: boolean }): boolean {
  return pane.agentKey !== 'terminal' && !pane.isLogin && pane.realized !== false
}
