import { readFileSync, renameSync, writeFileSync } from 'node:fs'

// Settings → System → Privacy & network → "Marketplace trust refresh": whether
// main re-checks installed plugins' trust state against the Registry every
// 15 minutes. Default on. Turning it off stops only this background refresh:
// installing or updating a plugin still fetches the Registry's trust data live
// (pluginIpc.ts verifyRegistryPackage / refreshTakedownList), which never
// reads this setting. The file lives under the Electron userData dir; the
// caller resolves the path (electron-free, like updater-settings.ts).

export const TRUST_REFRESH_INTERVAL_MS = 15 * 60 * 1000

export function readTrustRefreshEnabled(filePath: string): boolean {
  try {
    const doc = JSON.parse(readFileSync(filePath, 'utf-8')) as unknown
    if (doc && typeof doc === 'object' && typeof (doc as Record<string, unknown>).trustRefresh === 'boolean') {
      return (doc as { trustRefresh: boolean }).trustRefresh
    }
  } catch {
    // Missing or unreadable: the default.
  }
  return true
}

/** Persist atomically (write temp + rename); returns the stored value. */
export function writeTrustRefreshEnabled(filePath: string, enabled: boolean): boolean {
  const tmp = `${filePath}.tmp`
  writeFileSync(tmp, JSON.stringify({ trustRefresh: enabled }, null, 2), 'utf-8')
  renameSync(tmp, filePath)
  return enabled
}

export interface TrustRefreshSchedule {
  /** Called once main is ready: runs a refresh and arms the interval when on. */
  start(): void
  /** Off clears the interval; on (after start) runs a refresh and re-arms it. */
  setEnabled(enabled: boolean): void
}

export function createTrustRefreshSchedule(opts: {
  refresh: () => void
  enabled: boolean
  intervalMs?: number
  setInterval?: (fn: () => void, ms: number) => { unref?: () => void }
  clearInterval?: (timer: { unref?: () => void }) => void
}): TrustRefreshSchedule {
  const every = opts.setInterval ?? ((fn, ms) => setInterval(fn, ms))
  const stop = opts.clearInterval ?? ((timer) => clearInterval(timer as ReturnType<typeof setInterval>))
  const intervalMs = opts.intervalMs ?? TRUST_REFRESH_INTERVAL_MS
  let enabled = opts.enabled
  let started = false
  let timer: { unref?: () => void } | null = null

  const arm = (): void => {
    if (timer) return
    opts.refresh()
    timer = every(opts.refresh, intervalMs)
    timer.unref?.()
  }
  const disarm = (): void => {
    if (!timer) return
    stop(timer)
    timer = null
  }

  return {
    start() {
      started = true
      if (enabled) arm()
    },
    setEnabled(next) {
      enabled = next
      if (!started) return
      if (enabled) arm()
      else disarm()
    },
  }
}

// The settings registry's "marketplace.trustRefresh" reaches the switch over
// the Host socket (backend/agent_team_backend/marketplace_trust_refresh.py),
// the way it reaches the updater settings (app-update-host.ts).
export const TRUST_REFRESH_REQUEST = 'marketplace.trust_refresh.request'
export const TRUST_REFRESH_RESULT = 'marketplace.trust_refresh.result'

export interface TrustRefreshHost {
  get: () => boolean
  set: (enabled: boolean) => boolean
}

export interface TrustRefreshClient {
  send(type: string, payload: Record<string, unknown>, timeoutMs: number): Promise<unknown>
}

/** Answer one `get` / `set` request; a malformed one without an id is ignored. */
export async function handleTrustRefreshRequest(
  client: TrustRefreshClient,
  payload: unknown,
  host: TrustRefreshHost,
): Promise<void> {
  const record = typeof payload === 'object' && payload !== null && !Array.isArray(payload)
    ? payload as Record<string, unknown>
    : {}
  const requestId = typeof record.request_id === 'string' && record.request_id ? record.request_id : null
  if (requestId === null) return
  let response: Record<string, unknown>
  try {
    if (record.action === 'get') response = { ok: true, enabled: host.get() }
    else if (record.action === 'set' && typeof record.enabled === 'boolean') response = { ok: true, enabled: host.set(record.enabled) }
    else response = { ok: false, error_code: 'BAD_REQUEST' }
  } catch {
    response = { ok: false, error_code: 'ACTION_FAILED' }
  }
  await client.send(TRUST_REFRESH_RESULT, { request_id: requestId, response }, 5_000).catch(() => {
    // The backend waits with its own timeout.
  })
}
