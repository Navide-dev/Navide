import { describe, expect, it, vi } from 'vitest'
import { createDevWebBridge, installedPluginsOf } from '../../src/renderer/src/devWeb/devWebShim'
import { versionsScenarioOf } from '../../src/renderer/src/devWeb/versionsFixtures'

function bridgeWith(fetchImpl: (url: string, init?: RequestInit) => Promise<unknown> = async () => ({})) {
  const notices: string[] = []
  const bridge = createDevWebBridge({
    fetchJson: fetchImpl,
    notify: (name) => notices.push(name),
    platform: 'darwin',
  }) as Record<string, any>
  return { bridge, notices }
}

describe('dev web bridge', () => {
  it('answers an unimplemented call with a visible notice and an undefined result', async () => {
    const { bridge, notices } = bridgeWith()
    await expect(bridge.openTerminal('/tmp')).resolves.toBeUndefined()
    await expect(bridge.updater.check()).resolves.toBeUndefined()
    expect(notices).toEqual(['openTerminal', 'updater.check'])
  })

  it('gives startup calls that are read unguarded an empty, well-formed result', async () => {
    const { bridge, notices } = bridgeWith()
    await expect(bridge.updater.getState()).resolves.toMatchObject({ status: 'unsupported' })
    await expect(bridge.getDetachedGroups()).resolves.toEqual([])
    await expect(bridge.readKeybindings()).resolves.toEqual({ ok: false })
    expect(notices).toEqual(['updater.getState', 'getDetachedGroups', 'readKeybindings'])
  })

  it('browses a sample Navide Marketplace without notices', async () => {
    const { bridge, notices } = bridgeWith()
    const list = await bridge.plugins.marketplaceSearch(undefined, 'downloads', {})
    expect(list.items.length).toBeGreaterThan(0)
    expect(list.items.every((item: { namespace: string }) => item.namespace === 'devweb-sample')).toBe(true)
    const first = list.items[0]
    const detail = await bridge.plugins.marketplaceDetail({ namespace: first.namespace, name: first.name })
    expect(detail.identity).toBe(first.identity)
    expect(detail.versions.length).toBeGreaterThan(0)
    await expect(bridge.plugins.marketplaceIcon({})).resolves.toBeNull()
    expect(notices).toEqual([])
  })

  it('is never mistaken for a promise', () => {
    const { bridge } = bridgeWith()
    expect(bridge.then).toBeUndefined()
    expect(bridge.updater.then).toBeUndefined()
  })

  it('treats on* subscriptions as silent no-ops that return a disposer', () => {
    const { bridge, notices } = bridgeWith()
    const off = bridge.onMenuAction(() => {})
    expect(typeof off).toBe('function')
    off()
    bridge.windowControls.onMaximizeChanged(() => {})
    expect(notices).toEqual([])
  })

  it('gets backend info and window proofs from the dev server', async () => {
    const fetchJson = vi.fn(async (url: string) =>
      url.endsWith('/backend') ? { status: 'ready', wsUrl: 'ws://127.0.0.1:8931/ws?t=x' } : { proof: 'p' }
    )
    const { bridge, notices } = bridgeWith(fetchJson)
    await expect(bridge.getBackendInfo()).resolves.toEqual({ status: 'ready', wsUrl: 'ws://127.0.0.1:8931/ws?t=x' })
    await expect(bridge.proveWindow('n')).resolves.toBe('p')
    expect(fetchJson).toHaveBeenCalledWith('/__navide_dev_web/backend', undefined)
    expect(notices).toEqual([])
  })

  it('serves the synchronous startup values the renderer reads before mounting', () => {
    const { bridge } = bridgeWith()
    expect(bridge.platform).toBe('darwin')
    expect(JSON.parse(bridge.getBootstrapSettings())).toEqual({})
    expect(typeof bridge.version).toBe('string')
  })

  it('lists sample installed Navide plugins only for a picked scenario', async () => {
    const { bridge, notices } = bridgeWith()
    await expect(bridge.plugins.listInstalled()).resolves.toEqual([])
    expect(notices).toEqual(['plugins.listInstalled'])
    expect(installedPluginsOf('?navide_dev_web_plugins=nope')).toBeNull()
    const picked = createDevWebBridge({
      fetchJson: async () => ({}),
      notify: () => {},
      platform: 'darwin',
      installedPlugins: installedPluginsOf('?navide_dev_web_plugins=group-chat'),
    }) as Record<string, any>
    await expect(picked.plugins.listInstalled()).resolves.toEqual([expect.objectContaining({ id: 'acme.rehearsal', displayName: '對手排練' })])
  })

  it('leaves versions unsupported unless a sample scenario is picked', async () => {
    const { bridge, notices } = bridgeWith()
    await expect(bridge.versions.list()).resolves.toBeUndefined()
    expect(notices).toEqual(['versions.list'])
    expect(versionsScenarioOf('?workspace_path=/x')).toBeNull()
    expect(versionsScenarioOf('?navide_dev_web_versions=nope')).toBeNull()
  })

  it('answers Install another version from sample data for a picked scenario', async () => {
    const notices: string[] = []
    const bridge = createDevWebBridge({
      fetchJson: async () => ({}),
      notify: (name) => notices.push(name),
      platform: 'darwin',
      versionsScenario: versionsScenarioOf('?navide_dev_web_versions=reattach'),
    }) as Record<string, any>
    const list = await bridge.versions.list()
    expect(list.catalog.releases.length).toBeGreaterThan(10)
    expect(list.catalog.releases.every((r: any) => Object.values(r.assets).every((a: any) => a.url.includes('.example.invalid/')))).toBe(true)
    await expect(bridge.versions.getReattachState()).resolves.toMatchObject({ available: true })
    expect(notices).toEqual([])
  })
})
