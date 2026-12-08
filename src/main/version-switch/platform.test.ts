import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, statSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { writeAndLaunchScript } from './launch'
import { isInSyncedFolder } from './synced-folder'
import type { ScriptJob } from './switch-script'
import { listKnownWorkspaces } from './workspaces'

let root: string

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'version-switch-platform-'))
})

afterEach(() => {
  rmSync(root, { recursive: true, force: true })
})

describe('listKnownWorkspaces', () => {
  it('lists recent projects that have a database, read-only', () => {
    const dataDir = join(root, 'Agent-Team')
    mkdirSync(dataDir)
    const withDb = join(root, 'alpha')
    mkdirSync(join(withDb, '.agent-team'), { recursive: true })
    new DatabaseSync(join(withDb, '.agent-team', 'navide.db')).close()
    const db = new DatabaseSync(join(dataDir, 'navide.db'))
    db.exec('CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at INTEGER NOT NULL)')
    const recent = JSON.stringify({ version: 1, recent: [{ path: withDb }, { path: join(root, 'no-db') }, { path: withDb }] })
    // exec only: a prepared statement would keep the file locked on Windows.
    db.exec(`INSERT INTO kv VALUES ('recent_workspaces', '${recent.replace(/'/g, "''")}', 0)`)
    db.close()
    expect(listKnownWorkspaces(dataDir)).toEqual([withDb])
  })

  it('returns nothing without a database', () => {
    expect(listKnownWorkspaces(join(root, 'missing'))).toEqual([])
  })
})

describe('isInSyncedFolder', () => {
  const mac = { platform: 'darwin' as const, home: '/Users/u', env: {}, exists: () => false }

  it('spots iCloud Drive and the cloud storage providers on macOS', () => {
    expect(isInSyncedFolder('/Users/u/Library/Mobile Documents/com~apple~CloudDocs/x', mac)).toBe(true)
    expect(isInSyncedFolder('/Users/u/Library/CloudStorage/OneDrive-Personal/x', mac)).toBe(true)
    expect(isInSyncedFolder('/Users/u/Library/Application Support/Agent-Team', mac)).toBe(false)
  })

  it('counts Desktop and Documents only when iCloud syncs them', () => {
    expect(isInSyncedFolder('/Users/u/Documents/data', mac)).toBe(false)
    expect(isInSyncedFolder('/Users/u/Documents/data', { ...mac, exists: () => true })).toBe(true)
  })

  it('spots OneDrive on Windows, case-insensitively', () => {
    const win = { platform: 'win32' as const, home: 'C:\\Users\\u', env: { OneDrive: 'C:\\Users\\u\\OneDrive' }, exists: () => false }
    expect(isInSyncedFolder('c:\\users\\u\\onedrive\\Agent-Team', win)).toBe(true)
    expect(isInSyncedFolder('C:\\Users\\u\\AppData\\Roaming\\Agent-Team', win)).toBe(false)
  })
})

describe('writeAndLaunchScript', () => {
  const job: ScriptJob = {
    jobId: 'j',
    kind: 'install',
    appPid: 1,
    version: '0.2.50',
    moves: [{ from: 'C:\\Users\\使用者\\a', to: 'C:\\Users\\使用者\\a-kept' }],
    outcomePath: 'C:\\o.json',
    waitSeconds: 5,
    install: { type: 'command', argv: ['C:\\i.exe', '--updated', '/S'] },
    verify: null,
    heldSettingsFile: null,
    launchAfter: ['C:\\Navide.exe'],
    relaunch: ['C:\\Navide.exe'],
  }

  it('starts Windows PowerShell 5.1 with Bypass on a UTF-8 BOM file', () => {
    const calls: Array<[string, string[]]> = []
    const file = writeAndLaunchScript(job, {
      platform: 'win32',
      tmpRoot: root,
      spawnDetached: (command, args) => calls.push([command, args]),
    })
    expect(calls).toEqual([
      ['powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', file]],
    ])
    const bytes = readFileSync(file)
    expect([...bytes.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf])
    expect(bytes.toString('utf-8')).toContain('使用者')
  })

  it.skipIf(process.platform === 'win32')('runs /bin/sh on macOS and Linux from a private dir', () => {
    const calls: Array<[string, string[]]> = []
    const file = writeAndLaunchScript(
      { ...job, moves: [], install: { type: 'command', argv: ['/bin/true'] } },
      { platform: 'linux', tmpRoot: root, spawnDetached: (command, args) => calls.push([command, args]) },
    )
    expect(calls).toEqual([['/bin/sh', [file]]])
    expect(statSync(join(file, '..')).mode & 0o777).toBe(0o700)
    expect(statSync(file).mode & 0o777).toBe(0o600)
  })
})
