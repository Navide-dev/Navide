import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { holdAutoDownload, restoreAutoDownloadIfReturned } from './auto-download-hold'
import { readSwitchRecord, switchRecordPathFor } from './switch-record'

let root: string
let dataDir: string
let settingsFile: string
let recordPath: string

function settings(): Record<string, unknown> {
  return JSON.parse(readFileSync(settingsFile, 'utf-8'))
}

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'version-switch-hold-'))
  dataDir = join(root, 'Agent-Team')
  mkdirSync(dataDir)
  settingsFile = join(dataDir, 'updater-settings.json')
  recordPath = switchRecordPathFor(dataDir)
  writeFileSync(
    settingsFile,
    JSON.stringify({ autoCheck: true, autoDownload: true, autoInstallOnQuit: true, channel: 'beta' }),
  )
})

afterEach(() => {
  rmSync(root, { recursive: true, force: true })
})

describe('holdAutoDownload', () => {
  it('turns automatic download off where every version since 0.1.51 reads it, and remembers the original', () => {
    holdAutoDownload({ settingsFile, recordPath, targetVersion: '0.2.50', now: new Date('2026-12-08T03:00:00Z') })
    // Same file, same key: updater-settings.json { autoDownload: false }.
    expect(settings()).toMatchObject({ autoCheck: true, autoDownload: false, autoInstallOnQuit: true, channel: 'beta' })
    expect(readSwitchRecord(recordPath).autoDownloadHold).toEqual({
      original: true,
      targetVersion: '0.2.50',
      at: '2026-12-08T03:00:00.000Z',
    })
  })

  it('keeps the first original across a second switch', () => {
    holdAutoDownload({ settingsFile, recordPath, targetVersion: '0.2.50', now: new Date('2026-12-08T03:00:00Z') })
    holdAutoDownload({ settingsFile, recordPath, targetVersion: '0.2.40', now: new Date('2026-12-08T04:00:00Z') })
    expect(readSwitchRecord(recordPath).autoDownloadHold).toMatchObject({ original: true, targetVersion: '0.2.40' })
  })
})

describe('restoreAutoDownloadIfReturned', () => {
  it('puts the original back once a different version starts', () => {
    holdAutoDownload({ settingsFile, recordPath, targetVersion: '0.2.50', now: new Date() })
    expect(restoreAutoDownloadIfReturned({ settingsFile, recordPath, currentVersion: '0.2.55' })).toBe(true)
    expect(settings().autoDownload).toBe(true)
    expect(readSwitchRecord(recordPath).autoDownloadHold).toBeUndefined()
  })

  it('leaves the hold in place while the chosen version is running', () => {
    holdAutoDownload({ settingsFile, recordPath, targetVersion: '0.2.55', now: new Date() })
    expect(restoreAutoDownloadIfReturned({ settingsFile, recordPath, currentVersion: '0.2.55' })).toBe(false)
    expect(settings().autoDownload).toBe(false)
    expect(readSwitchRecord(recordPath).autoDownloadHold).toBeDefined()
  })

  it('restores even after an older version rewrote the settings file with only the fields it knows', () => {
    holdAutoDownload({ settingsFile, recordPath, targetVersion: '0.1.51', now: new Date() })
    // v0.1.51 drops every field it does not know when it saves.
    writeFileSync(settingsFile, JSON.stringify({ autoCheck: true, autoDownload: false, channel: 'stable' }, null, 2))
    expect(restoreAutoDownloadIfReturned({ settingsFile, recordPath, currentVersion: '0.2.55' })).toBe(true)
    expect(settings().autoDownload).toBe(true)
  })

  it('does nothing when no switch is on record', () => {
    expect(restoreAutoDownloadIfReturned({ settingsFile, recordPath, currentVersion: '0.2.55' })).toBe(false)
    expect(settings().autoDownload).toBe(true)
  })
})

describe('the user\'s own setting ends up on their own data', () => {
  const kept = (): string => `${dataDir}-kept-20261208T030000Z`
  const settingsIn = (dir: string): Record<string, unknown> =>
    JSON.parse(readFileSync(join(dir, 'updater-settings.json'), 'utf-8'))

  // A red switch as switch-script.ts runs it: the data dir is renamed aside,
  // the older App starts on a fresh one holding only { autoDownload: false },
  // and the next start of a switch-aware version records the separation.
  function redSwitchTo(version: string): void {
    holdAutoDownload({ settingsFile, recordPath, targetVersion: version, now: new Date('2026-12-08T03:00:00Z') })
    renameSync(dataDir, kept())
    mkdirSync(dataDir)
    writeFileSync(settingsFile, '{"autoDownload":false}\n')
    const record = readSwitchRecord(recordPath)
    writeFileSync(
      recordPath,
      JSON.stringify({ ...record, separated: { version, at: '2026-12-08T03:00:00.000Z', moves: [{ from: dataDir, to: kept() }] } }),
    )
  }

  it('green switch and back: restored in the same data dir', () => {
    holdAutoDownload({ settingsFile, recordPath, targetVersion: '0.2.54', now: new Date() })
    restoreAutoDownloadIfReturned({ settingsFile, recordPath, currentVersion: '0.2.55' })
    expect(settings().autoDownload).toBe(true)
  })

  it('red switch, back, then reattach: the original data comes back with the user\'s setting', () => {
    redSwitchTo('0.2.13')
    restoreAutoDownloadIfReturned({ settingsFile, recordPath, currentVersion: '0.2.55' })
    // Reattach as planReattach orders it: the separate data aside, the original back.
    renameSync(dataDir, `${dataDir}-separate-0.2.13-20261208T040000Z`)
    renameSync(kept(), dataDir)
    expect(settings()).toMatchObject({ autoDownload: true, autoCheck: true, channel: 'beta' })
  })

  it('red switch and back without reattaching: the running data and the kept original both have it', () => {
    redSwitchTo('0.2.13')
    restoreAutoDownloadIfReturned({ settingsFile, recordPath, currentVersion: '0.2.55' })
    expect(settings().autoDownload).toBe(true)
    expect(settingsIn(kept())).toMatchObject({ autoDownload: true, autoCheck: true, channel: 'beta' })
  })
})
