/**
 * Restart to update from the owner's chat (backend/agent_team_backend/channels/app_update.py).
 *
 * The backend never sees the updater otherwise: main pushes its state on the Host socket
 * (`app.update.state`), answers `app.update_install.request` by running the same install
 * the in-app "Restart to update" button runs, and reports an install that did not take the
 * app down (`app.update_install.abandoned`) with the titles of the windows still open.
 */
import type { UpdateActionResult, UpdateState } from '../shared/updater'

export const APP_UPDATE_STATE = 'app.update.state'
export const APP_UPDATE_INSTALL_REQUEST = 'app.update_install.request'
export const APP_UPDATE_INSTALL_RESULT = 'app.update_install.result'
export const APP_UPDATE_INSTALL_ABANDONED = 'app.update_install.abandoned'

export interface AppUpdateClient {
  send(type: string, payload: Record<string, unknown>, timeoutMs: number): Promise<unknown>
}

/** What the backend needs of a state: no release notes, no error text. */
export function appUpdateStatePayload(state: UpdateState): Record<string, unknown> {
  return {
    status: state.status,
    currentVersion: state.currentVersion,
    ...(state.availableVersion ? { availableVersion: state.availableVersion } : {}),
  }
}

/**
 * Serve one install request. The answer goes out before the install starts, because
 * the install can take the app down synchronously; anything after that (a timeout, a
 * window that kept the app open) arrives as a state push or an abandoned event.
 */
export async function handleAppUpdateInstallRequest(
  client: AppUpdateClient,
  payload: unknown,
  getState: () => UpdateState | null,
  install: () => UpdateActionResult,
): Promise<void> {
  const record = typeof payload === 'object' && payload !== null && !Array.isArray(payload)
    ? payload as Record<string, unknown>
    : {}
  const requestId = typeof record.request_id === 'string' && record.request_id ? record.request_id : null
  if (requestId === null) return
  const state = getState()
  const ready = state?.status === 'downloaded'
  const response = {
    ok: ready,
    ...(state ? { state: appUpdateStatePayload(state) } : {}),
  }
  await client.send(APP_UPDATE_INSTALL_RESULT, { request_id: requestId, response }, 5_000).catch(() => {
    // The backend waits with its own timeout and tells the chat.
  })
  if (ready) install()
}
