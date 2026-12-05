import { existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { platformId, setPlatformId } from '../../shared/osplat'
import { PluginBackendHost, WINDOWS_ONEFILE_GRACEFUL_EXIT_MS } from './pluginBackendHost'
import type {
  BackendPluginLaunchSpec,
  PluginBackendSupervisor,
  PluginBackendSupervisorOptions,
} from './pluginBackendSupervisor'

// Bundled plugin backends are PyInstaller onefile binaries like the core
// backend, so they too unpack under the data dir instead of the OS temp
// directory, one directory per plugin (VM retest 2026-11-08: navide.plans kept
// one _MEI* per instance in /tmp).

const activation: BackendPluginLaunchSpec = {
  pluginId: 'navide.plans',
  packageVersion: '1.1.3',
  packageDir: process.cwd(),
  entryFile: join(process.cwd(), 'navide-plans'),
  protocolVersion: 1,
  activation: 'startup',
  approvedMethods: ['fixture.echo'],
  approvedEvents: [],
  approvedBridgePorts: [],
}

function runtimeFor(instanceId: string) {
  return {
    pluginId: activation.pluginId,
    packageVersion: activation.packageVersion,
    workspaceId: 'workspace-1',
    instanceId,
    contributionKey: 'navide.plans.window',
    hostWindowId: `window-${instanceId}`,
    initiator: { kind: 'user', id: 'user-1' },
  } as const
}

const baseline = platformId()
const made: string[] = []
const hosts: PluginBackendHost[] = []
afterEach(async () => {
  await Promise.all(hosts.splice(0).map((host) => host.close()))
  for (const d of made.splice(0)) rmSync(d, { recursive: true, force: true })
})

function setup(resolver?: (pluginId: string) => string | null) {
  const environments: Array<Readonly<Record<string, string>>> = []
  const options: PluginBackendSupervisorOptions[] = []
  let nextChild = 0
  const createSupervisor = vi.fn((_activation: BackendPluginLaunchSpec, supervisorOptions: PluginBackendSupervisorOptions) => {
    environments.push(supervisorOptions.environment)
    options.push(supervisorOptions)
    let observer: ReturnType<NonNullable<PluginBackendSupervisorOptions['onChildSpawn']>> | undefined
    return {
      // Like a onefile bootloader: the child unpacks into its own _MEI* under TMPDIR.
      start: vi.fn(async () => {
        observer = supervisorOptions.onChildSpawn?.()
        const dir = supervisorOptions.environment.TMPDIR
        if (dir && dir !== '/os/tmp/') mkdirSync(join(dir, `_MEIchild${++nextChild}`), { recursive: true })
        observer?.started()
        return { value: null, serverInfo: { name: 'controlled', version: '1.0.0' } }
      }),
      clientFor: vi.fn(() => ({ call: vi.fn(async () => null as never), subscribe: vi.fn() })),
      // Like a child killed on Windows: it exits without removing its _MEI*.
      close: vi.fn(async () => {
        observer?.exited()
      }),
    } as unknown as PluginBackendSupervisor
  })
  const host = new PluginBackendHost({ environment: { TMPDIR: '/os/tmp/' }, createSupervisor })
  if (resolver) host.setPluginTmpDir(resolver)
  hosts.push(host)
  host.register(activation)
  return { host, environments, options }
}

async function startChild(host: PluginBackendHost, instanceId: string): Promise<void> {
  await host.bindView(runtimeFor(instanceId), activation.packageDir, process.cwd())
  await host.call(instanceId, 'fixture.echo', null)
}

function scratchTmpRoot(): string {
  const root = mkdtempSync(join(tmpdir(), 'navide-plugin-tmpdir-'))
  made.push(root)
  return join(root, 'backend-tmp', 'plugins')
}

describe('PluginBackendHost plugin temp directory', () => {
  it('points every temp variable of the child at the plugin directory', async () => {
    const root = scratchTmpRoot()
    const { host, environments } = setup((pluginId) => join(root, pluginId))
    await host.bindView(runtimeFor('view-1'), activation.packageDir, process.cwd())

    const dir = join(root, 'navide.plans')
    expect(environments[0]).toEqual({ TMPDIR: dir, TMP: dir, TEMP: dir })
    expect(existsSync(dir)).toBe(true)
  })

  it('leaves the Host environment alone without a resolver', async () => {
    const { host, environments } = setup()
    await host.bindView(runtimeFor('view-1'), activation.packageDir, process.cwd())

    expect(environments[0]).toEqual({ TMPDIR: '/os/tmp/' })
  })

  it('removes a killed child\'s own extraction when its view closes', async () => {
    const root = scratchTmpRoot()
    const dir = join(root, 'navide.plans')
    const { host } = setup((pluginId) => join(root, pluginId))

    await startChild(host, 'view-1')
    expect(readdirSync(dir)).toEqual(['_MEIchild1'])
    await host.unbindView('view-1')
    expect(readdirSync(dir)).toEqual([])
  })

  it('with several windows open, closing one view removes only its own extraction', async () => {
    const root = scratchTmpRoot()
    const dir = join(root, 'navide.plans')
    const { host } = setup((pluginId) => join(root, pluginId))
    // Left by a child of an earlier run that was killed.
    mkdirSync(join(dir, '_MEI0000dead'), { recursive: true })

    await startChild(host, 'view-1')
    expect(existsSync(join(dir, '_MEI0000dead'))).toBe(false)
    await startChild(host, 'view-2')
    await startChild(host, 'view-3')
    expect(readdirSync(dir).sort()).toEqual(['_MEIchild1', '_MEIchild2', '_MEIchild3'])

    await host.unbindView('view-2')
    expect(readdirSync(dir).sort()).toEqual(['_MEIchild1', '_MEIchild3'])

    // A new view's spawn sweeps nothing a running child owns.
    await startChild(host, 'view-4')
    expect(readdirSync(dir).sort()).toEqual(['_MEIchild1', '_MEIchild3', '_MEIchild4'])

    await host.close()
    expect(readdirSync(dir)).toEqual([])
  })

  it('gives a first-party child longer to exit on Windows only', async () => {
    const root = scratchTmpRoot()
    try {
      setPlatformId('win32')
      const windows = setup((pluginId) => join(root, pluginId))
      await windows.host.bindView(runtimeFor('view-1'), activation.packageDir, process.cwd())
      expect(WINDOWS_ONEFILE_GRACEFUL_EXIT_MS).toBeGreaterThanOrEqual(3_000)
      expect(windows.options[0].gracefulExitMs).toBe(WINDOWS_ONEFILE_GRACEFUL_EXIT_MS)

      setPlatformId('darwin')
      const posix = setup((pluginId) => join(root, pluginId))
      await posix.host.bindView(runtimeFor('view-1'), activation.packageDir, process.cwd())
      expect(posix.options[0].gracefulExitMs).toBeUndefined()
    } finally {
      setPlatformId(baseline)
    }
  })
})
