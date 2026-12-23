import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { buildPs1Script } from './switch-script'
import { sqlColumn } from './sqlite-read'

let root: string

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'version-switch-sqlite-read-'))
})

afterEach(() => {
  rmSync(root, { recursive: true, force: true })
})

describe('sqlColumn', () => {
  it('reads one column through exec, so no statement outlives the call', () => {
    const db = new DatabaseSync(join(root, 'a.db'))
    db.exec("CREATE TABLE kv (key TEXT, value TEXT); INSERT INTO kv VALUES ('a', 'it''s'), ('b', 'two')")
    expect(sqlColumn(db, 'value', "FROM kv WHERE key = 'a'")).toEqual(["it's"])
    expect(sqlColumn(db, 'COUNT(*)', 'FROM kv')).toEqual([2])
    db.close()
  })
})

// A statement left unfinalized keeps the database file open after close() on
// Windows (sqlite3_close_v2 leaves a zombie connection until GC), so the data
// dir cannot be moved or deleted. Reads in this module go through sqlColumn.
describe('no prepared statements in the version switch', () => {
  it('uses no db.prepare() outside tests', () => {
    const offenders = readdirSync(__dirname)
      .filter((f) => f.endsWith('.ts') && !f.endsWith('.test.ts'))
      .filter((f) => /\.prepare\(/.test(readFileSync(join(__dirname, f), 'utf-8')))
    expect(offenders).toEqual([])
  })
})

// Windows PowerShell 5.1 started from PowerShell 7 inherits its PSModulePath,
// and Get-FileHash, a module function in 5.1, may then fail to load. The
// script hashes through .NET instead.
describe('installer check on Windows', () => {
  it('hashes with .NET, not Get-FileHash', () => {
    const script = buildPs1Script({
      jobId: 'j',
      kind: 'install',
      appPid: 1,
      version: '0.2.56',
      moves: [],
      outcomePath: 'C:\\o.json',
      waitSeconds: 5,
      install: { type: 'command', argv: ['C:\\i.exe', '--updated', '/S'] },
      verify: { file: 'C:\\i.exe', sha512Hex: 'a'.repeat(128) },
      heldSettingsFile: null,
      launchAfter: null,
      relaunch: ['C:\\Navide.exe'],
    })
    expect(script).not.toContain('Get-FileHash')
    expect(script).toContain('[System.Security.Cryptography.SHA512]::Create()')
  })
})
