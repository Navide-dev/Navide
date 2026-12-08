import type { VersionInstallFailure } from '../../shared/releaseCatalog'
import { applyMoves, type MoveOps, type MovePlanItem } from './separate-data'
import { updateSwitchRecord } from './switch-record'

/**
 * The step that runs after the App has quit: set the data aside for a red
 * version, then hand over to the installer — or, for a reattach, put the
 * original data back. It runs in a separate process because none of this can
 * happen while the App holds its files open.
 *
 * Any failure leaves the data as it was found, skips the installer, writes
 * the reason into the switch record for the next start to show, and starts
 * the current App again.
 */

export interface SwitchJob {
  kind: 'install' | 'reattach'
  /** The App process that must exit first. */
  appPid: number
  /** install: the version being installed. reattach: the red version that ran. */
  version: string
  recordPath: string
  /** install: the separation moves (empty for green and yellow). reattach: the reattach moves. */
  moves: MovePlanItem[]
  /** install only: when the user chose to switch, recorded as the separation time. */
  separatedAt?: string
}

export interface SwitchHelperDeps {
  /** Resolves true once the process is gone, false when it outlives the wait. */
  waitForExit: (pid: number) => Promise<boolean>
  ops: MoveOps
  /** Runs the platform installer; it starts the installed version itself. */
  install: () => Promise<void>
  /** Starts the version that is still installed. */
  relaunchCurrent: () => void
  now: () => Date
  log: (message: string) => void
}

export type SwitchHelperResult = { ok: true } | { ok: false; failure: VersionInstallFailure; message: string }

function reverse(moves: MovePlanItem[]): MovePlanItem[] {
  return [...moves].reverse().map((m) => ({ from: m.to, to: m.from }))
}

export async function runSwitchHelper(job: SwitchJob, deps: SwitchHelperDeps): Promise<SwitchHelperResult> {
  const fail = (failure: VersionInstallFailure, message: string, relaunch: boolean): SwitchHelperResult => {
    deps.log(`version switch to ${job.version} failed (${failure}): ${message}`)
    try {
      updateSwitchRecord(job.recordPath, (record) => ({
        ...record,
        lastSwitchFailure: { version: job.version, failure, at: deps.now().toISOString() },
      }))
    } catch (error) {
      deps.log(`could not record the failure: ${error instanceof Error ? error.message : String(error)}`)
    }
    if (relaunch) deps.relaunchCurrent()
    return { ok: false, failure, message }
  }

  const movesData = job.kind === 'reattach' || job.moves.length > 0
  const moveFailure: VersionInstallFailure = movesData ? 'separate-data-failed' : 'install-failed'

  if (!(await deps.waitForExit(job.appPid))) {
    // The App is still running: nothing was touched, and a second copy would
    // only collide with it.
    return fail(moveFailure, `process ${job.appPid} did not exit`, false)
  }

  if (job.moves.length > 0) {
    const moved = applyMoves(job.moves, deps.ops)
    if (!moved.ok) {
      const note = moved.rolledBack ? '' : ' (some moves could not be undone)'
      return fail('separate-data-failed', `${moved.path}: ${moved.message}${note}`, true)
    }
  }

  if (job.kind === 'reattach') {
    updateSwitchRecord(job.recordPath, (record) => {
      const next = { ...record }
      delete next.separated
      delete next.lastSwitchFailure
      return next
    })
    deps.relaunchCurrent()
    return { ok: true }
  }

  if (job.moves.length > 0) {
    updateSwitchRecord(job.recordPath, (record) => {
      const next = { ...record, separated: { version: job.version, at: job.separatedAt ?? deps.now().toISOString(), moves: job.moves } }
      delete next.lastSwitchFailure
      return next
    })
  }

  try {
    await deps.install()
    return { ok: true }
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    if (job.moves.length > 0) {
      const back = applyMoves(reverse(job.moves), deps.ops)
      if (!back.ok) deps.log(`could not put the data back after a failed install: ${back.path}: ${back.message}`)
      updateSwitchRecord(job.recordPath, (record) => {
        const next = { ...record }
        // Only forget the separation when the data really is back in place.
        if (back.ok) delete next.separated
        return next
      })
    }
    return fail('install-failed', message, true)
  }
}
