/**
 * Lock now from a paired phone (backend/agent_team_backend/app_lock_host.py).
 *
 * The backend asks with `app.lock.request` on the Host socket and main answers
 * `app.lock.result` after running the same lock the "Lock Now" menu item runs.
 * `action: "status"` reads, without changing anything, whether App Lock is on
 * and when it locks by itself. There is no unlock request: a phone can only lock.
 */
import type { AppLockSettings } from '../shared/appLock'

export const APP_LOCK_REQUEST = 'app.lock.request'
export const APP_LOCK_RESULT = 'app.lock.result'

export interface AppLockClient {
  send(type: string, payload: Record<string, unknown>, timeoutMs: number): Promise<unknown>
}

export interface AppLockHost {
  /** Lock every window; false when App Lock is off or already locked. */
  lock: () => boolean
  isLocked: () => boolean
  status: () => { settings: AppLockSettings, locked: boolean }
}

export async function handleAppLockRequest(client: AppLockClient, payload: unknown, host: AppLockHost): Promise<void> {
  const record = typeof payload === 'object' && payload !== null && !Array.isArray(payload)
    ? payload as Record<string, unknown>
    : {}
  const requestId = typeof record.request_id === 'string' && record.request_id ? record.request_id : null
  if (requestId === null) return
  let response: Record<string, unknown>
  try {
    if (record.action === 'status') {
      const { settings, locked } = host.status()
      response = {
        ok: true,
        locked,
        enabled: settings.enabled,
        idleMinutes: settings.idleMinutes,
        lockOnScreenLock: settings.lockOnScreenLock,
        lockOnSuspend: settings.lockOnSuspend,
        lockOnStart: settings.lockOnStart,
      }
    } else {
      host.lock()
      const locked = host.isLocked()
      response = locked ? { ok: true, locked } : { ok: false, locked, error_code: 'NOT_ENABLED' }
    }
  } catch {
    response = { ok: false, error_code: 'ACTION_FAILED' }
  }
  await client.send(APP_LOCK_RESULT, { request_id: requestId, response }, 5_000).catch(() => {
    // The backend waits with its own timeout.
  })
}
