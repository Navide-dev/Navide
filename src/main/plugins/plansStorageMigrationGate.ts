import type { PluginStorageStore } from './pluginStorage'
import { createPluginStorageMigrationGate, type PluginStorageAvailability } from './pluginActivationRecovery'
import { PLANS_PLUGIN_ID, type PlansStorageLifecycleSelector } from './plansStorageLifecycle'
import { migratePlansStorage } from './plansStorageMigration'

export type PlansStorageAvailability = PluginStorageAvailability

/** One in-flight Host-owned migration per selected package, shared by startup and all
 * entrypoints. Failed persistence can never publish a runtime snapshot. The gate
 * itself is the shared one in pluginActivationRecovery.ts. */
export function createPlansStorageMigrationGate(options: {
  store: PluginStorageStore
  lifecycle: PlansStorageLifecycleSelector
  onReady: (packageVersion: string, previousPackageVersion: string | null) => void
  onFailure: (packageVersion: string, reason: string, availability: PlansStorageAvailability) => void
  log?: (line: string) => void
}): (packageVersion: string) => Promise<PlansStorageAvailability> {
  return createPluginStorageMigrationGate({
    pluginId: PLANS_PLUGIN_ID,
    store: options.store,
    lifecycle: options.lifecycle,
    migrate: async (packageVersion, sourceSnapshot) => {
      const migration = await migratePlansStorage(options.store, { packageVersion, sourceSnapshot })
      return {
        completed: migration.completed,
        sourcePackageVersion: migration.sourcePackageVersion,
        moved: migration.migrated,
      }
    },
    onReady: options.onReady,
    onFailure: options.onFailure,
    ...(options.log ? { log: options.log } : {}),
  })
}
