import { chmodSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { basename, dirname, join, resolve } from 'node:path'
import type { SwitchFailureRecord } from '../../shared/releaseCatalog'
import type { MovePlanItem } from './separate-data'

/**
 * What a version switch leaves for the next start to find: that the data was
 * moved aside for a red version (so the newer App can offer to reattach it)
 * and why the last switch failed. It sits beside the data dir, not in it,
 * because moving the data dir aside must not take this file along.
 */
export interface SwitchRecord {
  schemaVersion: 1
  separated?: {
    /** The red version that runs on separate data. */
    version: string
    /** ISO 8601 time the original data was moved aside. */
    at: string
    /** The moves that set the original data aside, in the order they ran. */
    moves: MovePlanItem[]
  }
  lastSwitchFailure?: SwitchFailureRecord
  /** A switch handed to the post-quit script; settled by the next start. */
  pendingJob?: {
    id: string
    kind: 'install' | 'reattach'
    version: string
    moves: MovePlanItem[]
    at: string
  }
  /** Automatic download was turned off for the switch; restored on return. */
  autoDownloadHold?: {
    /** The user's own setting before the first switch. */
    original: boolean
    /** The version chosen; the hold stays while it is the one running. */
    targetVersion: string
    at: string
  }
}

export function switchRecordPathFor(dataDir: string): string {
  const dir = resolve(dataDir)
  return join(dirname(dir), `${basename(dir)}-version-switch.json`)
}

function isMove(value: unknown): value is MovePlanItem {
  const m = value as MovePlanItem
  return typeof m === 'object' && m !== null && typeof m.from === 'string' && typeof m.to === 'string'
}

export function readSwitchRecord(path: string): SwitchRecord {
  let raw: unknown
  try {
    raw = JSON.parse(readFileSync(path, 'utf-8'))
  } catch {
    return { schemaVersion: 1 }
  }
  const doc = (raw ?? {}) as Record<string, unknown>
  const record: SwitchRecord = { schemaVersion: 1 }
  const separated = doc.separated as SwitchRecord['separated'] | undefined
  if (
    separated &&
    typeof separated.version === 'string' &&
    typeof separated.at === 'string' &&
    Array.isArray(separated.moves) &&
    separated.moves.every(isMove)
  ) {
    record.separated = { version: separated.version, at: separated.at, moves: separated.moves }
  }
  const failure = doc.lastSwitchFailure as SwitchFailureRecord | undefined
  if (failure && typeof failure.version === 'string' && typeof failure.failure === 'string' && typeof failure.at === 'string') {
    record.lastSwitchFailure = { version: failure.version, failure: failure.failure, at: failure.at }
    if (failure.kind === 'switch' || failure.kind === 'reattach') record.lastSwitchFailure.kind = failure.kind
    if (typeof failure.dataAside === 'boolean') record.lastSwitchFailure.dataAside = failure.dataAside
  }
  const job = doc.pendingJob as SwitchRecord['pendingJob'] | undefined
  if (
    job &&
    typeof job.id === 'string' &&
    (job.kind === 'install' || job.kind === 'reattach') &&
    typeof job.version === 'string' &&
    typeof job.at === 'string' &&
    Array.isArray(job.moves) &&
    job.moves.every(isMove)
  ) {
    record.pendingJob = { id: job.id, kind: job.kind, version: job.version, moves: job.moves, at: job.at }
  }
  const hold = doc.autoDownloadHold as SwitchRecord['autoDownloadHold'] | undefined
  if (hold && typeof hold.original === 'boolean' && typeof hold.targetVersion === 'string' && typeof hold.at === 'string') {
    record.autoDownloadHold = { original: hold.original, targetVersion: hold.targetVersion, at: hold.at }
  }
  return record
}

/** Atomic write (temp + rename), 0600: the moves name the user's folders. */
export function writeSwitchRecord(path: string, record: SwitchRecord): void {
  mkdirSync(dirname(path), { recursive: true })
  const tmp = `${path}.tmp`
  writeFileSync(tmp, JSON.stringify(record, null, 2), { mode: 0o600 })
  chmodSync(tmp, 0o600)
  renameSync(tmp, path)
}

export function updateSwitchRecord(path: string, change: (record: SwitchRecord) => SwitchRecord): SwitchRecord {
  const next = change(readSwitchRecord(path))
  writeSwitchRecord(path, next)
  return next
}
