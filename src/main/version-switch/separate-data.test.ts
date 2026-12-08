import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import {
  applyMoves,
  planReattach,
  planSeparation,
  type MoveOps,
  type SeparationTargets,
} from './separate-data'
import { readSwitchRecord, switchRecordPathFor, writeSwitchRecord } from './switch-record'
import { runSwitchHelper, type SwitchHelperDeps, type SwitchJob } from './switch-helper'

// Every path lives under a fresh temp dir; nothing here may touch real data.
let root: string

function put(path: string, content = 'x'): void {
  mkdirSync(dirname(path), { recursive: true })
  writeFileSync(path, content)
}

function targets(): SeparationTargets {
  const dataDir = join(root, 'appdata', 'Agent-Team')
  const cliProfilesDir = join(root, 'home', '.navide', 'cli-profiles')
  const workspace = join(root, 'projects', 'alpha')
  put(join(dataDir, 'navide.db'), 'main-db')
  put(join(dataDir, 'ui_settings.json'), '{"theme":"dark"}')
  put(join(cliProfilesDir, 'claude', 'acc1', 'oauth-account.json'), '{}')
  put(join(workspace, '.agent-team', 'navide.db'), 'project-db')
  put(join(workspace, '.agent-team', 'navide.db-wal'), 'wal')
  put(join(workspace, '.agent-team', 'plans', 'p.html'), 'plan')
  return { dataDir, userDataDir: dataDir, cliProfilesDir, workspaceDirs: [workspace] }
}

const realOps: MoveOps = { rename: renameSync, exists: existsSync }
const STAMP = '20261208T030000Z'

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'version-switch-separate-'))
})

afterEach(() => {
  rmSync(root, { recursive: true, force: true })
})

describe('planSeparation', () => {
  it('moves the data dir, the CLI login profiles and each project database aside', () => {
    const t = targets()
    const moves = planSeparation(t, STAMP)
    const ws = t.workspaceDirs[0]
    expect(moves).toEqual([
      { from: t.dataDir, to: `${t.dataDir}-kept-${STAMP}` },
      { from: t.cliProfilesDir, to: `${t.cliProfilesDir}-kept-${STAMP}` },
      { from: join(ws, '.agent-team', 'navide.db'), to: join(ws, '.agent-team', `navide.db.kept-${STAMP}`) },
      { from: join(ws, '.agent-team', 'navide.db-wal'), to: join(ws, '.agent-team', `navide.db-wal.kept-${STAMP}`) },
    ])
  })

  it('moves a separate Electron userData dir too', () => {
    const t = targets()
    const userDataDir = join(root, 'config', 'agent-team')
    put(join(userDataDir, 'open-windows.json'), '[]')
    const moves = planSeparation({ ...t, userDataDir }, STAMP)
    expect(moves).toContainEqual({ from: userDataDir, to: `${userDataDir}-kept-${STAMP}` })
  })

  it('skips what does not exist', () => {
    const t = targets()
    rmSync(t.cliProfilesDir, { recursive: true })
    expect(planSeparation(t, STAMP).map((m) => m.from)).not.toContain(t.cliProfilesDir)
  })
})

describe('applyMoves', () => {
  it('moves everything, so the old version starts on empty data', () => {
    const t = targets()
    const result = applyMoves(planSeparation(t, STAMP), realOps)
    expect(result).toEqual({ ok: true })
    expect(existsSync(t.dataDir)).toBe(false)
    expect(existsSync(t.cliProfilesDir)).toBe(false)
    expect(existsSync(join(t.workspaceDirs[0], '.agent-team', 'navide.db'))).toBe(false)
    // Only the database moves; the project's own files stay where they are.
    expect(existsSync(join(t.workspaceDirs[0], '.agent-team', 'plans', 'p.html'))).toBe(true)
    expect(readFileSync(join(`${t.dataDir}-kept-${STAMP}`, 'navide.db'), 'utf-8')).toBe('main-db')
  })

  it('puts every earlier move back when one fails, leaving the data as it was', () => {
    const t = targets()
    const moves = planSeparation(t, STAMP)
    let calls = 0
    const ops: MoveOps = {
      exists: existsSync,
      rename: (from, to) => {
        calls++
        // The third move (the project database) is locked by another process.
        if (calls === 3) throw Object.assign(new Error('EBUSY: resource busy or locked'), { code: 'EBUSY' })
        renameSync(from, to)
      },
    }
    const result = applyMoves(moves, ops)
    expect(result).toMatchObject({ ok: false, failedAt: 2, rolledBack: true })
    expect(readFileSync(join(t.dataDir, 'navide.db'), 'utf-8')).toBe('main-db')
    expect(existsSync(join(t.cliProfilesDir, 'claude', 'acc1', 'oauth-account.json'))).toBe(true)
    expect(readFileSync(join(t.workspaceDirs[0], '.agent-team', 'navide.db'), 'utf-8')).toBe('project-db')
    expect(existsSync(`${t.dataDir}-kept-${STAMP}`)).toBe(false)
  })

  it('refuses to move onto something that already exists', () => {
    const t = targets()
    put(join(`${t.dataDir}-kept-${STAMP}`, 'other'), 'keep')
    const result = applyMoves(planSeparation(t, STAMP), realOps)
    expect(result).toMatchObject({ ok: false, failedAt: 0 })
    expect(readFileSync(join(t.dataDir, 'navide.db'), 'utf-8')).toBe('main-db')
    expect(readFileSync(join(`${t.dataDir}-kept-${STAMP}`, 'other'), 'utf-8')).toBe('keep')
  })
})

describe('planReattach', () => {
  it('keeps the separate-period data aside and moves the original back, without merging', () => {
    const t = targets()
    const separation = planSeparation(t, STAMP)
    expect(applyMoves(separation, realOps)).toEqual({ ok: true })
    // The old version ran and wrote its own data.
    put(join(t.dataDir, 'navide.db'), 'old-version-db')
    put(join(t.workspaceDirs[0], '.agent-team', 'navide.db'), 'old-version-project-db')

    const reattach = planReattach(separation, { version: '0.2.13', stamp: '20261209T010000Z' }, realOps)
    expect(applyMoves(reattach.moves, realOps)).toEqual({ ok: true })
    expect(readFileSync(join(t.dataDir, 'navide.db'), 'utf-8')).toBe('main-db')
    expect(readFileSync(join(t.workspaceDirs[0], '.agent-team', 'navide.db'), 'utf-8')).toBe('project-db')
    expect(readFileSync(join(reattach.keptSeparatePath, 'navide.db'), 'utf-8')).toBe('old-version-db')
    expect(reattach.keptSeparatePath).toBe(`${t.dataDir}-separate-0.2.13-20261209T010000Z`)
  })
})

describe('switch record', () => {
  it('lives beside the data dir, so moving the data dir leaves it in place', () => {
    const dataDir = join(root, 'appdata', 'Agent-Team')
    expect(dirname(switchRecordPathFor(dataDir))).toBe(dirname(dataDir))
  })

  it('round-trips and reads a missing or broken file as empty', () => {
    const path = switchRecordPathFor(join(root, 'appdata', 'Agent-Team'))
    expect(readSwitchRecord(path)).toEqual({ schemaVersion: 1 })
    writeSwitchRecord(path, {
      schemaVersion: 1,
      lastSwitchFailure: { version: '0.2.13', failure: 'separate-data-failed', at: '2026-12-08T03:00:00.000Z' },
    })
    expect(readSwitchRecord(path).lastSwitchFailure?.failure).toBe('separate-data-failed')
    writeFileSync(path, '{not json')
    expect(readSwitchRecord(path)).toEqual({ schemaVersion: 1 })
  })
})

describe('runSwitchHelper', () => {
  function job(t: SeparationTargets, red: boolean): SwitchJob {
    return {
      kind: 'install',
      appPid: 4242,
      version: '0.2.13',
      recordPath: switchRecordPathFor(t.dataDir),
      moves: red ? planSeparation(t, STAMP) : [],
      separatedAt: '2026-12-08T03:00:00.000Z',
    }
  }

  function deps(overrides: Partial<SwitchHelperDeps> = {}): SwitchHelperDeps {
    return {
      waitForExit: vi.fn(async () => true),
      ops: realOps,
      install: vi.fn(async () => {}),
      relaunchCurrent: vi.fn(),
      now: () => new Date('2026-12-08T03:00:05.000Z'),
      log: () => {},
      ...overrides,
    }
  }

  it('moves the data aside, records it, then installs', async () => {
    const t = targets()
    const d = deps()
    const j = job(t, true)
    await expect(runSwitchHelper(j, d)).resolves.toEqual({ ok: true })
    expect(d.install).toHaveBeenCalledTimes(1)
    expect(existsSync(t.dataDir)).toBe(false)
    expect(readSwitchRecord(j.recordPath).separated).toEqual({
      version: '0.2.13',
      at: '2026-12-08T03:00:00.000Z',
      moves: j.moves,
    })
    expect(d.relaunchCurrent).not.toHaveBeenCalled()
  })

  it('installs a green or yellow version without moving anything', async () => {
    const t = targets()
    const d = deps()
    await runSwitchHelper(job(t, false), d)
    expect(d.install).toHaveBeenCalledTimes(1)
    expect(existsSync(join(t.dataDir, 'navide.db'))).toBe(true)
  })

  it('does not install when a file is locked, keeps the data and says why on the next start', async () => {
    const t = targets()
    const j = job(t, true)
    let calls = 0
    const d = deps({
      ops: {
        exists: existsSync,
        rename: (from, to) => {
          if (++calls === 2) throw Object.assign(new Error('EPERM: operation not permitted'), { code: 'EPERM' })
          renameSync(from, to)
        },
      },
    })
    await expect(runSwitchHelper(j, d)).resolves.toMatchObject({ ok: false, failure: 'separate-data-failed' })
    expect(d.install).not.toHaveBeenCalled()
    expect(readFileSync(join(t.dataDir, 'navide.db'), 'utf-8')).toBe('main-db')
    const record = readSwitchRecord(j.recordPath)
    expect(record.separated).toBeUndefined()
    expect(record.lastSwitchFailure).toEqual({
      version: '0.2.13',
      failure: 'separate-data-failed',
      at: '2026-12-08T03:00:05.000Z',
    })
    expect(d.relaunchCurrent).toHaveBeenCalledTimes(1)
  })

  it('does not install or move anything when the App never exits', async () => {
    const t = targets()
    const j = job(t, true)
    const d = deps({ waitForExit: vi.fn(async () => false) })
    await expect(runSwitchHelper(j, d)).resolves.toMatchObject({ ok: false, failure: 'separate-data-failed' })
    expect(d.install).not.toHaveBeenCalled()
    expect(existsSync(join(t.dataDir, 'navide.db'))).toBe(true)
    expect(readSwitchRecord(j.recordPath).lastSwitchFailure?.failure).toBe('separate-data-failed')
    // Still running: starting a second copy would only collide with it.
    expect(d.relaunchCurrent).not.toHaveBeenCalled()
  })

  it('puts the data back when the installer fails, for instance on a full disk', async () => {
    const t = targets()
    const j = job(t, true)
    const d = deps({
      install: vi.fn(async () => {
        throw Object.assign(new Error('ENOSPC: no space left on device'), { code: 'ENOSPC' })
      }),
    })
    await expect(runSwitchHelper(j, d)).resolves.toMatchObject({ ok: false, failure: 'install-failed' })
    expect(readFileSync(join(t.dataDir, 'navide.db'), 'utf-8')).toBe('main-db')
    expect(readFileSync(join(t.workspaceDirs[0], '.agent-team', 'navide.db'), 'utf-8')).toBe('project-db')
    const record = readSwitchRecord(j.recordPath)
    expect(record.separated).toBeUndefined()
    expect(record.lastSwitchFailure?.failure).toBe('install-failed')
    expect(d.relaunchCurrent).toHaveBeenCalledTimes(1)
  })

  it('reattaches the original data after the App exits and clears the separated state', async () => {
    const t = targets()
    const installJob = job(t, true)
    await runSwitchHelper(installJob, deps())
    put(join(t.dataDir, 'navide.db'), 'old-version-db')
    const reattach = planReattach(installJob.moves, { version: '0.2.13', stamp: '20261209T010000Z' }, realOps)
    const d = deps()
    await expect(
      runSwitchHelper(
        { kind: 'reattach', appPid: 4243, version: '0.2.13', recordPath: installJob.recordPath, moves: reattach.moves },
        d,
      ),
    ).resolves.toEqual({ ok: true })
    expect(readFileSync(join(t.dataDir, 'navide.db'), 'utf-8')).toBe('main-db')
    expect(readSwitchRecord(installJob.recordPath).separated).toBeUndefined()
    expect(d.install).not.toHaveBeenCalled()
    expect(d.relaunchCurrent).toHaveBeenCalledTimes(1)
  })
})
