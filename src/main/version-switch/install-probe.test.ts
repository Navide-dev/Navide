import { describe, expect, it, vi } from 'vitest'
import type { SpawnSyncReturns } from 'node:child_process'
import { linuxInstallShape } from './service'
import { macBundle, ownedByDpkg, PROBE_TIMEOUT_MS, type RunSync } from './install-probe'

function answer(fields: Partial<SpawnSyncReturns<string>>): SpawnSyncReturns<string> {
  return { pid: 1, output: [], stdout: '', stderr: '', status: 0, signal: null, ...fields }
}

// What spawnSync returns when its timeout kills the tool.
const TIMED_OUT = answer({ status: null, signal: 'SIGTERM', error: Object.assign(new Error('spawnSync ETIMEDOUT'), { code: 'ETIMEDOUT' }) })

describe('install probes', () => {
  it('give each tool a time limit', () => {
    const run = vi.fn<RunSync>(() => answer({ status: 1 }))
    ownedByDpkg('/opt/Navide/navide', run)
    macBundle('/Applications/Navide.app/Contents/MacOS/Navide', run)
    expect(run.mock.calls.map((call) => call[2].timeout)).toEqual([PROBE_TIMEOUT_MS, PROBE_TIMEOUT_MS])
    expect(PROBE_TIMEOUT_MS).toBe(5000)
  })

  it('treat a tool that timed out as an install by hand', () => {
    const run: RunSync = () => TIMED_OUT
    expect(ownedByDpkg('/opt/Navide/navide', run)).toBe(false)
    expect(linuxInstallShape({ appImage: undefined, debOwned: ownedByDpkg('/opt/Navide/navide', run) })).toEqual({
      type: 'none',
      reason: 'not-appimage',
    })
    // Even when the timed-out tool had printed a team before it was killed.
    const partial: RunSync = () => ({ ...TIMED_OUT, stderr: 'TeamIdentifier=ABCDE12345\n' })
    expect(macBundle('/Applications/Navide.app/Contents/MacOS/Navide', partial)).toBeNull()
  })

  it('read the answers they do give', () => {
    expect(ownedByDpkg('/opt/Navide/navide', () => answer({ status: 0, stdout: 'navide: /opt/Navide/navide\n' }))).toBe(true)
    expect(macBundle('/Applications/Navide.app/Contents/MacOS/Navide', () => answer({ stderr: 'TeamIdentifier=ABCDE12345\n' }))).toEqual({
      bundlePath: '/Applications/Navide.app',
      teamId: 'ABCDE12345',
    })
    expect(macBundle('/usr/local/bin/navide', () => answer({}))).toBeNull()
  })
})
