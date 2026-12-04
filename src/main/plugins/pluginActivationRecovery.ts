import type { HostStorageSnapshotIdentity, PluginStorageStore } from './pluginStorage'

/**
 * Shared start-up recovery for Host-managed plugins: a retry budget for a
 * package that failed to start, and a storage migration gate that moves a
 * package's data across versions (and, once, out of the legacy UI settings).
 *
 * Git, Plans and Mini-IDE each grew their own copy of both. The copies stay
 * behaviourally identical on top of these; what each plugin keeps is only its
 * own migration step. The legacy-settings import inside those steps is
 * one-time code with a removal date — see LEGACY_STORAGE_MIGRATION_REMOVAL.
 */

/**
 * When the one-time imports from the pre-v2 UI settings store may be removed:
 * not before this App version AND not before this date, and only once the
 * `[plugin-migration]` log lines show no `path=legacy` runs that moved data.
 * Until then they are frozen: kept, but not extended. Documented in
 * docs/en-US/plugin-development-v2.md ("Start-up recovery and storage migration").
 */
export const LEGACY_STORAGE_MIGRATION_REMOVAL = { version: '0.2.55', notBefore: '2027-03-01' } as const

export interface ActivationRetryBudget {
  /** Attempts left this session. */
  readonly left: number
  /** Spend one attempt; returns what is left. */
  spend(): number
  /** Back to the full budget, for a later and unrelated failure. */
  reset(): void
}

/** A small per-session budget of retries after a failed start. Opening the
 * plugin's tab or pressing Retry is the user's natural retry; the budget is
 * what stops a wedged package from being retried on every tab switch. */
export function createActivationRetryBudget(limit: number): ActivationRetryBudget {
  let left = limit
  return {
    get left() { return left },
    spend() {
      left = Math.max(0, left - 1)
      return left
    },
    reset() { left = limit },
  }
}

export interface PluginStorageAvailability {
  status: 'ready' | 'recovery' | 'unavailable'
}

/** What one plugin's own migration step reports back to the gate. */
export interface PluginStorageMigrationRun {
  completed: boolean
  /** The previous package version the data came from, if any. */
  sourcePackageVersion: string | null
  /** Whether this run copied any data (from the previous version or the legacy settings). */
  moved: boolean
  /** How many keys it copied, when the step can tell. */
  keys?: number
}

export interface PluginStorageLifecycle {
  sourceFor(packageVersion: string): HostStorageSnapshotIdentity | null
  rememberActive(packageVersion: string, sourcePackageVersion?: string | null): boolean
}

/** One `[plugin-migration]` line: the statistic the legacy-import removal
 * waits on. `path=legacy` means no previous v2 snapshot existed, so the step
 * read the pre-v2 settings; `path=previous` is an ordinary version update. */
export function formatPluginMigrationStat(stat: {
  pluginId: string
  packageVersion: string
  path: 'legacy' | 'previous'
  moved: boolean
  keys?: number
  outcome: string
}): string {
  const keys = stat.keys === undefined ? '' : ` keys=${stat.keys}`
  return `[plugin-migration] plugin=${stat.pluginId} version=${stat.packageVersion} path=${stat.path} moved=${stat.moved ? 'yes' : 'no'}${keys} outcome=${stat.outcome}`
}

/**
 * One in-flight Host-owned migration per selected package, shared by start-up
 * and every entry point. No runtime snapshot is published until the migrated
 * data and the lifecycle record are both durable; a failure falls back to
 * `recovery` only when the previous snapshot is still trusted and readable.
 */
export function createPluginStorageMigrationGate(options: {
  pluginId: string
  store: PluginStorageStore
  lifecycle: PluginStorageLifecycle
  migrate(packageVersion: string, sourceSnapshot: HostStorageSnapshotIdentity | null): Promise<PluginStorageMigrationRun>
  /** Re-read the active snapshot before declaring it ready (Plans, Mini-IDE). */
  verifyActiveSnapshot?: boolean
  onReady?(packageVersion: string, previousPackageVersion: string | null): void
  onFailure?(packageVersion: string, reason: string, availability: PluginStorageAvailability): void
  /** Receives one `[plugin-migration]` line per package version and outcome per session. */
  log?(line: string): void
}): (packageVersion: string) => Promise<PluginStorageAvailability> {
  const migrations = new Map<string, Promise<PluginStorageAvailability>>()
  const logged = new Set<string>()
  const record = (
    packageVersion: string,
    sourceSnapshot: HostStorageSnapshotIdentity | null,
    run: PluginStorageMigrationRun | null,
    outcome: string,
  ): void => {
    if (!options.log || logged.has(`${packageVersion}:${outcome}`)) return
    logged.add(`${packageVersion}:${outcome}`)
    options.log(formatPluginMigrationStat({
      pluginId: options.pluginId,
      packageVersion,
      path: sourceSnapshot ? 'previous' : 'legacy',
      moved: run?.moved ?? false,
      ...(run?.keys === undefined ? {} : { keys: run.keys }),
      outcome,
    }))
  }
  return (packageVersion) => {
    const existing = migrations.get(packageVersion)
    if (existing) return existing
    // Start after publishing the promise, including synchronous selection errors.
    const promise = Promise.resolve().then(async (): Promise<PluginStorageAvailability> => {
      let sourceSnapshot: HostStorageSnapshotIdentity | null = null
      let run: PluginStorageMigrationRun | null = null
      try {
        sourceSnapshot = options.lifecycle.sourceFor(packageVersion)
        run = await options.migrate(packageVersion, sourceSnapshot)
        if (!run.completed) throw new Error(`${options.pluginId} storage migration did not complete`)
        if (options.verifyActiveSnapshot !== false) {
          await options.store.assertSnapshotReadable({ pluginId: options.pluginId, packageVersion, tier: 'active' })
        }
        if (!options.lifecycle.rememberActive(packageVersion, run.sourcePackageVersion)) {
          throw new Error(`${options.pluginId} storage lifecycle could not be persisted`)
        }
        options.onReady?.(packageVersion, run.sourcePackageVersion)
        record(packageVersion, sourceSnapshot, run, 'ready')
        return { status: 'ready' }
      } catch (error) {
        let status: 'recovery' | 'unavailable' = 'unavailable'
        try {
          // Re-read durable state: rememberActive may have failed after rename.
          const source = options.lifecycle.sourceFor(packageVersion)
          if (source) {
            await options.store.assertSnapshotReadable(source)
            status = 'recovery'
          }
        } catch { /* No trusted, readable previous snapshot: fail closed. */ }
        options.onFailure?.(packageVersion, error instanceof Error ? error.message : String(error), { status })
        record(packageVersion, sourceSnapshot, run, status)
        return { status }
      }
    }).finally(() => {
      if (migrations.get(packageVersion) === promise) migrations.delete(packageVersion)
    })
    migrations.set(packageVersion, promise)
    return promise
  }
}
