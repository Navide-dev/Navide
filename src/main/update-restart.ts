/**
 * One launch's note that the app went down to install a new version: an update
 * install (the in-app button or the owner's chat) or a version switch.
 *
 * The quit writes it; the next launch takes it once. For that launch every window
 * comes back even with auto-restore off, and the windows bring back every pane
 * and continue the ones that were working (the renderer asks `app:update-restart`).
 * The user's own restore settings are not changed. A note older than MAX_AGE_MS
 * is a quit that never relaunched into this run, and is ignored.
 */
import { readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { compareCatalogVersions, isCatalogVersion } from '../shared/releaseCatalog'
import { parseRegistryDoc } from './window-registry'

const FILE_NAME = 'update-restart.json'
export const UPDATE_RESTART_MAX_AGE_MS = 60 * 60_000

function filePath(userData: string): string {
  return join(userData, FILE_NAME)
}

/** Note that this quit is an update restart. Best effort. */
export function markUpdateRestart(userData: string, now: number = Date.now()): void {
  try {
    writeFileSync(filePath(userData), JSON.stringify({ at: now }), 'utf-8')
  } catch { /* the relaunch then restores as after any clean quit */ }
}

/** The install did not take the app down after all. */
export function clearUpdateRestart(userData: string): void {
  try { rmSync(filePath(userData), { force: true }) } catch { /* nothing to clear */ }
}

/** Whether the previous run quit for an update; the note is removed either way. */
export function takeUpdateRestart(userData: string, now: number = Date.now()): boolean {
  let at = Number.NaN
  try {
    const doc = JSON.parse(readFileSync(filePath(userData), 'utf-8')) as { at?: unknown }
    at = typeof doc.at === 'number' ? doc.at : Number.NaN
  } catch {
    return false
  }
  clearUpdateRestart(userData)
  return Number.isFinite(at) && now - at >= 0 && now - at <= UPDATE_RESTART_MAX_AGE_MS
}

/** The backend's record of the version it last started at, in its data dir
 *  (store_migrations.py MARKER_FILE). The backend rewrites it as it starts, so
 *  it still names the previous version until then. */
export const LAST_VERSION_FILE = '.navide-last-version'

export interface PreviousRun {
  /** The version the previous run's backend started at; null when unknown. */
  version: string | null
  /** The window registry says that run quit cleanly (not a crash or a kill). */
  cleanExit: boolean
  /** When the registry was last written: the quit, for a clean one. */
  exitAt: number
}

/** The previous run as its files left it, or null when there was none (no
 *  window registry: a first install). Read before the registry is reset. */
export function readPreviousRun(backendDataDir: string, registryFile: string): PreviousRun | null {
  let text: string
  let exitAt: number
  try {
    text = readFileSync(registryFile, 'utf-8')
    exitAt = statSync(registryFile).mtimeMs
  } catch {
    return null
  }
  let version: string | null = null
  try { version = readFileSync(join(backendDataDir, LAST_VERSION_FILE), 'utf-8').trim() || null } catch { /* unknown */ }
  return { version, cleanExit: parseRegistryDoc(text).cleanExit, exitAt }
}

/** A launch with no note that still follows an update: versions before the
 *  note (0.2.55 and older) install an update without writing one. Taken as one
 *  only when the previous run was an older version that quit cleanly within
 *  the note's own lifetime; not on a first install, a downgrade, after a crash
 *  or a forced quit, or on a restart of the same version. */
export function updatedWithoutNote(previous: PreviousRun | null, currentVersion: string, now: number = Date.now()): boolean {
  if (!previous?.version || !previous.cleanExit) return false
  const age = now - previous.exitAt
  if (age < 0 || age > UPDATE_RESTART_MAX_AGE_MS) return false
  if (!isCatalogVersion(previous.version) || !isCatalogVersion(currentVersion)) return false
  return compareCatalogVersions(previous.version, currentVersion) < 0
}
