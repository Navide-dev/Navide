import { existsSync, readFileSync, rmSync } from 'node:fs'
import { parseScriptOutcome } from './switch-script'
import { readSwitchRecord, writeSwitchRecord, type SwitchRecord } from './switch-record'

/**
 * Settle the switch the post-quit script ran, on the first start of a version
 * that knows about switches. A red install becomes "running on separate data"
 * (so reattach is offered), a finished reattach clears it, and a failure is
 * kept for the settings page to explain.
 */
export function reconcileSwitchOutcome(options: {
  recordPath: string
  outcomePath: string
  exists?: (path: string) => boolean
}): SwitchRecord {
  const exists = options.exists ?? existsSync
  const record = readSwitchRecord(options.recordPath)
  const job = record.pendingJob
  if (!job) return record

  let text: string | null = null
  try {
    text = readFileSync(options.outcomePath, 'utf-8')
  } catch {
    text = null
  }
  const outcome = parseScriptOutcome(text)
  const next: SwitchRecord = { ...record }
  delete next.pendingJob
  // Only what is really still away can be offered back: a move that never
  // happened must not be "reattached" (that would rename live data aside).
  const stillAway = job.moves.filter((m) => exists(m.to))

  if (outcome && outcome.jobId === job.id) {
    if (outcome.status === 'ok') {
      if (job.kind === 'reattach') delete next.separated
      else if (job.moves.length > 0) next.separated = { version: job.version, at: job.at, moves: job.moves }
      delete next.lastSwitchFailure
    } else {
      const leftAside = job.kind === 'install' && outcome.undo === 'failed' && stillAway.length > 0
      if (leftAside) next.separated = { version: job.version, at: job.at, moves: stillAway }
      next.lastSwitchFailure = {
        version: job.version,
        kind: kindOf(job.kind),
        // A failed reattach leaves the original aside by definition.
        dataAside: job.kind === 'reattach' || leftAside,
        failure: outcome.failure ?? 'install-failed',
        at: outcome.at,
      }
    }
  } else if (job.kind === 'reattach' && job.moves.length > 0 && reattachFinished(job.moves, exists)) {
    // Every rename of the reattach went through; only the outcome is missing.
    delete next.separated
    delete next.lastSwitchFailure
  } else {
    // The script left no word: it never ran or stopped part-way. Whatever it
    // moved stays reachable through reattach; nothing is moved from here.
    if (stillAway.length > 0 && job.kind === 'install') next.separated = { version: job.version, at: job.at, moves: stillAway }
    next.lastSwitchFailure = {
      version: job.version,
      kind: kindOf(job.kind),
      dataAside: job.kind === 'reattach' || stillAway.length > 0,
      failure: job.moves.length > 0 || job.kind === 'reattach' ? 'separate-data-failed' : 'install-failed',
      at: new Date().toISOString(),
    }
  }

  writeSwitchRecord(options.recordPath, next)
  rmSync(options.outcomePath, { force: true })
  return next
}

function kindOf(kind: 'install' | 'reattach'): 'switch' | 'reattach' {
  return kind === 'install' ? 'switch' : 'reattach'
}

/** Every rename landed: each target exists and no source is left behind (a source that is also a later target aside). */
function reattachFinished(moves: Array<{ from: string; to: string }>, exists: (path: string) => boolean): boolean {
  const targets = new Set(moves.map((m) => m.to))
  return moves.every((m) => exists(m.to)) && moves.every((m) => targets.has(m.from) || !exists(m.from))
}
