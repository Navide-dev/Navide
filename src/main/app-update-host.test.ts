import { describe, expect, it, vi } from 'vitest'
import {
  APP_UPDATE_INSTALL_RESULT,
  appUpdateStatePayload,
  handleAppUpdateActionRequest,
  handleAppUpdateInstallRequest,
} from './app-update-host'
import type { UpdateActionResult, UpdateState } from '../shared/updater'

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
