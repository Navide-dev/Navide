import { describe, expect, it, vi } from 'vitest'
import {
  APP_UPDATE_INSTALL_RESULT,
  APP_UPDATE_RESULT,
  appUpdateStatePayload,
  handleAppUpdateActionRequest,
  handleAppUpdateInstallRequest,
  handleAppUpdateRequest,
  parseUpdaterSettingsPatch,
  type AppUpdateHost,
} from './app-update-host'
import type { UpdateActionResult, UpdaterSettings, UpdateState } from '../shared/updater'

const downloaded: UpdateState = {
  status: 'downloaded', currentVersion: '0.2.55', availableVersion: '0.2.56', releaseNotes: 'notes', percent: 100,
}

function harness(state: UpdateState | null) {
  const order: string[] = []
  const client = {
    send: vi.fn(async (type: string, _payload: Record<string, unknown>, _timeoutMs: number) => { order.push(type); return {} }),
  }
  const install = vi.fn((): UpdateActionResult => { order.push('install'); return { ok: true, state: downloaded } })
  return { client, install, order, getState: () => state }
}

describe('handleAppUpdateInstallRequest', () => {
  it('answers first, then installs a downloaded update', async () => {
    const { client, install, order, getState } = harness(downloaded)
    await handleAppUpdateInstallRequest(client, { request_id: 'update:1' }, getState, install)
    expect(order).toEqual([APP_UPDATE_INSTALL_RESULT, 'install'])
    expect(client.send).toHaveBeenCalledWith(APP_UPDATE_INSTALL_RESULT, {
      request_id: 'update:1',
      response: { ok: true, state: { status: 'downloaded', currentVersion: '0.2.55', availableVersion: '0.2.56' } },
    }, 5_000)
  })

  it('refuses with the current state when nothing is downloaded', async () => {
    const downloading: UpdateState = { status: 'downloading', currentVersion: '0.2.55', availableVersion: '0.2.56', percent: 40 }
    const { client, install, getState } = harness(downloading)
    await handleAppUpdateInstallRequest(client, { request_id: 'update:2' }, getState, install)
    expect(install).not.toHaveBeenCalled()
    expect(client.send.mock.calls[0][1]).toMatchObject({ response: { ok: false, state: { status: 'downloading' } } })
  })

  it('ignores a request without an id', async () => {
    const { client, install, getState } = harness(downloaded)
    await handleAppUpdateInstallRequest(client, {}, getState, install)
    expect(client.send).not.toHaveBeenCalled()
    expect(install).not.toHaveBeenCalled()
  })

  it('still installs when the answer cannot be sent', async () => {
    const { install, getState } = harness(downloaded)
    const client = { send: vi.fn(async () => { throw new Error('closed') }) }
    await handleAppUpdateInstallRequest(client, { request_id: 'update:3' }, getState, install)
    expect(install).toHaveBeenCalledOnce()
  })
})

describe('appUpdateStatePayload', () => {
  it('says how big the update is, so the chat can offer what is not downloaded on its own', () => {
    expect(appUpdateStatePayload({ status: 'available', currentVersion: '0.2.55', availableVersion: '0.3.0', severity: 'minor' }))
      .toEqual({ status: 'available', currentVersion: '0.2.55', availableVersion: '0.3.0', severity: 'minor' })
  })

  it('leaves out release notes and error text', () => {
    expect(appUpdateStatePayload({ ...downloaded, message: 'boom' })).toEqual({
      status: 'downloaded', currentVersion: '0.2.55', availableVersion: '0.2.56',
    })
  })
})

describe('handleAppUpdateActionRequest', () => {
  const available: UpdateState = { status: 'available', currentVersion: '0.2.55', availableVersion: '0.3.0', severity: 'minor' }

  function actions(order: string[]) {
    return {
      download: vi.fn(async (): Promise<UpdateActionResult> => { order.push('download'); return { ok: true, state: available } }),
      retry: vi.fn(async (): Promise<UpdateActionResult> => { order.push('retry'); return { ok: true, state: available } }),
      forceInstall: vi.fn((): UpdateActionResult => { order.push('force-install'); return { ok: true, state: downloaded } }),
    }
  }

  it('answers first, then downloads an offered update', async () => {
    const { client, order } = harness(available)
    const host = actions(order)
    await handleAppUpdateActionRequest(client, { request_id: 'update:4', action: 'download' }, () => available, host)
    expect(order).toEqual([APP_UPDATE_INSTALL_RESULT, 'download'])
    expect(client.send.mock.calls[0][1]).toMatchObject({ request_id: 'update:4', response: { ok: true, state: { status: 'available', severity: 'minor' } } })
  })

  it('installs past a plugin only when the update is downloaded', async () => {
    const { client, order } = harness(downloaded)
    const host = actions(order)
    await handleAppUpdateActionRequest(client, { request_id: 'update:5', action: 'force-install' }, () => downloaded, host)
    expect(order).toEqual([APP_UPDATE_INSTALL_RESULT, 'force-install'])
    await handleAppUpdateActionRequest(client, { request_id: 'update:6', action: 'force-install' }, () => available, host)
    expect(host.forceInstall).toHaveBeenCalledOnce()
    expect(client.send.mock.calls[1][1]).toMatchObject({ response: { ok: false } })
  })

  it('retries after an error and refuses what it does not know', async () => {
    const error: UpdateState = { status: 'error', currentVersion: '0.2.55', message: 'offline' }
    const { client, order } = harness(error)
    const host = actions(order)
    await handleAppUpdateActionRequest(client, { request_id: 'update:7', action: 'retry' }, () => error, host)
    await handleAppUpdateActionRequest(client, { request_id: 'update:8', action: 'uninstall' }, () => error, host)
    expect(order).toEqual([APP_UPDATE_INSTALL_RESULT, 'retry', APP_UPDATE_INSTALL_RESULT])
    expect(client.send.mock.calls[1][1]).toMatchObject({ request_id: 'update:8', response: { ok: false } })
  })
})

const storedSettings: UpdaterSettings = {
  autoCheck: true, autoDownload: true, autoInstallOnQuit: false, channel: 'stable', notifyOnCheckFailure: true,
  checkFailureThreshold: 3, retryDownload: true, downloadRetryCount: 3, installTimeoutSeconds: 20,
}

function requestHarness(overrides: Partial<AppUpdateHost> = {}) {
  const client = { send: vi.fn(async (_type: string, _payload: Record<string, unknown>, _timeoutMs: number) => ({})) }
  let current = { ...storedSettings }
  const host: AppUpdateHost = {
    getState: () => ({ ...downloaded, status: 'downloading', percent: 40, message: 'boom' }),
    install: vi.fn((): UpdateActionResult => ({ ok: true, state: downloaded })),
    check: vi.fn(async (): Promise<UpdateActionResult> => ({ ok: true, state: { status: 'available', currentVersion: '0.2.55', availableVersion: '0.2.56', releaseNotes: 'notes' } })),
    download: vi.fn(async (): Promise<UpdateActionResult> => ({ ok: false, state: { status: 'error', currentVersion: '0.2.55', message: 'disk full' }, error: 'disk full' })),
    getSettings: () => current,
    setSettings: vi.fn((patch: Partial<UpdaterSettings>) => { current = { ...current, ...patch }; return { ok: true, settings: current } }),
    ...overrides,
  }
  const answer = () => client.send.mock.calls[0]
  return { client, host, answer }
}

describe('handleAppUpdateRequest', () => {
  it('reports the state with progress but without notes or error text', async () => {
    const { client, host, answer } = requestHarness()
    await handleAppUpdateRequest(client, { request_id: 'u:1', action: 'state' }, host)
    expect(answer()).toEqual([APP_UPDATE_RESULT, {
      request_id: 'u:1',
      response: { ok: true, state: { status: 'downloading', currentVersion: '0.2.55', availableVersion: '0.2.56', percent: 40 } },
    }, 5_000])
  })

  it('checks through the host and maps the result', async () => {
    const { client, host, answer } = requestHarness()
    await handleAppUpdateRequest(client, { request_id: 'u:2', action: 'check' }, host)
    expect(host.check).toHaveBeenCalledOnce()
    expect(answer()[1]).toEqual({
      request_id: 'u:2',
      response: { ok: true, state: { status: 'available', currentVersion: '0.2.55', availableVersion: '0.2.56' } },
    })
  })

  it('starts a download without waiting for it and answers with the state after the call', async () => {
    let status: UpdateState['status'] = 'available'
    let finish: (result: UpdateActionResult) => void = () => {}
    const download = vi.fn(() => {
      status = 'downloading'
      return new Promise<UpdateActionResult>((resolve) => { finish = resolve })
    })
    const { client, host, answer } = requestHarness({
      getState: () => ({ status, currentVersion: '0.2.55', availableVersion: '0.2.56', percent: 0 }),
      download,
    })
    await handleAppUpdateRequest(client, { request_id: 'u:3', action: 'download' }, host)
    expect(download).toHaveBeenCalledOnce()
    expect(answer()[1]).toEqual({
      request_id: 'u:3',
      response: { ok: true, started: true, state: { status: 'downloading', currentVersion: '0.2.55', availableVersion: '0.2.56', percent: 0 } },
    })
    finish({ ok: true, state: downloaded })
  })

  it('swallows a download that fails after the answer', async () => {
    const { client, host, answer } = requestHarness({
      getState: () => ({ status: 'error', currentVersion: '0.2.55', availableVersion: '0.2.56', message: 'disk full' }),
      download: vi.fn(async () => { throw new Error('disk full') }),
    })
    await handleAppUpdateRequest(client, { request_id: 'u:3b', action: 'download' }, host)
    await Promise.resolve()
    expect(answer()[1]).toMatchObject({ response: { ok: true, started: true, state: { status: 'error' } } })
    expect(JSON.stringify(answer()[1])).not.toContain('disk full')
  })

  it('does not start a second download', async () => {
    const { client, host, answer } = requestHarness()
    await handleAppUpdateRequest(client, { request_id: 'u:3c', action: 'download' }, host)
    expect(host.download).not.toHaveBeenCalled()
    expect(answer()[1]).toMatchObject({ response: { ok: true, started: false, state: { status: 'downloading', percent: 40 } } })
  })

  it('refuses a download when no update is available', async () => {
    const { client, host, answer } = requestHarness({ getState: () => ({ status: 'not-available', currentVersion: '0.2.55' }) })
    await handleAppUpdateRequest(client, { request_id: 'u:3d', action: 'download' }, host)
    expect(host.download).not.toHaveBeenCalled()
    expect(answer()[1]).toEqual({
      request_id: 'u:3d',
      response: { ok: false, error_code: 'NOT_AVAILABLE', state: { status: 'not-available', currentVersion: '0.2.55' } },
    })
  })

  it('answers a failed check with a code instead of the error text', async () => {
    const { client, host, answer } = requestHarness({
      check: vi.fn(async (): Promise<UpdateActionResult> => ({ ok: false, state: { status: 'error', currentVersion: '0.2.55', message: 'feed down' }, error: 'feed down' })),
    })
    await handleAppUpdateRequest(client, { request_id: 'u:3e', action: 'check' }, host)
    expect(answer()[1]).toEqual({
      request_id: 'u:3e',
      response: { ok: false, state: { status: 'error', currentVersion: '0.2.55' }, error_code: 'ACTION_FAILED' },
    })
  })

  it('returns the stored settings', async () => {
    const { client, host, answer } = requestHarness()
    await handleAppUpdateRequest(client, { request_id: 'u:4', action: 'settings' }, host)
    expect(answer()[1]).toEqual({ request_id: 'u:4', response: { ok: true, settings: storedSettings } })
  })

  it('writes a valid patch and reports the settings before and after', async () => {
    const { client, host, answer } = requestHarness()
    await handleAppUpdateRequest(client, { request_id: 'u:5', action: 'setSettings', patch: { channel: 'beta', downloadRetryCount: 5 } }, host)
    expect(host.setSettings).toHaveBeenCalledWith({ channel: 'beta', downloadRetryCount: 5 })
    expect(answer()[1]).toEqual({
      request_id: 'u:5',
      response: { ok: true, settings: { ...storedSettings, channel: 'beta', downloadRetryCount: 5 }, before: storedSettings },
    })
  })

  it('refuses an invalid patch without writing', async () => {
    const { client, host, answer } = requestHarness()
    await handleAppUpdateRequest(client, { request_id: 'u:6', action: 'setSettings', patch: { channel: 'nightly' } }, host)
    expect(host.setSettings).not.toHaveBeenCalled()
    expect(answer()[1]).toEqual({ request_id: 'u:6', response: { ok: false, error_code: 'INVALID_PATCH' } })
  })

  it('refuses an unknown action and ignores a request without an id', async () => {
    const { client, host, answer } = requestHarness()
    await handleAppUpdateRequest(client, { action: 'state' }, host)
    expect(client.send).not.toHaveBeenCalled()
    await handleAppUpdateRequest(client, { request_id: 'u:7', action: 'install' }, host)
    expect(host.install).not.toHaveBeenCalled()
    expect(answer()[1]).toEqual({ request_id: 'u:7', response: { ok: false, error_code: 'UNKNOWN_ACTION' } })
  })

  it('answers ACTION_FAILED when the host throws', async () => {
    const { client, host, answer } = requestHarness({ check: async () => { throw new Error('secret detail') } })
    await handleAppUpdateRequest(client, { request_id: 'u:8', action: 'check' }, host)
    expect(answer()[1]).toEqual({ request_id: 'u:8', response: { ok: false, error_code: 'ACTION_FAILED' } })
  })
})

describe('parseUpdaterSettingsPatch', () => {
  it('accepts known keys with the right types and bounds', () => {
    expect(parseUpdaterSettingsPatch({ autoCheck: false, installTimeoutSeconds: 120, checkFailureThreshold: 1 }))
      .toEqual({ autoCheck: false, installTimeoutSeconds: 120, checkFailureThreshold: 1 })
  })

  it.each([
    [{}],
    [null],
    [[]],
    [{ unknown: true }],
    [{ autoCheck: 'yes' }],
    [{ channel: 'nightly' }],
    [{ downloadRetryCount: 6 }],
    [{ downloadRetryCount: 1.5 }],
    [{ installTimeoutSeconds: 4 }],
    [{ checkFailureThreshold: 11 }],
  ])('refuses %j', (patch) => {
    expect(parseUpdaterSettingsPatch(patch)).toBeNull()
  })
})
