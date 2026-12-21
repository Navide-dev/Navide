/**
 * Read-only settings state for a paired phone
 * (backend/agent_team_backend/host_settings_state.py).
 *
 * The backend asks with `app.settings_state.request` on the Host socket and
 * main answers `app.settings_state.result` from its live state: whether agents
 * may control the browser, and how many Navide plugins have which permissions.
 * Only switches and counts leave main: no plugin ids or names, no shell
 * executables, no paths.
 */

export const SETTINGS_STATE_REQUEST = 'app.settings_state.request'
export const SETTINGS_STATE_RESULT = 'app.settings_state.result'

export interface SettingsStateClient {
  send(type: string, payload: Record<string, unknown>, timeoutMs: number): Promise<unknown>
}

export interface SettingsStateGrant {
  shell?: 'allowlist' | 'full'
}

export interface SettingsStateHost {
  /** The "first-party Navide plugin tools" switch (on unless turned off). */
  firstPartyAgentTools: () => boolean
  /** The global "third-party native backends" switch. */
  nativeBackendsEnabled: () => boolean
  browserInstalled: () => boolean
  browserDisabled: () => boolean
  installedPackages: () => ReadonlyArray<{ id: string, packageVersion?: string }>
  /** The grant for exactly this package version, or null (pluginCapabilityGrantStore). */
  grant: (pluginId: string, packageVersion: string) => SettingsStateGrant | null
}

export interface SettingsStateAnswer {
  ok: true
  browser: { firstPartyTools: boolean, installed: boolean, disabled: boolean }
  plugins: { installed: number, withGrants: number, shellFull: number, nativeBackendsEnabled: boolean }
}

/** The answer, counted the way the Settings page shows grants: a grant counts
 *  only for the version that is installed. */
export function buildSettingsState(host: SettingsStateHost): SettingsStateAnswer {
  const packages = host.installedPackages()
  let withGrants = 0
  let shellFull = 0
  for (const pkg of packages) {
    const grant = pkg.packageVersion ? host.grant(pkg.id, pkg.packageVersion) : null
    if (!grant) continue
    withGrants += 1
    if (grant.shell === 'full') shellFull += 1
  }
  return {
    ok: true,
    browser: {
      firstPartyTools: host.firstPartyAgentTools(),
      installed: host.browserInstalled(),
      disabled: host.browserDisabled(),
    },
    plugins: { installed: packages.length, withGrants, shellFull, nativeBackendsEnabled: host.nativeBackendsEnabled() },
  }
}

export async function handleSettingsStateRequest(
  client: SettingsStateClient,
  payload: unknown,
  host: SettingsStateHost,
): Promise<void> {
  const record = typeof payload === 'object' && payload !== null && !Array.isArray(payload)
    ? payload as Record<string, unknown>
    : {}
  const requestId = typeof record.request_id === 'string' && record.request_id ? record.request_id : null
  if (requestId === null) return
  let response: Record<string, unknown>
  try {
    response = { ...buildSettingsState(host) }
  } catch {
    response = { ok: false, error_code: 'ACTION_FAILED' }
  }
  await client.send(SETTINGS_STATE_RESULT, { request_id: requestId, response }, 5_000).catch(() => {
    // The backend waits with its own timeout.
  })
}
