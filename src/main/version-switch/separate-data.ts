import { existsSync } from 'node:fs'
import { basename, dirname, join, resolve } from 'node:path'

/**
 * Separate data for a red version: before the older App starts, the current
 * data is renamed aside — never copied, changed or deleted — so the older App
 * starts empty and cannot misread it. Returning to a newer App reverses the
 * renames; whatever the older App wrote is kept beside, not merged.
 *
 * Everything here is a rename on the volume the data already lives on, so it
 * is quick even for gigabytes and needs no free space. Runs only while the App
 * is not running (see switch-helper.ts): Windows refuses to rename open files.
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

export interface MoveOps {
  rename: (from: string, to: string) => void
  exists: (path: string) => boolean
}

export type ApplyMovesResult =
  | { ok: true }
  | { ok: false; failedAt: number; path: string; message: string; rolledBack: boolean }

const DB_FILES = ['navide.db', 'navide.db-journal', 'navide.db-wal', 'navide.db-shm']

function sameDir(a: string, b: string, exists: (path: string) => boolean): boolean {
  const ra = resolve(a)
  const rb = resolve(b)
  if (ra === rb) return true
  // Case-insensitive file systems (macOS, Windows): userData "agent-team" is
  // the backend's "Agent-Team".
  return (process.platform === 'darwin' || process.platform === 'win32') && ra.toLowerCase() === rb.toLowerCase() && exists(rb)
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
  ops: Pick<MoveOps, 'exists'> = { exists: defaultExists },
): { moves: MovePlanItem[]; keptSeparatePath: string } {
  const moves: MovePlanItem[] = []
  const suffix = `separate-${options.version}-${options.stamp}`
  let keptSeparatePath = ''
  separation.forEach((move, index) => {
    if (ops.exists(move.from)) {
      const isFile = DB_FILES.includes(basename(move.from))
      const to = isFile ? join(dirname(move.from), `${basename(move.from)}.${suffix}`) : `${move.from}-${suffix}`
      moves.push({ from: move.from, to })
      if (index === 0) keptSeparatePath = to
    }
  })
  for (const move of separation) {
    if (ops.exists(move.to)) moves.push({ from: move.to, to: move.from })
  }
  return { moves, keptSeparatePath }
}

/**
 * Run the moves in order. A move onto an existing path is refused, so nothing
 * is ever overwritten. If one fails, every earlier move is reversed, newest
 * first, and the data is left exactly as it was found.
 */
export function applyMoves(moves: MovePlanItem[], ops: MoveOps): ApplyMovesResult {
  const done: MovePlanItem[] = []
  for (let i = 0; i < moves.length; i++) {
    const move = moves[i]
    try {
      if (ops.exists(move.to)) throw new Error(`target already exists: ${move.to}`)
      ops.rename(move.from, move.to)
      done.push(move)
    } catch (error) {
      let rolledBack = true
      for (const back of done.reverse()) {
        try {
          ops.rename(back.to, back.from)
        } catch {
          rolledBack = false
        }
      }
      return {
        ok: false,
        failedAt: i,
        path: move.from,
        message: error instanceof Error ? error.message : String(error),
        rolledBack,
      }
    }
  }
  return { ok: true }
}

function defaultExists(path: string): boolean {
  return existsSync(path)
}
