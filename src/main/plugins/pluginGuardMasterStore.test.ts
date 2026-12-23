import { afterEach, describe, expect, it } from 'vitest'
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { GUARD_MASTER_FILE, PluginGuardMasterStore } from './pluginGuardMasterStore'

const dirs: string[] = []
function root(): string {
  const dir = mkdtempSync(join(tmpdir(), 'guard-master-'))
  dirs.push(dir)
  return dir
}
afterEach(() => {
  for (const dir of dirs.splice(0)) rmSync(dir, { recursive: true, force: true })
})

describe('PluginGuardMasterStore', () => {
  it('reads as on with no copy yet, so the plugins\' network limits apply', () => {
    expect(new PluginGuardMasterStore(root()).on()).toBe(true)
  })

  it('keeps the master switch across a restart, owner-only', () => {
    const dir = root()
    new PluginGuardMasterStore(dir).set(false)
    expect(new PluginGuardMasterStore(dir).on()).toBe(false)
    if (process.platform !== 'win32') expect(statSync(join(dir, GUARD_MASTER_FILE)).mode & 0o777).toBe(0o600)
    new PluginGuardMasterStore(dir).set(true)
    expect(JSON.parse(readFileSync(join(dir, GUARD_MASTER_FILE), 'utf8'))).toEqual({ schemaVersion: 1, on: true })
  })

  it('reads an unreadable copy as on', () => {
    const dir = root()
    writeFileSync(join(dir, GUARD_MASTER_FILE), '{not json')
    expect(new PluginGuardMasterStore(dir).on()).toBe(true)
  })
})
