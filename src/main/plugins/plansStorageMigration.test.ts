import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { StorageExecution } from './pluginStorage'
import { PluginStorageStore, StorageSnapshotExistsError } from './pluginStorage'
import { PlansStorageLifecycleSelector } from './plansStorageLifecycle'
import {
  migratePlansStorage,
  projectLegacyPlansPreferences,
  readPreviousPlansWorkspacePreference,
  runPlansLegacyRecovery,
  setPlansPinned,
} from './plansStorageMigration'
import { retainedPlansLegacyAdapter } from './plansLegacyAdapter'

// Many real fsyncs per test that no assertion can observe; see tests/support/noFsync.ts.
vi.mock('node:fs', async (importOriginal) =>
  (await import('../../../tests/support/noFsync')).withoutFsyncSync(await importOriginal()))
vi.mock('node:fs/promises', async (importOriginal) =>
  (await import('../../../tests/support/noFsync')).withoutHandleSync(await importOriginal()))

const pluginId = 'navide.plans'
const previousVersion = '0.1.93'
const currentVersion = '0.1.94'
const roots: string[] = []

afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true })
})

function readExecution(tier: 'candidate' | 'active', key: string, packageVersion = currentVersion): StorageExecution {
  return {
    address: 'storage.get',
    args: { scope: 'plugin', key },
    partition: { pluginId, workspaceId: null, key },
    snapshot: { pluginId, packageVersion, tier },
  }
}

describe('Plans storage migration', () => {
  it('initializes empty preferences when the selected source snapshot is absent', async () => {
    const root = mkdtempSync(join(tmpdir(), 'navide-plans-storage-'))
    roots.push(root)
    const store = new PluginStorageStore(root)
    await expect(migratePlansStorage(store, {
      packageVersion: currentVersion,
      sourceSnapshot: { pluginId, packageVersion: previousVersion, tier: 'active' },
    })).resolves.toMatchObject({ completed: true, sourcePackageVersion: null })
    await expect(store.execute(readExecution('active', 'plans.sort')))
      .resolves.toEqual({ found: false, value: null })
  })

  it('does not initialize preferences when reading the selected source fails', async () => {
    const root = mkdtempSync(join(tmpdir(), 'navide-plans-storage-'))
    roots.push(root)
    const store = new PluginStorageStore(root)
    vi.spyOn(store, 'cloneSnapshot').mockRejectedValue(new Error('permission denied'))
    const execute = vi.spyOn(store, 'execute')
    await expect(migratePlansStorage(store, {
      packageVersion: currentVersion,
      sourceSnapshot: { pluginId, packageVersion: previousVersion, tier: 'active' },
    })).resolves.toMatchObject({ completed: false })
    expect(execute).not.toHaveBeenCalled()
  })

  it('promotes a fresh candidate and clones the lifecycle-selected previous snapshot', async () => {
    const root = mkdtempSync(join(tmpdir(), 'navide-plans-storage-'))
    roots.push(root)
    const store = new PluginStorageStore(root)

    await expect(migratePlansStorage(store, {
      packageVersion: previousVersion,
      sourceSnapshot: null,
    })).resolves.toMatchObject({ completed: true, sourcePackageVersion: null })
    await store.execute({
      address: 'storage.set',
      args: { scope: 'plugin', key: 'plans.sort', value: 'title' },
      partition: { pluginId, workspaceId: null, key: 'plans.sort' },
      snapshot: { pluginId, packageVersion: previousVersion, tier: 'active' },
    })

    await expect(migratePlansStorage(store, {
      packageVersion: currentVersion,
      sourceSnapshot: { pluginId, packageVersion: previousVersion, tier: 'active' },
    })).resolves.toMatchObject({ completed: true, sourcePackageVersion: previousVersion })
    await expect(store.execute(readExecution('active', 'plans.sort'))).resolves.toEqual({
      found: true,
      value: 'title',
    })
    await expect(migratePlansStorage(store, {
      packageVersion: currentVersion,
      sourceSnapshot: null,
    })).resolves.toMatchObject({ completed: true, migrated: false })
  })

  it('completes an idempotent rerun when the clone target already exists, whatever the message says', async () => {
    // Every normal relaunch takes this path. It must branch on the typed Host
    // signal, so renaming the message can never turn a benign rerun into a
    // failed migration and permanent recovery mode.
    class RenamedTargetExistsError extends StorageSnapshotExistsError {
      override message = 'storage clone target snapshot is present'
    }
    const root = mkdtempSync(join(tmpdir(), 'navide-plans-storage-'))
    roots.push(root)
    const store = new PluginStorageStore(root)
    vi.spyOn(store, 'cloneSnapshot').mockRejectedValue(new RenamedTargetExistsError())

    await expect(migratePlansStorage(store, {
      packageVersion: currentVersion,
      sourceSnapshot: { pluginId, packageVersion: previousVersion, tier: 'active' },
    })).resolves.toEqual({ migrated: true, completed: true, sourcePackageVersion: previousVersion })
  })

  it('projects only the legacy preference allowlist and preserves current values', async () => {
    const root = mkdtempSync(join(tmpdir(), 'navide-plans-storage-'))
    roots.push(root)
    const store = new PluginStorageStore(root)
    const workspaceId = 'workspace-hash'

    await migratePlansStorage(store, { packageVersion: currentVersion, sourceSnapshot: null })
    await store.execute({
      address: 'storage.set',
      args: { scope: 'workspace', key: 'plans.sort', value: 'progress' },
      partition: { pluginId, workspaceId, key: 'plans.sort' },
      snapshot: { pluginId, packageVersion: currentVersion, tier: 'active' },
    })

    await expect(projectLegacyPlansPreferences(store, {
      packageVersion: currentVersion,
      workspaceId,
      values: {
        'plans.filter': 'approved',
        'plans.sort': 'title',
        'plans.pinned': '["old"]',
        'unknown.key': 'must not be stored',
      } as never,
    })).resolves.toEqual({
      completed: true,
      written: ['plans.filter', 'plans.pinned'],
      preserved: ['plans.sort'],
    })
    await expect(store.execute({
      address: 'storage.get',
      args: { scope: 'workspace', key: 'plans.filter' },
      partition: { pluginId, workspaceId, key: 'plans.filter' },
      snapshot: { pluginId, packageVersion: currentVersion, tier: 'active' },
    })).resolves.toEqual({ found: true, value: 'approved' })
    await expect(store.execute({
      address: 'storage.get',
      args: { scope: 'workspace', key: 'plans.sort' },
      partition: { pluginId, workspaceId, key: 'plans.sort' },
      snapshot: { pluginId, packageVersion: currentVersion, tier: 'active' },
    })).resolves.toEqual({ found: true, value: 'progress' })
  })

  it('recovers a preference from the lifecycle-selected previous active snapshot', async () => {
    const root = mkdtempSync(join(tmpdir(), 'navide-plans-storage-'))
    roots.push(root)
    const store = new PluginStorageStore(join(root, 'storage'))
    const selector = new PlansStorageLifecycleSelector(join(root, 'plans-lifecycle.json'))
    const workspaceId = 'workspace-hash'

    await migratePlansStorage(store, { packageVersion: previousVersion, sourceSnapshot: null })
    await store.execute({
      address: 'storage.set',
      args: { scope: 'workspace', key: 'plans.group', value: 'stage' },
      partition: { pluginId, workspaceId, key: 'plans.group' },
      snapshot: { pluginId, packageVersion: previousVersion, tier: 'active' },
    })
    expect(selector.rememberActive(previousVersion)).toBe(true)
    const previousSnapshot = selector.sourceFor(currentVersion)
    expect(previousSnapshot).toEqual({
      pluginId,
      packageVersion: previousVersion,
      tier: 'active',
    })
    await migratePlansStorage(store, {
      packageVersion: currentVersion,
      sourceSnapshot: previousSnapshot,
    })

    await expect(readPreviousPlansWorkspacePreference(store, selector, {
      currentPackageVersion: currentVersion,
      workspaceId,
      key: 'plans.group',
    })).resolves.toEqual({
      sourcePackageVersion: previousVersion,
      found: true,
      value: 'stage',
    })
  })

  it('runs the production legacy adapter against the previous snapshot without changing current state', async () => {
    const root = mkdtempSync(join(tmpdir(), 'navide-plans-recovery-'))
    roots.push(root)
    const storageRoot = join(root, 'storage')
    const store = new PluginStorageStore(storageRoot)
    const selector = new PlansStorageLifecycleSelector(join(root, 'plans-lifecycle.json'))
    const workspaceId = 'workspace-hash'

    await migratePlansStorage(store, { packageVersion: previousVersion, sourceSnapshot: null })
    await store.execute({
      address: 'storage.set',
      args: { scope: 'workspace', key: 'plans.group', value: 'stage' },
      partition: { pluginId, workspaceId, key: 'plans.group' },
      snapshot: { pluginId, packageVersion: previousVersion, tier: 'active' },
    })
    expect(selector.rememberActive(previousVersion)).toBe(true)
    const previousSnapshot = selector.sourceFor(currentVersion)
    expect(previousSnapshot).toEqual({
      pluginId,
      packageVersion: previousVersion,
      tier: 'active',
    })
    await migratePlansStorage(store, {
      packageVersion: currentVersion,
      sourceSnapshot: previousSnapshot,
    })
    // Production records the current identity after promotion. Recovery must
    // still resolve the displaced active snapshot after a later child failure.
    expect(selector.rememberActive(currentVersion)).toBe(true)
    await store.execute({
      address: 'storage.set',
      args: { scope: 'workspace', key: 'plans.group', value: 'flat' },
      partition: { pluginId, workspaceId, key: 'plans.group' },
      snapshot: { pluginId, packageVersion: currentVersion, tier: 'active' },
    })

    const execute = vi.spyOn(store, 'execute')
    const recovered = await runPlansLegacyRecovery(store, selector, {
      currentPackageVersion: currentVersion,
      workspaceId,
      adapter: retainedPlansLegacyAdapter,
    })

    expect(recovered).toEqual({
      sourcePackageVersion: previousVersion,
      snapshot: { pluginId, packageVersion: previousVersion, tier: 'active' },
      result: {
        preferences: { 'plans.group': 'stage' },
      },
    })
    expect(execute.mock.calls.every(([operation]) => operation.address === 'storage.get')).toBe(true)
    execute.mockRestore()
    await expect(store.execute({
      address: 'storage.get',
      args: { scope: 'workspace', key: 'plans.group' },
      partition: { pluginId, workspaceId, key: 'plans.group' },
      snapshot: { pluginId, packageVersion: currentVersion, tier: 'active' },
    })).resolves.toEqual({ found: true, value: 'flat' })
  })

  describe('setPlansPinned (plan_set_pinned)', () => {
    const workspaceId = 'workspace-hash'

    async function pinStore(): Promise<PluginStorageStore> {
      const root = mkdtempSync(join(tmpdir(), 'navide-plans-storage-'))
      roots.push(root)
      const store = new PluginStorageStore(root)
      await migratePlansStorage(store, { packageVersion: currentVersion, sourceSnapshot: null })
      return store
    }

    function pinnedExecution(address: 'storage.get' | 'storage.set', value?: unknown): StorageExecution {
      return {
        address,
        args: { scope: 'workspace', key: 'plans.pinned', ...(address === 'storage.set' ? { value } : {}) },
        partition: { pluginId, workspaceId, key: 'plans.pinned' },
        snapshot: { pluginId, packageVersion: currentVersion, tier: 'active' },
      }
    }

    function pinAs(store: PluginStorageStore, relPath: string, pinned: boolean) {
      return setPlansPinned(store, { packageVersion: currentVersion, workspaceId, relPath, pinned })
    }

    it('appends a pin last and stores the JSON string the Plans view reads', async () => {
      const store = await pinStore()
      await expect(pinAs(store, 'a.html', true)).resolves.toEqual({ before: [], after: ['a.html'], written: '["a.html"]' })
      await expect(pinAs(store, 'b.html', true)).resolves.toMatchObject({ before: ['a.html'], after: ['a.html', 'b.html'] })
      await expect(store.execute(pinnedExecution('storage.get')))
        .resolves.toEqual({ found: true, value: '["a.html","b.html"]' })
    })

    it('removes an unpinned plan and keeps the others in order', async () => {
      const store = await pinStore()
      await store.execute(pinnedExecution('storage.set', '["a.html","b.html","c.html"]'))
      await expect(pinAs(store, 'b.html', false)).resolves.toMatchObject({
        before: ['a.html', 'b.html', 'c.html'], after: ['a.html', 'c.html'],
      })
    })

    it('is idempotent: pinning a pinned plan or unpinning an unpinned one changes nothing', async () => {
      const store = await pinStore()
      await store.execute(pinnedExecution('storage.set', '["a.html","b.html"]'))
      await expect(pinAs(store, 'a.html', true)).resolves.toMatchObject({
        before: ['a.html', 'b.html'], after: ['a.html', 'b.html'],
      })
      await expect(pinAs(store, 'z.html', false)).resolves.toMatchObject({
        before: ['a.html', 'b.html'], after: ['a.html', 'b.html'],
      })
    })

    it('treats a stored value that is not a JSON array of strings as no pins', async () => {
      for (const garbage of ['not json', '{"a":1}', 'true', 42, ['a.html']]) {
        const store = await pinStore()
        await store.execute(pinnedExecution('storage.set', garbage))
        await expect(pinAs(store, 'c.html', true)).resolves.toEqual({
          before: [], after: ['c.html'], written: '["c.html"]',
        })
      }
      const store = await pinStore()
      await store.execute(pinnedExecution('storage.set', '["a.html",7,null]'))
      await expect(pinAs(store, 'c.html', true)).resolves.toMatchObject({ before: ['a.html'], after: ['a.html', 'c.html'] })
    })

    it('keeps the legacy pins when an agent pinned before the legacy projection ran', async () => {
      const store = await pinStore()
      await pinAs(store, 'c.html', true)
      await expect(projectLegacyPlansPreferences(store, {
        packageVersion: currentVersion,
        workspaceId,
        values: { 'plans.pinned': '["a.html","c.html","b.html"]' } as never,
      })).resolves.toMatchObject({ completed: true, written: ['plans.pinned'] })
      await expect(store.execute(pinnedExecution('storage.get')))
        .resolves.toEqual({ found: true, value: '["a.html","c.html","b.html"]' })
      // Run again: nothing new to add, so the stored order is left alone.
      await expect(projectLegacyPlansPreferences(store, {
        packageVersion: currentVersion,
        workspaceId,
        values: { 'plans.pinned': '["a.html"]' } as never,
      })).resolves.toMatchObject({ completed: true, preserved: ['plans.pinned'] })
    })

    it('does not pin again what was unpinned after the legacy pins were projected', async () => {
      const store = await pinStore()
      const project = () => projectLegacyPlansPreferences(store, {
        packageVersion: currentVersion,
        workspaceId,
        values: { 'plans.pinned': '["x.html"]' } as never,
      })
      await expect(project()).resolves.toMatchObject({ completed: true, written: ['plans.pinned'] })
      await pinAs(store, 'x.html', false)
      // Every mount and workspace switch projects the same legacy value again.
      await expect(project()).resolves.toMatchObject({ completed: true, preserved: ['plans.pinned'] })
      await expect(store.execute(pinnedExecution('storage.get'))).resolves.toEqual({ found: true, value: '[]' })
    })

    it('merges the legacy pins into an agent\'s first pins once, then leaves unpins alone', async () => {
      const store = await pinStore()
      const project = () => projectLegacyPlansPreferences(store, {
        packageVersion: currentVersion,
        workspaceId,
        values: { 'plans.pinned': '["x.html"]' } as never,
      })
      await pinAs(store, 'c.html', true)
      await expect(project()).resolves.toMatchObject({ completed: true, written: ['plans.pinned'] })
      await expect(store.execute(pinnedExecution('storage.get')))
        .resolves.toEqual({ found: true, value: '["x.html","c.html"]' })
      await pinAs(store, 'x.html', false)
      await expect(project()).resolves.toMatchObject({ completed: true, preserved: ['plans.pinned'] })
      await expect(store.execute(pinnedExecution('storage.get')))
        .resolves.toEqual({ found: true, value: '["c.html"]' })
    })

    it('keeps the pins projected from the legacy renderer when an agent pins another', async () => {
      const store = await pinStore()
      await expect(projectLegacyPlansPreferences(store, {
        packageVersion: currentVersion,
        workspaceId,
        values: { 'plans.pinned': '["a.html","b.html"]' } as never,
      })).resolves.toMatchObject({ completed: true, written: ['plans.pinned'] })
      await expect(pinAs(store, 'c.html', true)).resolves.toMatchObject({
        before: ['a.html', 'b.html'], after: ['a.html', 'b.html', 'c.html'],
      })
      await expect(store.execute(pinnedExecution('storage.get')))
        .resolves.toEqual({ found: true, value: '["a.html","b.html","c.html"]' })
    })
  })
})
