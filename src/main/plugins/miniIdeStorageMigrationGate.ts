import type { PluginStorageStore } from './pluginStorage'
import { createPluginStorageMigrationGate, type PluginStorageAvailability } from './pluginActivationRecovery'
import { MINI_IDE_PLUGIN_ID, type MiniIdeStorageLifecycleSelector } from './miniIdeStorageLifecycle'
import { migrateMiniIdePreferences } from './miniIdeStorageMigration'

export type MiniIdeStorageAvailability = PluginStorageAvailability

/** Reuse the shared Host migration gate: publish no runtime snapshot until
 * both the preferences and the selected lifecycle record are durable. */
export function createMiniIdeStorageMigrationGate(options: {
  store: PluginStorageStore
  lifecycle: MiniIdeStorageLifecycleSelector
  readLegacySettings(): Record<string, unknown>
  onReady(packageVersion: string, previousPackageVersion: string | null): void
  log?(line: string): void
}): (packageVersion: string) => Promise<MiniIdeStorageAvailability> {
  return createPluginStorageMigrationGate({
    pluginId: MINI_IDE_PLUGIN_ID,
    store: options.store,
    lifecycle: options.lifecycle,
    migrate: async (packageVersion, sourceSnapshot) => {
      const migration = await migrateMiniIdePreferences(options.store, {
        packageVersion, sourceSnapshot, legacySettings: options.readLegacySettings(),
      })
      return {
        completed: migration.completed,
        sourcePackageVersion: sourceSnapshot?.packageVersion ?? null,
        moved: migration.written.length > 0,
        keys: migration.written.length,
      }
    },
    onReady: options.onReady,
    ...(options.log ? { log: options.log } : {}),
  })
}
