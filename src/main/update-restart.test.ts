import { mkdtempSync, rmSync, utimesSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import {
  LAST_VERSION_FILE,
  UPDATE_RESTART_MAX_AGE_MS,
  clearUpdateRestart,
  markUpdateRestart,
  readPreviousRun,
  takeUpdateRestart,
  updatedWithoutNote,
} from './update-restart'

describe('update restart note', () => {
  let dir: string
  beforeEach(() => { dir = mkdtempSync(join(tmpdir(), 'update-restart-')) })
  afterEach(() => { rmSync(dir, { recursive: true, force: true }) })

  it('is taken once by the next launch', () => {
    markUpdateRestart(dir, 1_000)
    expect(takeUpdateRestart(dir, 2_000)).toBe(true)
    expect(takeUpdateRestart(dir, 3_000)).toBe(false)
  })

  it('is absent after an ordinary quit or an abandoned install', () => {
    expect(takeUpdateRestart(dir)).toBe(false)
    markUpdateRestart(dir, 1_000)
    clearUpdateRestart(dir)
    expect(takeUpdateRestart(dir, 2_000)).toBe(false)
  })

  it('ignores a stale or unreadable note, and removes it', () => {
    markUpdateRestart(dir, 1_000)
    expect(takeUpdateRestart(dir, 1_000 + UPDATE_RESTART_MAX_AGE_MS + 1)).toBe(false)
    writeFileSync(join(dir, 'update-restart.json'), 'not json')
    expect(takeUpdateRestart(dir)).toBe(false)
  })
})

// 0.2.55 and older install an update without writing the note, so the first
// update onto a version that reads it would otherwise launch as a plain start.
describe('an update from a version that wrote no note', () => {
  const now = 10_000_000
  const prev = (over: Partial<NonNullable<Parameters<typeof updatedWithoutNote>[0]>> = {}) =>
    ({ version: '0.2.55', cleanExit: true, exitAt: now - 60_000, ...over })

  it('counts as an update restart: an older version quit cleanly just before', () => {
    expect(updatedWithoutNote(prev(), '0.2.56', now)).toBe(true)
    expect(updatedWithoutNote(prev({ version: '0.2.9' }), '0.2.10', now)).toBe(true)
    expect(updatedWithoutNote(prev({ version: '0.2.56-rc.1' }), '0.2.56', now)).toBe(true)
  })

  it('is not one on a first install', () => {
    expect(updatedWithoutNote(null, '0.2.56', now)).toBe(false)
    expect(updatedWithoutNote(prev({ version: null }), '0.2.56', now)).toBe(false)
  })

  it('is not one after a downgrade', () => {
    expect(updatedWithoutNote(prev({ version: '0.2.57' }), '0.2.56', now)).toBe(false)
  })

  it('is not one after a crash or a forced quit', () => {
    expect(updatedWithoutNote(prev({ cleanExit: false }), '0.2.56', now)).toBe(false)
  })

  it('is not one on a restart of the same version', () => {
    expect(updatedWithoutNote(prev({ version: '0.2.56' }), '0.2.56', now)).toBe(false)
  })

  it('is not one when the clean quit was longer ago than a note would last', () => {
    expect(updatedWithoutNote(prev({ exitAt: now - UPDATE_RESTART_MAX_AGE_MS - 1 }), '0.2.56', now)).toBe(false)
  })

  it('is not one for a version it cannot read', () => {
    expect(updatedWithoutNote(prev({ version: 'garbage' }), '0.2.56', now)).toBe(false)
  })
})

describe('the previous run as its files left it', () => {
  let dir: string
  beforeEach(() => { dir = mkdtempSync(join(tmpdir(), 'previous-run-')) })
  afterEach(() => { rmSync(dir, { recursive: true, force: true }) })
  const registry = () => join(dir, 'open-windows.json')

  it('reads the backend version marker, the clean-exit flag and when it was written', () => {
    writeFileSync(join(dir, LAST_VERSION_FILE), '0.2.55\n')
    writeFileSync(registry(), JSON.stringify({ version: 1, cleanExit: true, windows: [] }))
    utimesSync(registry(), 5_000, 5_000)
    expect(readPreviousRun(dir, registry())).toEqual({ version: '0.2.55', cleanExit: true, exitAt: 5_000_000 })
  })

  it('reads a crash as not clean', () => {
    writeFileSync(join(dir, LAST_VERSION_FILE), '0.2.55')
    writeFileSync(registry(), JSON.stringify({ version: 1, cleanExit: false, windows: [] }))
    expect(readPreviousRun(dir, registry())?.cleanExit).toBe(false)
  })

  it('has no previous run without a window registry (first install)', () => {
    writeFileSync(join(dir, LAST_VERSION_FILE), '0.2.55')
    expect(readPreviousRun(dir, registry())).toBeNull()
  })

  it('has no version without the marker', () => {
    writeFileSync(registry(), JSON.stringify({ version: 1, cleanExit: true, windows: [] }))
    expect(readPreviousRun(dir, registry())?.version).toBeNull()
  })
})
