import { describe, expect, it } from 'vitest'
import {
  SETTINGS_STATE_RESULT,
  buildSettingsState,
  handleSettingsStateRequest,
  type SettingsStateGrant,
  type SettingsStateHost,
} from './settings-state-host'

const grants: Record<string, SettingsStateGrant & { packageVersion: string }> = {
  'fake.full': { packageVersion: '1.0.0', shell: 'full' },
  'fake.allow': { packageVersion: '2.0.0', shell: 'allowlist' },
  'fake.old': { packageVersion: '0.9.0', shell: 'full' },
}

const host: SettingsStateHost = {
  firstPartyAgentTools: () => true,
  nativeBackendsEnabled: () => false,
  browserInstalled: () => true,
  browserDisabled: () => false,
  installedPackages: () => [
    { id: 'fake.full', packageVersion: '1.0.0' },
    { id: 'fake.allow', packageVersion: '2.0.0' },
    { id: 'fake.old', packageVersion: '1.0.0' },
    { id: 'fake.none', packageVersion: '1.0.0' },
    { id: 'fake.unversioned' },
  ],
  grant: (id, version) => {
    const grant = grants[id]
    return grant && grant.packageVersion === version ? grant : null
  },
}

function client() {
  const sent: Array<[string, Record<string, unknown>]> = []
  return { sent, send: async (type: string, payload: Record<string, unknown>) => { sent.push([type, payload]) } }
}

describe('buildSettingsState', () => {
  it('counts only grants for the installed version, and full shell among them', () => {
    expect(buildSettingsState(host)).toEqual({
      ok: true,
      browser: { firstPartyTools: true, installed: true, disabled: false },
      plugins: { installed: 5, withGrants: 2, shellFull: 1, nativeBackendsEnabled: false },
    })
  })

  it('reports the browser switches as they are', () => {
    const off = buildSettingsState({ ...host, firstPartyAgentTools: () => false, browserDisabled: () => true, browserInstalled: () => false })
    expect(off.browser).toEqual({ firstPartyTools: false, installed: false, disabled: true })
  })
})

describe('handleSettingsStateRequest', () => {
  it('answers with counts and switches only', async () => {
    const c = client()
    await handleSettingsStateRequest(c, { request_id: 'state:1' }, host)
    expect(c.sent).toHaveLength(1)
    expect(c.sent[0][0]).toBe(SETTINGS_STATE_RESULT)
    expect(c.sent[0][1].request_id).toBe('state:1')
    expect(JSON.stringify(c.sent)).not.toMatch(/fake\./)
  })

  it('answers a failure when reading throws', async () => {
    const c = client()
    await handleSettingsStateRequest(c, { request_id: 'state:2' }, { ...host, installedPackages: () => { throw new Error('x') } })
    expect(c.sent[0][1]).toEqual({ request_id: 'state:2', response: { ok: false, error_code: 'ACTION_FAILED' } })
  })

  it('ignores a request without an id', async () => {
    const c = client()
    await handleSettingsStateRequest(c, {}, host)
    expect(c.sent).toEqual([])
  })
})
