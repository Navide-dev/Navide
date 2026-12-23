import { existsSync } from 'node:fs'
import { basename, dirname, join, resolve } from 'node:path'
import { isMac, isWindows } from '../../shared/osplat'

/**
 * Separate data for a red version: before the older App starts, the current
 * data is renamed aside — never copied, changed or deleted — so the older App
 * starts empty and cannot misread it. Returning to a newer App reverses the
 * renames; whatever the older App wrote is kept beside, not merged.
 *
 * Everything here is a rename on the volume the data already lives on, so it
 * is quick even for gigabytes and needs no free space. Runs only while the App
 * is not running (see switch-script.ts): Windows refuses to rename open files.
 */

export interface SeparationTargets {
  dataDir: string
  /** Electron userData; the same dir as dataDir on macOS and Windows. */
  userDataDir: string
  /** ~/.navide/cli-profiles: older versions read and write it too. */
  cliProfilesDir: string
  /** Project roots; each one's .agent-team/navide.db is set aside. */
  workspaceDirs: string[]
}

export interface MovePlanItem {
  from: string
  to: string
}

const DB_FILES = ['navide.db', 'navide.db-journal', 'navide.db-wal', 'navide.db-shm']

function sameDir(a: string, b: string, exists: (path: string) => boolean): boolean {
  const ra = resolve(a)
  const rb = resolve(b)
  if (ra === rb) return true
  // Case-insensitive file systems (macOS, Windows): userData "agent-team" is
  // the backend's "Agent-Team".
  return (isMac() || isWindows()) && ra.toLowerCase() === rb.toLowerCase() && exists(rb)
}

export function planSeparation(
  targets: SeparationTargets,
  stamp: string,
  exists: (path: string) => boolean = defaultExists,
): MovePlanItem[] {
  const moves: MovePlanItem[] = []
  const aside = (dir: string): void => {
    if (exists(dir)) moves.push({ from: dir, to: `${dir}-kept-${stamp}` })
  }
  aside(targets.dataDir)
  if (!sameDir(targets.dataDir, targets.userDataDir, exists)) aside(targets.userDataDir)
  aside(targets.cliProfilesDir)
  for (const workspace of targets.workspaceDirs) {
    const dir = join(workspace, '.agent-team')
    for (const name of DB_FILES) {
      const file = join(dir, name)
      if (exists(file)) moves.push({ from: file, to: join(dir, `${name}.kept-${stamp}`) })
    }
  }
  return moves
}

/**
 * Reverse a separation. Whatever now sits at each original path (the older
 * App's own data) is moved to a `-separate-<version>-<stamp>` sibling first;
 * then the kept original goes back.
 */
export function planReattach(
  separation: MovePlanItem[],
  options: { version: string; stamp: string },
  exists: (path: string) => boolean = defaultExists,
): { moves: MovePlanItem[]; keptSeparatePath: string } {
  const moves: MovePlanItem[] = []
  const suffix = `separate-${options.version}-${options.stamp}`
  let keptSeparatePath = ''
  separation.forEach((move, index) => {
    if (exists(move.from)) {
      const isFile = DB_FILES.includes(basename(move.from))
      const to = isFile ? join(dirname(move.from), `${basename(move.from)}.${suffix}`) : `${move.from}-${suffix}`
      moves.push({ from: move.from, to })
      if (index === 0) keptSeparatePath = to
    }
  })
  for (const move of separation) {
    if (exists(move.to)) moves.push({ from: move.to, to: move.from })
  }
  return { moves, keptSeparatePath }
}

function defaultExists(path: string): boolean {
  return existsSync(path)
}
