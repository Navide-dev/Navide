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
import { readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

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
