import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { planReattach, planSeparation, type MovePlanItem, type SeparationTargets } from './separate-data'
import { readSwitchRecord, switchRecordPathFor, writeSwitchRecord } from './switch-record'
import { reconcileSwitchOutcome } from './reconcile'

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
  put(join(cliProfilesDir, 'claude', 'acc1', 'oauth-account.json'), '{}')
  put(join(workspace, '.agent-team', 'navide.db'), 'project-db')
  put(join(workspace, '.agent-team', 'navide.db-wal'), 'wal')
  put(join(workspace, '.agent-team', 'plans', 'p.html'), 'plan')
  return { dataDir, userDataDir: dataDir, cliProfilesDir, workspaceDirs: [workspace] }
}

/** What the post-quit script does with a plan, minus the waiting and undo. */
function rename(moves: MovePlanItem[]): void {
  for (const m of moves) renameSync(m.from, m.to)
}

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
    const ws = t.workspaceDirs[0]
    expect(planSeparation(t, STAMP)).toEqual([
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
    expect(planSeparation({ ...t, userDataDir }, STAMP)).toContainEqual({
      from: userDataDir,
      to: `${userDataDir}-kept-${STAMP}`,
    })
  })

  it('skips what does not exist', () => {
    const t = targets()
    rmSync(t.cliProfilesDir, { recursive: true })
    expect(planSeparation(t, STAMP).map((m) => m.from)).not.toContain(t.cliProfilesDir)
  })
})

describe('planReattach', () => {
  it('keeps the separate-period data aside and moves the original back, without merging', () => {
    const t = targets()
    const separation = planSeparation(t, STAMP)
    rename(separation)
    // The old version ran and wrote its own data.
    put(join(t.dataDir, 'navide.db'), 'old-version-db')
    put(join(t.workspaceDirs[0], '.agent-team', 'navide.db'), 'old-version-project-db')

    const reattach = planReattach(separation, { version: '0.2.13', stamp: '20261209T010000Z' })
    rename(reattach.moves)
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

describe('reconcileSwitchOutcome', () => {
  function setup(kind: 'install' | 'reattach', moves: MovePlanItem[]): { recordPath: string; outcomePath: string } {
    const recordPath = join(root, 'Agent-Team-version-switch.json')
    const outcomePath = join(root, 'Agent-Team-version-switch-outcome.json')
    writeSwitchRecord(recordPath, {
      schemaVersion: 1,
      pendingJob: { id: 'job-1', kind, version: '0.2.13', moves, at: '2026-12-08T03:00:00.000Z' },
    })
    return { recordPath, outcomePath }
  }

  it('turns a finished red install into "running on separate data"', () => {
    const moves = [{ from: '/a', to: '/a-kept' }]
    const paths = setup('install', moves)
    writeFileSync(paths.outcomePath, '{"jobId":"job-1","status":"ok","failure":"","stage":"","at":"2026-12-08T03:00:09Z"}')
    const record = reconcileSwitchOutcome(paths)
    expect(record.separated).toEqual({ version: '0.2.13', at: '2026-12-08T03:00:00.000Z', moves })
    expect(record.pendingJob).toBeUndefined()
    expect(existsSync(paths.outcomePath)).toBe(false)
  })

  it('keeps the reason of a failed switch for the next start', () => {
    const paths = setup('install', [{ from: '/a', to: '/a-kept' }])
    writeFileSync(
      paths.outcomePath,
      '{"jobId":"job-1","status":"failed","failure":"separate-data-failed","stage":"move","at":"2026-12-08T03:00:09Z"}',
    )
    const record = reconcileSwitchOutcome(paths)
    expect(record.separated).toBeUndefined()
    expect(record.lastSwitchFailure).toEqual({
      version: '0.2.13',
      kind: 'switch',
      dataAside: false,
      failure: 'separate-data-failed',
      at: '2026-12-08T03:00:09Z',
    })
  })

  it('clears the separated state after a reattach', () => {
    const paths = setup('reattach', [{ from: '/a-kept', to: '/a' }])
    const before = readSwitchRecord(paths.recordPath)
    writeSwitchRecord(paths.recordPath, { ...before, separated: { version: '0.2.13', at: 'x', moves: [] } })
    writeFileSync(paths.outcomePath, '{"jobId":"job-1","status":"ok","failure":"","stage":"","at":"2026-12-08T03:00:09Z"}')
    expect(reconcileSwitchOutcome(paths).separated).toBeUndefined()
  })

  it('reports a failure, and offers reattach, when the script left no outcome after moving data', () => {
    const moved = join(root, 'a-kept')
    mkdirSync(moved)
    const paths = setup('install', [{ from: join(root, 'a'), to: moved }])
    const record = reconcileSwitchOutcome(paths)
    expect(record.lastSwitchFailure).toMatchObject({ failure: 'separate-data-failed', kind: 'switch', dataAside: true })
    expect(record.separated?.version).toBe('0.2.13')
  })

  it('offers back only what really moved when the script stopped part-way', () => {
    // Power lost after the first rename: the profiles dir never moved.
    const dataKept = join(root, 'Agent-Team-kept-S1')
    mkdirSync(dataKept)
    mkdirSync(join(root, 'cli-profiles'))
    const moves = [
      { from: join(root, 'Agent-Team'), to: dataKept },
      { from: join(root, 'cli-profiles'), to: join(root, 'cli-profiles-kept-S1') },
    ]
    const record = reconcileSwitchOutcome(setup('install', moves))
    expect(record.separated?.moves).toEqual([moves[0]])
    expect(record.lastSwitchFailure?.failure).toBe('separate-data-failed')
  })

  it('offers back what could not be put back after a failed install', () => {
    const dataKept = join(root, 'Agent-Team-kept-S1')
    mkdirSync(dataKept)
    const moves = [
      { from: join(root, 'Agent-Team'), to: dataKept },
      { from: join(root, 'cli-profiles'), to: join(root, 'cli-profiles-kept-S1') },
    ]
    const paths = setup('install', moves)
    writeFileSync(
      paths.outcomePath,
      '{"jobId":"job-1","status":"failed","failure":"install-failed","stage":"install","undo":"failed","at":"2026-12-08T03:00:09Z"}',
    )
    const record = reconcileSwitchOutcome(paths)
    expect(record.separated).toEqual({ version: '0.2.13', at: '2026-12-08T03:00:00.000Z', moves: [moves[0]] })
    expect(record.lastSwitchFailure).toMatchObject({ failure: 'install-failed', kind: 'switch', dataAside: true })
  })

  it('records a failed reattach as one, with the original data still aside', () => {
    const paths = setup('reattach', [{ from: join(root, 'Agent-Team-kept-S1'), to: join(root, 'Agent-Team') }])
    writeFileSync(
      paths.outcomePath,
      '{"jobId":"job-1","status":"failed","failure":"separate-data-failed","stage":"move","at":"2026-12-08T03:00:09Z"}',
    )
    expect(reconcileSwitchOutcome(paths).lastSwitchFailure).toMatchObject({ kind: 'reattach', dataAside: true })
  })

  it('counts a reattach that finished every move as done even without an outcome', () => {
    mkdirSync(join(root, 'Agent-Team-separate'))
    mkdirSync(join(root, 'Agent-Team'))
    const paths = setup('reattach', [
      { from: join(root, 'Agent-Team'), to: join(root, 'Agent-Team-separate') },
      { from: join(root, 'Agent-Team-kept-S1'), to: join(root, 'Agent-Team') },
    ])
    const before = readSwitchRecord(paths.recordPath)
    writeSwitchRecord(paths.recordPath, { ...before, separated: { version: '0.2.13', at: 'x', moves: [] } })
    expect(reconcileSwitchOutcome(paths).separated).toBeUndefined()
  })

  it('ignores an outcome from another job', () => {
    const paths = setup('install', [])
    writeFileSync(paths.outcomePath, '{"jobId":"job-0","status":"ok","at":"2026-12-08T03:00:09Z"}')
    expect(reconcileSwitchOutcome(paths).lastSwitchFailure?.failure).toBe('install-failed')
  })
})
