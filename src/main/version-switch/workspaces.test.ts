import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { listKnownWorkspaces } from './workspaces'

let root: string

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'version-switch-workspaces-'))
})

afterEach(() => {
  rmSync(root, { recursive: true, force: true })
})

function project(name: string): string {
  const dir = join(root, name)
  mkdirSync(join(dir, '.agent-team'), { recursive: true })
  writeFileSync(join(dir, '.agent-team', 'navide.db'), '')
  return dir
}

describe('listKnownWorkspaces', () => {
  it('leaves out recent projects that are gone, such as one moved to the Trash', () => {
    const kept = project('kept')
    const dataDir = join(root, 'data')
    mkdirSync(dataDir)
    const db = new DatabaseSync(join(dataDir, 'navide.db'))
    db.exec('CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)')
    const recent = { recent: [{ path: kept }, { path: join(root, 'moved-to-trash') }, { path: kept }] }
    db.prepare('INSERT INTO kv (key, value) VALUES (?, ?)').run('recent_workspaces', JSON.stringify(recent))
    db.close()
    expect(listKnownWorkspaces(dataDir)).toEqual([kept])
  })
})
