/**
 * Restart to update from the owner's chat (backend/agent_team_backend/channels/app_update.py).
 *
 * The backend never sees the updater otherwise: main pushes its state on the Host socket
 * (`app.update.state`), answers `app.update_install.request` by running the same install
 * the in-app "Restart to update" button runs, and reports an install that did not take the
 * app down (`app.update_install.abandoned`) with the titles of the windows still open.
 * The chat's notice buttons ask for the rest over `app.update_action.request`: download a
 * minor or major update, retry after an error, or install past a plugin that kept a window
 * open.
 */
import type { UpdateActionResult, UpdateState } from '../shared/updater'

export const APP_UPDATE_STATE = 'app.update.state'
export const APP_UPDATE_INSTALL_REQUEST = 'app.update_install.request'
export const APP_UPDATE_INSTALL_RESULT = 'app.update_install.result'
export const APP_UPDATE_INSTALL_ABANDONED = 'app.update_install.abandoned'
export const APP_UPDATE_ACTION_REQUEST = 'app.update_action.request'

export type AppUpdateAction = 'download' | 'retry' | 'force-install'

export interface AppUpdateActions {
  download(): Promise<UpdateActionResult>
  retry(): Promise<UpdateActionResult>
  forceInstall(): UpdateActionResult
}

export interface AppUpdateClient {
  send(type: string, payload: Record<string, unknown>, timeoutMs: number): Promise<unknown>
}

/** What the backend needs of a state: no release notes, no error text. */
export function appUpdateStatePayload(state: UpdateState): Record<string, unknown> {
  return {
    status: state.status,
    currentVersion: state.currentVersion,
    ...(state.availableVersion ? { availableVersion: state.availableVersion } : {}),
    // Only patch releases download on their own: the backend offers the others.
    ...(state.severity ? { severity: state.severity } : {}),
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

/** Whether `action` can start from `state`; the updater itself guards the rest. */
function actionReady(action: AppUpdateAction, state: UpdateState | null): boolean {
  if (!state) return false
  if (action === 'download') return state.status === 'available' || (state.status === 'error' && !!state.availableVersion)
  if (action === 'force-install') return state.status === 'downloaded'
  return state.status !== 'downloading' && state.status !== 'installing' && state.status !== 'unsupported'
}

/**
 * Serve one notice button's request, like an install request: the answer goes out first,
 * then the action starts. Its outcome arrives as state pushes.
 */
export async function handleAppUpdateActionRequest(
  client: AppUpdateClient,
  payload: unknown,
  getState: () => UpdateState | null,
  actions: AppUpdateActions,
): Promise<void> {
  const record = typeof payload === 'object' && payload !== null && !Array.isArray(payload)
    ? payload as Record<string, unknown>
    : {}
  const requestId = typeof record.request_id === 'string' && record.request_id ? record.request_id : null
  if (requestId === null) return
  const action = record.action
  const known = action === 'download' || action === 'retry' || action === 'force-install'
  const state = getState()
  const ready = known && actionReady(action, state)
  const response = {
    ok: ready,
    ...(state ? { state: appUpdateStatePayload(state) } : {}),
  }
  await client.send(APP_UPDATE_INSTALL_RESULT, { request_id: requestId, response }, 5_000).catch(() => {
    // The backend waits with its own timeout and tells the chat.
  })
  if (!ready) return
  if (action === 'force-install') actions.forceInstall()
  else void (action === 'download' ? actions.download() : actions.retry()).catch(() => undefined)
}
