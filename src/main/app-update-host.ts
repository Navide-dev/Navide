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
 * `app.update.request` reads the state or settings, checks, downloads or changes settings
 * through the same functions the in-app controls call.
 */
import {
  CHECK_FAILURE_THRESHOLD_RANGE,
  DOWNLOAD_RETRY_COUNT_RANGE,
  INSTALL_TIMEOUT_SECONDS_RANGE,
  type UpdateActionResult,
  type UpdateSettingsResult,
  type UpdaterSettings,
  type UpdateState,
} from '../shared/updater'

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
export const APP_UPDATE_REQUEST = 'app.update.request'
export const APP_UPDATE_RESULT = 'app.update.result'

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

/** The updater as the owner's chat may drive it: the same functions the in-app controls call. */
export interface AppUpdateHost {
  getState: () => UpdateState | null
  install: () => UpdateActionResult
  check: () => Promise<UpdateActionResult>
  download: () => Promise<UpdateActionResult>
  getSettings: () => UpdaterSettings | null
  setSettings: (patch: Partial<UpdaterSettings>) => UpdateSettingsResult
}

/** A state for an agent: the backend payload plus download progress. */
function agentStatePayload(state: UpdateState): Record<string, unknown> {
  return {
    ...appUpdateStatePayload(state),
    ...(typeof state.percent === 'number' ? { percent: state.percent } : {}),
  }
}

const BOOLEAN_SETTINGS = ['autoCheck', 'autoDownload', 'autoInstallOnQuit', 'notifyOnCheckFailure', 'retryDownload'] as const
const INTEGER_SETTINGS = {
  checkFailureThreshold: CHECK_FAILURE_THRESHOLD_RANGE,
  downloadRetryCount: DOWNLOAD_RETRY_COUNT_RANGE,
  installTimeoutSeconds: INSTALL_TIMEOUT_SECONDS_RANGE,
} as const

/** A settings patch from the backend, or null when any key is unknown or any value is out of shape. */
export function parseUpdaterSettingsPatch(value: unknown): Partial<UpdaterSettings> | null {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return null
  const entries = Object.entries(value as Record<string, unknown>)
  if (entries.length === 0) return null
  const patch: Record<string, unknown> = {}
  for (const [key, item] of entries) {
    if ((BOOLEAN_SETTINGS as readonly string[]).includes(key)) {
      if (typeof item !== 'boolean') return null
    } else if (key === 'channel') {
      if (item !== 'stable' && item !== 'beta') return null
    } else if (Object.hasOwn(INTEGER_SETTINGS, key)) {
      const range = INTEGER_SETTINGS[key as keyof typeof INTEGER_SETTINGS]
      if (typeof item !== 'number' || !Number.isInteger(item) || item < range.min || item > range.max) return null
    } else {
      return null
    }
    patch[key] = item
  }
  return patch as Partial<UpdaterSettings>
}

function actionResponse(result: UpdateActionResult): Record<string, unknown> {
  return {
    ok: result.ok,
    state: agentStatePayload(result.state),
    ...(result.ok ? {} : { error_code: 'ACTION_FAILED' }),
  }
}

async function appUpdateResponse(record: Record<string, unknown>, host: AppUpdateHost): Promise<Record<string, unknown>> {
  switch (record.action) {
    case 'state': {
      const state = host.getState()
      return state ? { ok: true, state: agentStatePayload(state) } : { ok: false, error_code: 'NOT_READY' }
    }
    case 'check':
      return actionResponse(await host.check())
    case 'download': {
      // A download can run for minutes (with retries): start it and answer at once;
      // its progress reaches the backend as state pushes.
      const before = host.getState()
      if (!before) return { ok: false, error_code: 'NOT_READY' }
      if (before.status === 'downloading' || before.status === 'downloaded') {
        return { ok: true, started: false, state: agentStatePayload(before) }
      }
      if (before.status !== 'available' && before.status !== 'error') {
        return { ok: false, error_code: 'NOT_AVAILABLE', state: agentStatePayload(before) }
      }
      void host.download().catch(() => undefined)
      const after = host.getState() ?? before
      return { ok: true, started: true, state: agentStatePayload(after) }
    }
    case 'settings': {
      const settings = host.getSettings()
      return settings ? { ok: true, settings } : { ok: false, error_code: 'NOT_READY' }
    }
    case 'setSettings': {
      const patch = parseUpdaterSettingsPatch(record.patch)
      if (!patch) return { ok: false, error_code: 'INVALID_PATCH' }
      const before = host.getSettings()
      if (!before) return { ok: false, error_code: 'NOT_READY' }
      const result = host.setSettings(patch)
      return {
        ok: result.ok,
        settings: result.settings,
        before,
        ...(result.ok ? {} : { error_code: 'ACTION_FAILED' }),
      }
    }
    default:
      return { ok: false, error_code: 'UNKNOWN_ACTION' }
  }
}

/** Serve one updater request from the owner's chat: read the state or settings, check, download, or change settings. */
export async function handleAppUpdateRequest(
  client: AppUpdateClient,
  payload: unknown,
  host: AppUpdateHost,
): Promise<void> {
  const record = typeof payload === 'object' && payload !== null && !Array.isArray(payload)
    ? payload as Record<string, unknown>
    : {}
  const requestId = typeof record.request_id === 'string' && record.request_id ? record.request_id : null
  if (requestId === null) return
  let response: Record<string, unknown>
  try {
    response = await appUpdateResponse(record, host)
  } catch {
    response = { ok: false, error_code: 'ACTION_FAILED' }
  }
  await client.send(APP_UPDATE_RESULT, { request_id: requestId, response }, 5_000).catch(() => {
    // The backend waits with its own timeout and tells the chat.
  })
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
