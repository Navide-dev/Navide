// The main process' heartbeat to the backend (plan mac-1129_572d9a, B2).
//
// On 2026-11-29 macOS suspended this process when swap ran out and the window
// froze for ten hours while the backend kept running unaware. A suspended
// process cannot report itself, so it reports that it is running instead: a
// POST every HEARTBEAT_INTERVAL_MS, and the backend tells the user when they
// stop (backend/agent_team_backend/app_heartbeat.py). Fire and forget — a
// missed beat costs nothing here; the backend waits out several of them.

export const HEARTBEAT_INTERVAL_MS = 15_000
export const HEARTBEAT_TIMEOUT_MS = 5_000

export interface HeartbeatTarget {
  host: string
  port: number
  /** The main process' bearer; the backend accepts a beat only with it. */
  hostSessionToken: string
}

type Fetch = (url: string, init: { method: string; headers: Record<string, string>; signal: AbortSignal }) => Promise<unknown>

export function startAppHeartbeat(
  target: () => HeartbeatTarget | null,
  fetchFn: Fetch = fetch as unknown as Fetch,
  intervalMs = HEARTBEAT_INTERVAL_MS,
): () => void {
  const timer = setInterval(() => {
    const t = target()
    if (!t || !t.hostSessionToken) return
    fetchFn(`http://${t.host}:${t.port}/app/heartbeat`, {
      method: 'POST',
      headers: { authorization: `Bearer ${t.hostSessionToken}` },
      signal: AbortSignal.timeout(HEARTBEAT_TIMEOUT_MS),
    }).catch(() => {})
  }, intervalMs)
  timer.unref?.()
  return () => clearInterval(timer)
}
