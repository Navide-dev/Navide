import { describe, it, expect, afterEach, vi } from 'vitest'
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import {
  ExtractionDirTracker,
  extractionDirTracker,
  persistentBackendTmpDir,
  pluginBackendTmpDir,
  prepareBackendTmpDir,
  sweepExtractionDirsAfterQuit,
} from './backend-tmpdir'

// Lets a test make removals fail the way Windows does while a file is still
// open (EBUSY); every other call goes to the real rmSync.
const rmControl = vi.hoisted(() => ({ busy: null as null | ((path: string) => boolean) }))
vi.mock('node:fs', async (importOriginal) => {
  const actual = await importOriginal<typeof import('node:fs')>()
  return {
    ...actual,
    rmSync: (path: import('node:fs').PathLike, options?: import('node:fs').RmOptions) => {
      if (rmControl.busy?.(String(path))) {
        throw Object.assign(new Error(`EBUSY: resource busy or locked, rmdir '${String(path)}'`), { code: 'EBUSY' })
      }
      actual.rmSync(path, options)
    },
  }
})

// The packaged backend gets a temp directory under the data dir, which no OS
// temp cleaner sweeps (2026-11-08: macOS purged the onefile extraction under a
// running backend and every new MCP session then failed to initialize).

const made: string[] = []
afterEach(() => {
  rmControl.busy = null
  for (const d of made.splice(0)) rmSync(d, { recursive: true, force: true })
})

function scratch(): string {
  const d = mkdtempSync(join(tmpdir(), 'navide-backend-tmpdir-'))
  made.push(d)
  return d
}

describe('persistentBackendTmpDir', () => {
  it('lives directly under the data dir', () => {
    expect(persistentBackendTmpDir('/data/Agent-Team')).toBe(join('/data/Agent-Team', 'backend-tmp'))
  })
})

describe('pluginBackendTmpDir', () => {
  it('gives each plugin its own directory under backend-tmp/plugins', () => {
    expect(pluginBackendTmpDir('/data/Agent-Team', 'navide.plans'))
      .toBe(join('/data/Agent-Team', 'backend-tmp', 'plugins', 'navide.plans'))
  })

  it('refuses an id that is not one plain path component', () => {
    for (const id of ['', '.', '..', 'a/b', 'a\\b', `a${String.fromCharCode(0)}b`]) {
      expect(pluginBackendTmpDir('/data/Agent-Team', id)).toBeNull()
    }
  })
})

describe('prepareBackendTmpDir', () => {
  it('creates the directory, parents included, and returns it', () => {
    const dir = join(scratch(), 'nested', 'backend-tmp')
    expect(prepareBackendTmpDir(dir)).toBe(dir)
    expect(existsSync(dir)).toBe(true)
  })

  it.skipIf(process.platform === 'win32')('makes the directory owner-only, an existing one included', () => {
    const fresh = join(scratch(), 'nested', 'backend-tmp')
    expect(prepareBackendTmpDir(fresh)).toBe(fresh)
    expect(statSync(fresh).mode & 0o777).toBe(0o700)

    const existing = join(scratch(), 'backend-tmp')
    mkdirSync(existing, { mode: 0o755 })
    chmodSync(existing, 0o755)
    expect(prepareBackendTmpDir(existing, false)).toBe(existing)
    expect(statSync(existing).mode & 0o777).toBe(0o700)
  })

  it('removes extraction directories a crashed backend left behind and nothing else', () => {
    const dir = join(scratch(), 'backend-tmp')
    mkdirSync(join(dir, '_MEI0000abcd'), { recursive: true })
    writeFileSync(join(dir, '_MEI0000abcd', 'METADATA'), 'x')
    mkdirSync(join(dir, 'other-dir'))
    writeFileSync(join(dir, 'some-file.tmp'), 'x')

    expect(prepareBackendTmpDir(dir)).toBe(dir)

    expect(existsSync(join(dir, '_MEI0000abcd'))).toBe(false)
    expect(existsSync(join(dir, 'other-dir'))).toBe(true)
    expect(existsSync(join(dir, 'some-file.tmp'))).toBe(true)
  })

  it('answers null when the directory cannot be created', () => {
    const file = join(scratch(), 'not-a-dir')
    writeFileSync(file, 'x')
    expect(prepareBackendTmpDir(join(file, 'backend-tmp'))).toBeNull()
  })

  it('never reaches into plugins/, where plugin backends may still be running', () => {
    const dir = join(scratch(), 'backend-tmp')
    const pluginMei = join(dir, 'plugins', 'navide.plans', '_MEI0000beef')
    mkdirSync(pluginMei, { recursive: true })
    writeFileSync(join(pluginMei, 'METADATA'), 'x')

    expect(prepareBackendTmpDir(dir)).toBe(dir)

    expect(existsSync(join(pluginMei, 'METADATA'))).toBe(true)
  })

  it('only creates the directory when told not to sweep', () => {
    const dir = join(scratch(), 'navide.plans')
    mkdirSync(join(dir, '_MEI0000abcd'), { recursive: true })

    expect(prepareBackendTmpDir(dir, false)).toBe(dir)

    expect(existsSync(join(dir, '_MEI0000abcd'))).toBe(true)
  })
})

// A onefile bootloader that is killed (every kill on Windows) leaves its
// _MEI* behind, about 19MB a child; each one is removed once its child exits,
// and never while any child that may use it runs.
describe('ExtractionDirTracker', () => {
  function unpack(dir: string, name: string): void {
    mkdirSync(join(dir, name))
  }

  it('removes a child\'s own extraction when it exits, and no other', () => {
    const dir = scratch()
    const tracker = new ExtractionDirTracker(dir)
    const first = tracker.beforeSpawn()
    unpack(dir, '_MEIfirst')
    first.started()
    const second = tracker.beforeSpawn()
    unpack(dir, '_MEIsecond')
    second.started()

    first.exited()
    expect(readdirSync(dir)).toEqual(['_MEIsecond'])
    first.exited()
    second.exited()
    expect(readdirSync(dir)).toEqual([])
  })

  it('finds the extraction of a child that exits before its first health reply', () => {
    const dir = scratch()
    const tracker = new ExtractionDirTracker(dir)
    const child = tracker.beforeSpawn()
    unpack(dir, '_MEIstarting')
    child.exited()
    expect(readdirSync(dir)).toEqual([])
  })

  it('sweeps leftovers before a spawn but never a running child\'s extraction', () => {
    const dir = scratch()
    unpack(dir, '_MEIdead')
    writeFileSync(join(dir, 'other'), '')
    const tracker = new ExtractionDirTracker(dir)
    const running = tracker.beforeSpawn()
    expect(readdirSync(dir)).toEqual(['other'])
    unpack(dir, '_MEIrunning')
    running.started()

    unpack(dir, '_MEIleftover')
    tracker.beforeSpawn()
    expect(readdirSync(dir).sort()).toEqual(['_MEIrunning', 'other'])
  })

  it('does not sweep while a child is still starting', () => {
    const dir = scratch()
    const tracker = new ExtractionDirTracker(dir)
    tracker.beforeSpawn()
    unpack(dir, '_MEIstarting')
    tracker.beforeSpawn()
    expect(readdirSync(dir)).toEqual(['_MEIstarting'])
  })

  it('attributes nothing to children that started at the same time, and sweeps nothing while one runs', () => {
    const dir = scratch()
    const tracker = new ExtractionDirTracker(dir)
    const a = tracker.beforeSpawn()
    const b = tracker.beforeSpawn()
    unpack(dir, '_MEIa')
    unpack(dir, '_MEIb')
    a.started()
    b.started()

    a.exited()
    expect(readdirSync(dir).sort()).toEqual(['_MEIa', '_MEIb'])
    const c = tracker.beforeSpawn()
    expect(readdirSync(dir).sort()).toEqual(['_MEIa', '_MEIb'])
    unpack(dir, '_MEIc')
    c.started()

    // Once no child with an unknown extraction runs, the next spawn sweeps.
    b.exited()
    tracker.beforeSpawn()
    expect(readdirSync(dir)).toEqual(['_MEIc'])
  })

  it('logs a removal that fails and leaves the directory for the next sweep', () => {
    const dir = scratch()
    const warn = vi.fn()
    const tracker = new ExtractionDirTracker(join(dir, 'missing'), warn)
    const child = tracker.beforeSpawn()
    child.started()
    child.exited()
    expect(warn).not.toHaveBeenCalled()

    if (process.platform === 'win32') return
    const locked = scratch()
    const lockedTracker = new ExtractionDirTracker(locked, warn)
    const lockedChild = lockedTracker.beforeSpawn()
    unpack(locked, '_MEIlocked')
    writeFileSync(join(locked, '_MEIlocked', 'file'), '')
    lockedChild.started()
    chmodSync(locked, 0o500)
    try {
      lockedChild.exited()
    } finally {
      chmodSync(locked, 0o700)
    }
    expect(warn).toHaveBeenCalledWith(expect.stringContaining('_MEIlocked'))
    expect(existsSync(join(locked, '_MEIlocked'))).toBe(true)
  })
})

// Windows 0.2.54 VM: a Plans child killed after its 3s grace left its 19MB
// _MEI* behind at quit. Removing it the moment the bootloader exits can fail
// while the files are still locked, and nothing tried again before the app
// was gone.
describe('ExtractionDirTracker after the quit', () => {
  function unpack(dir: string, name: string): void {
    mkdirSync(join(dir, name))
  }

  it('removes an extraction whose removal at exit failed (EBUSY)', async () => {
    const dir = scratch()
    const warn = vi.fn()
    const tracker = new ExtractionDirTracker(dir, warn)
    const child = tracker.beforeSpawn()
    unpack(dir, '_MEIkilled')
    child.started()
    const sleep = vi.fn(async () => {})
    // Locked at exit and for the first two retries, then released.
    rmControl.busy = (path) => path.endsWith('_MEIkilled') && sleep.mock.calls.length < 2
    child.exited()
    expect(existsSync(join(dir, '_MEIkilled'))).toBe(true)
    expect(warn).toHaveBeenCalledWith(expect.stringContaining('EBUSY'))
    warn.mockClear()

    await tracker.sweepAfterExit(100, 1000, sleep)
    expect(readdirSync(dir)).toEqual([])
    expect(sleep).toHaveBeenCalledTimes(2)
    expect(warn).not.toHaveBeenCalled()
  })

  it('gives up after about a second, logs the path and code, and does not throw', async () => {
    const dir = scratch()
    const warn = vi.fn()
    const tracker = new ExtractionDirTracker(dir, warn)
    unpack(dir, '_MEIstuck')
    rmControl.busy = (path) => path.endsWith('_MEIstuck')
    const sleep = vi.fn(async () => {})

    await expect(tracker.sweepAfterExit(100, 1000, sleep)).resolves.toBeUndefined()
    expect(sleep).toHaveBeenCalledTimes(9)
    expect(sleep).toHaveBeenCalledWith(100)
    expect(warn).toHaveBeenCalledTimes(1)
    expect(warn).toHaveBeenCalledWith(expect.stringContaining(join(dir, '_MEIstuck')))
    expect(warn).toHaveBeenCalledWith(expect.stringContaining('(EBUSY)'))
    expect(existsSync(join(dir, '_MEIstuck'))).toBe(true)
  })

  it('leaves every extraction alone while a child is still running', async () => {
    const dir = scratch()
    const tracker = new ExtractionDirTracker(dir, vi.fn())
    const running = tracker.beforeSpawn()
    unpack(dir, '_MEIrunning')
    running.started()
    unpack(dir, '_MEIleftover')

    await tracker.sweepAfterExit(100, 1000, async () => {})
    expect(readdirSync(dir).sort()).toEqual(['_MEIleftover', '_MEIrunning'])
    running.exited()
  })

  it('stops retrying once a new child is spawned into the directory', async () => {
    const dir = scratch()
    const tracker = new ExtractionDirTracker(dir, vi.fn())
    unpack(dir, '_MEIlocked')
    rmControl.busy = (path) => path.endsWith('_MEIlocked')
    let spawned: ReturnType<ExtractionDirTracker['beforeSpawn']> | null = null
    const sleep = vi.fn(async () => {
      spawned = tracker.beforeSpawn()
    })

    await tracker.sweepAfterExit(100, 1000, sleep)
    expect(sleep).toHaveBeenCalledTimes(1)
    expect(existsSync(join(dir, '_MEIlocked'))).toBe(true)
    ;(spawned as ReturnType<ExtractionDirTracker['beforeSpawn']> | null)?.exited()
  })

  it('sweeps every tracked directory after the quit', async () => {
    const dir = scratch()
    const tracker = extractionDirTracker(dir)
    const child = tracker.beforeSpawn()
    unpack(dir, '_MEIquit')
    child.started()
    rmControl.busy = (path) => path.endsWith('_MEIquit')
    child.exited()
    rmControl.busy = null
    expect(existsSync(join(dir, '_MEIquit'))).toBe(true)

    await sweepExtractionDirsAfterQuit()
    expect(readdirSync(dir)).toEqual([])
  })
})
