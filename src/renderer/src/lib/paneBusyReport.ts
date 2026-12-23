/** The `busy` a pane reports to the registry: a message sent now would wait.
 *  Not for a pane whose CLI has ended or never started (exited / error):
 *  nothing is running there to finish, so a caller waiting for it to go idle
 *  would only ever time out. */
export function registryBusy(idleForMessaging: boolean, status: string): boolean {
  return status !== 'exited' && status !== 'error' && !idleForMessaging
}
