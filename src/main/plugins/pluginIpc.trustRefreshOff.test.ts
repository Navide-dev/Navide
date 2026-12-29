// Settings → Privacy & network can turn the background Marketplace trust
// refresh off. That switch must never reach install or update: both still
// fetch the Registry's trust data live, every time.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const { handlers } = vi.hoisted(() => ({ handlers: new Map<string, (...a: unknown[]) => unknown>() }))

vi.mock('electron', () => ({
  app: { isPackaged: false, getVersion: () => '0.2.59' },
  BrowserWindow: { fromWebContents: vi.fn() },
  ipcMain: {
    handle: (channel: string, fn: (...a: unknown[]) => unknown) => {
      handlers.set(channel, fn)
    },
  },
}))

vi.mock('./pluginWebViewHost', () => ({
  setPluginWebViewChangedHook: () => {},
  setPluginWebViewReturnedHook: () => {},
  pluginWebViewRegistry: () => ({ list: () => [], destroyPlugin: () => {}, clearData: async () => {} }),
}))

import { registerPluginIpc } from './pluginIpc'
import { FrontendPluginManager } from './frontendPluginManager'
import {
  createTrustRefreshSchedule,
  readTrustRefreshEnabled,
  writeTrustRefreshEnabled,
} from '../marketplace-trust-refresh'

const REGISTRY = 'https://registry.example.test'
let root = ''
let previousUrl: string | undefined
let fetchMock: ReturnType<typeof vi.fn>
const realFetch = global.fetch

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'trust-refresh-off-'))
  handlers.clear()
  previousUrl = process.env['AGENT_TEAM_MARKETPLACE_URL']
  process.env['AGENT_TEAM_MARKETPLACE_URL'] = REGISTRY
  fetchMock = vi.fn(async () => ({ ok: false, status: 404, json: async () => ({}) }))
  global.fetch = fetchMock as unknown as typeof fetch
  registerPluginIpc(new FrontendPluginManager(), root, () => true, { pinnedRegistryRootKey: 'unused' }, undefined, {
    cleanupPluginStorage: async () => undefined,
    preflightCandidateFrontend: async () => undefined,
    preflightCandidateBackend: async () => undefined,
  })
})

afterEach(() => {
  global.fetch = realFetch
  if (previousUrl === undefined) delete process.env['AGENT_TEAM_MARKETPLACE_URL']
  else process.env['AGENT_TEAM_MARKETPLACE_URL'] = previousUrl
  rmSync(root, { recursive: true, force: true })
})

const call = (channel: string, args?: unknown): Promise<unknown> => {
  const handler = handlers.get(channel)
  if (!handler) throw new Error(`${channel} is not registered`)
  return Promise.resolve(handler(null, args))
}

const detailFetches = (): string[] =>
  fetchMock.mock.calls.map(([url]) => String(url)).filter((url) => url.includes('/api/extensions/acme/tool'))

describe('Marketplace trust refresh switched off', () => {
  function switchOff(): ReturnType<typeof vi.fn> {
    const file = join(root, 'marketplace-settings.json')
    writeTrustRefreshEnabled(file, false)
    const refresh = vi.fn()
    createTrustRefreshSchedule({ refresh, enabled: readTrustRefreshEnabled(file) }).start()
    return refresh
  }

  it('stops the background refresh but an install still checks the Registry live', async () => {
    const refresh = switchOff()
    expect(refresh).not.toHaveBeenCalled()
    await expect(call('plugins:prepareInstall', { namespace: 'acme', name: 'tool' })).rejects.toThrow(/HTTP 404/)
    expect(detailFetches()).toHaveLength(1)
  })

  it('an update to a given version still checks the Registry live, every time', async () => {
    switchOff()
    await expect(call('plugins:prepareInstall', { namespace: 'acme', name: 'tool', version: '1.2.0' })).rejects.toThrow(/HTTP 404/)
    await expect(call('plugins:prepareInstall', { namespace: 'acme', name: 'tool', version: '1.2.0' })).rejects.toThrow(/HTTP 404/)
    expect(detailFetches()).toHaveLength(2)
  })
})
