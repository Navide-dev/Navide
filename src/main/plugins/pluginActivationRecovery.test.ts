import { describe, expect, it, vi } from 'vitest'
import type { HostStorageSnapshotIdentity, PluginStorageStore } from './pluginStorage'
import {
  createActivationRetryBudget,
  createPluginStorageMigrationGate,
  formatPluginMigrationStat,
  type PluginStorageMigrationRun,
} from './pluginActivationRecovery'

describe('createActivationRetryBudget', () => {
  it('spends down to zero and resets to the full budget', () => {
    const budget = createActivationRetryBudget(2)
    expect(budget.left).toBe(2)
    expect(budget.spend()).toBe(1)
    expect(budget.spend()).toBe(0)
    expect(budget.spend()).toBe(0)
    budget.reset()
    expect(budget.left).toBe(2)
  })
})

const previous: HostStorageSnapshotIdentity = { pluginId: 'acme.tool', packageVersion: '1.0.0', tier: 'active' }

function fixture(options: {
  source?: HostStorageSnapshotIdentity | null
  run?: PluginStorageMigrationRun | Error
  remember?: boolean
  verifyActiveSnapshot?: boolean
  readable?: boolean
} = {}) {
  const assertSnapshotReadable = vi.fn(async () => {
    if (options.readable === false) throw new Error('unreadable')
  })
  const store = { assertSnapshotReadable } as unknown as PluginStorageStore
  const lifecycle = {
    sourceFor: vi.fn(() => options.source ?? null),
    rememberActive: vi.fn(() => options.remember ?? true),
  }
  const migrate = vi.fn(async () => {
    if (options.run instanceof Error) throw options.run
    return options.run ?? { completed: true, sourcePackageVersion: options.source?.packageVersion ?? null, moved: true, keys: 2 }
  })
  const onReady = vi.fn()
  const onFailure = vi.fn()
  const log = vi.fn()
  const ensure = createPluginStorageMigrationGate({
    pluginId: 'acme.tool',
    store,
    lifecycle,
    migrate,
    onReady,
    onFailure,
    log,
    ...(options.verifyActiveSnapshot === undefined ? {} : { verifyActiveSnapshot: options.verifyActiveSnapshot }),
  })
  return { ensure, store, assertSnapshotReadable, lifecycle, migrate, onReady, onFailure, log }
}

describe('createPluginStorageMigrationGate', () => {
  it('publishes ready only after the migration and the lifecycle record are durable', async () => {
    const f = fixture({ source: previous })
    await expect(f.ensure('2.0.0')).resolves.toEqual({ status: 'ready' })
    expect(f.migrate).toHaveBeenCalledWith('2.0.0', previous)
    expect(f.assertSnapshotReadable).toHaveBeenCalledWith({ pluginId: 'acme.tool', packageVersion: '2.0.0', tier: 'active' })
    expect(f.lifecycle.rememberActive).toHaveBeenCalledWith('2.0.0', '1.0.0')
    expect(f.onReady).toHaveBeenCalledWith('2.0.0', '1.0.0')
    expect(f.onFailure).not.toHaveBeenCalled()
  })

  it('shares one in-flight migration per package version', async () => {
    const f = fixture()
    const [a, b] = await Promise.all([f.ensure('2.0.0'), f.ensure('2.0.0')])
    expect(a).toEqual({ status: 'ready' })
    expect(b).toEqual({ status: 'ready' })
    expect(f.migrate).toHaveBeenCalledTimes(1)
  })

  it('skips the active snapshot read when the plugin never gated on it', async () => {
    const f = fixture({ verifyActiveSnapshot: false })
    await expect(f.ensure('2.0.0')).resolves.toEqual({ status: 'ready' })
    expect(f.assertSnapshotReadable).not.toHaveBeenCalled()
  })

  it('falls back to recovery only with a readable previous snapshot', async () => {
    const recovering = fixture({ source: previous, run: { completed: false, sourcePackageVersion: null, moved: false } })
    await expect(recovering.ensure('2.0.0')).resolves.toEqual({ status: 'recovery' })
    expect(recovering.onReady).not.toHaveBeenCalled()
    expect(recovering.onFailure).toHaveBeenCalledWith('2.0.0', 'acme.tool storage migration did not complete', { status: 'recovery' })

    const failing = fixture({ run: new Error('disk failure') })
    await expect(failing.ensure('2.0.0')).resolves.toEqual({ status: 'unavailable' })
    expect(failing.onFailure).toHaveBeenCalledWith('2.0.0', 'disk failure', { status: 'unavailable' })
  })

  it('hands a thrown migration error to onFailure, the way the Git gate logs it', async () => {
    // Git's gate opens Git whatever happens, so onFailure is the only place
    // the reason reaches main.log; the stat line alone says just "unavailable".
    const lines: string[] = []
    const ensure = createPluginStorageMigrationGate({
      pluginId: 'navide.git',
      store: { assertSnapshotReadable: vi.fn() } as unknown as PluginStorageStore,
      lifecycle: { sourceFor: () => null, rememberActive: () => true },
      verifyActiveSnapshot: false,
      log: (line) => lines.push(line),
      onFailure: (_version, reason) => lines.push(`[git] storage migration failed: ${reason}`),
      migrate: async () => { throw new Error('EACCES: plugin-storage-v2 is read-only') },
    })
    await expect(ensure('1.0.3')).resolves.toEqual({ status: 'unavailable' })
    expect(lines).toEqual([
      '[git] storage migration failed: EACCES: plugin-storage-v2 is read-only',
      '[plugin-migration] plugin=navide.git version=1.0.3 path=legacy moved=no outcome=unavailable',
    ])
  })

  it('never publishes ready when the lifecycle record cannot be persisted', async () => {
    const f = fixture({ source: previous, remember: false })
    await expect(f.ensure('2.0.0')).resolves.toEqual({ status: 'recovery' })
    expect(f.onReady).not.toHaveBeenCalled()
  })

  it('logs one migration statistic per version and outcome', async () => {
    const legacy = fixture()
    await legacy.ensure('2.0.0')
    await legacy.ensure('2.0.0')
    expect(legacy.log).toHaveBeenCalledTimes(1)
    expect(legacy.log).toHaveBeenCalledWith(
      '[plugin-migration] plugin=acme.tool version=2.0.0 path=legacy moved=yes keys=2 outcome=ready',
    )

    const update = fixture({ source: previous, run: { completed: true, sourcePackageVersion: '1.0.0', moved: false } })
    await update.ensure('2.0.0')
    expect(update.log).toHaveBeenCalledWith(
      '[plugin-migration] plugin=acme.tool version=2.0.0 path=previous moved=no outcome=ready',
    )
  })
})

describe('formatPluginMigrationStat', () => {
  it('omits keys when the step cannot count them', () => {
    expect(formatPluginMigrationStat({
      pluginId: 'navide.git', packageVersion: '1.0.3', path: 'legacy', moved: false, outcome: 'unavailable',
    })).toBe('[plugin-migration] plugin=navide.git version=1.0.3 path=legacy moved=no outcome=unavailable')
  })
})
