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

  if (outcome && outcome.jobId === job.id) {
    if (outcome.status === 'ok') {
      if (job.kind === 'reattach') delete next.separated
      else if (job.moves.length > 0) next.separated = { version: job.version, at: job.at, moves: job.moves }
      delete next.lastSwitchFailure
    } else {
      next.lastSwitchFailure = { version: job.version, failure: outcome.failure ?? 'install-failed', at: outcome.at }
    }
  } else {
    // The script left no word: it never ran or stopped part-way. Whatever it
    // moved stays reachable through reattach; nothing is moved from here.
    const moved = job.moves.some((m) => exists(m.to))
    if (moved && job.kind === 'install') next.separated = { version: job.version, at: job.at, moves: job.moves }
    next.lastSwitchFailure = {
      version: job.version,
      failure: job.moves.length > 0 || job.kind === 'reattach' ? 'separate-data-failed' : 'install-failed',
      at: new Date().toISOString(),
    }
  }

  writeSwitchRecord(options.recordPath, next)
  rmSync(options.outcomePath, { force: true })
  return next
}
