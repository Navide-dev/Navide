import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { spawn } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { scriptLaunchFor, startScript, writeAndLaunchScript, type ScriptLaunch } from './launch'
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

  it('starts Windows PowerShell 5.1 with Bypass on a UTF-8 BOM file, through a hidden-console launcher', () => {
    const calls: ScriptLaunch[] = []
    const file = writeAndLaunchScript(job, {
      platform: 'win32',
      tmpRoot: root,
      spawnScript: (launch) => calls.push(launch),
    })
    expect(calls).toHaveLength(1)
    const { command, args, options, waitMs } = calls[0]
    expect(command).toBe('powershell.exe')
    // The launcher sits in the App's kill-on-close job until it exits, so the
    // App waits for it before quitting.
    expect(waitMs).toBe(30_000)
    // DETACHED_PROCESS leaves Windows PowerShell 5.1 without a console and it
    // exits 0 before running a line; CREATE_NO_WINDOW (windowsHide) gives it a
    // hidden one.
    expect(options.detached).toBeUndefined()
    expect(options.windowsHide).toBe(true)
    expect(options.stdio).toBe('ignore')
    expect(args.slice(0, 3)).toEqual(['-NoProfile', '-NonInteractive', '-EncodedCommand'])
    const launcher = Buffer.from(args[3], 'base64').toString('utf16le')
    expect(launcher).toBe(
      `Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -ArgumentList '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "${file}"'`,
    )
    const bytes = readFileSync(file)
    expect([...bytes.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf])
    expect(bytes.toString('utf-8')).toContain('使用者')
  })

  it('doubles a single quote in the script path inside the launcher', () => {
    const { args } = scriptLaunchFor('win32', "C:\\Users\\O'Brien\\switch.ps1")
    expect(Buffer.from(args[3], 'base64').toString('utf16le')).toContain(`-File "C:\\Users\\O''Brien\\switch.ps1"'`)
  })

  it('waits for a launcher that must exit first, and fails when it does not exit cleanly', () => {
    const launch: ScriptLaunch = { command: 'powershell.exe', args: ['-x'], options: { stdio: 'ignore', windowsHide: true }, waitMs: 30_000 }
    const syncCalls: unknown[][] = []
    const io = (status: number | null, error?: Error) => ({
      spawn: () => {
        throw new Error('spawn must not be used')
      },
      spawnSync: (...callArgs: unknown[]) => {
        syncCalls.push(callArgs)
        return { status, error }
      },
    })
    startScript(launch, io(0))
    expect(syncCalls).toEqual([['powershell.exe', ['-x'], { stdio: 'ignore', windowsHide: true, timeout: 30_000 }]])
    expect(() => startScript(launch, io(1))).toThrow(/exited with 1/)
    expect(() => startScript(launch, io(null, new Error('spawnSync powershell.exe ETIMEDOUT')))).toThrow(/ETIMEDOUT/)
  })

  it('spawns and lets go of a script that detaches itself', () => {
    let unrefs = 0
    const spawnCalls: unknown[][] = []
    startScript(
      { command: '/bin/sh', args: ['/f'], options: { detached: true }, waitMs: null },
      {
        spawn: (...callArgs: unknown[]) => {
          spawnCalls.push(callArgs)
          return { unref: () => void unrefs++ }
        },
        spawnSync: () => {
          throw new Error('spawnSync must not be used')
        },
      },
    )
    expect(spawnCalls).toEqual([['/bin/sh', ['/f'], { detached: true }]])
    expect(unrefs).toBe(1)
  })

  it.runIf(process.platform === 'win32')(
    'keeps the script running after the process that launched it exits',
    async () => {
      const marker = join(root, 'ran.txt')
      const file = join(root, 'probe.ps1')
      writeFileSync(file, `\uFEFFStart-Sleep -Seconds 3\r\nSet-Content -LiteralPath '${marker}' -Value ok\r\n`, 'utf-8')
      const launch = scriptLaunchFor('win32', file)
      // A Node parent that runs the launcher the way the App does, then exits
      // at once: a script left in libuv's kill-on-close job would die with it.
      const parent = spawn(process.execPath, [
        '-e',
        `require('node:child_process').spawnSync(${JSON.stringify(launch.command)}, ${JSON.stringify(launch.args)}, ${JSON.stringify({ ...launch.options, timeout: launch.waitMs })}); process.exit(0)`,
      ])
      await new Promise((resolve) => parent.on('exit', resolve))
      const deadline = Date.now() + 30_000
      while (!existsSync(marker) && Date.now() < deadline) await new Promise((r) => setTimeout(r, 250))
      expect(readFileSync(marker, 'utf-8').trim()).toBe('ok')
    },
    40_000,
  )

  it.skipIf(process.platform === 'win32')('runs /bin/sh on macOS and Linux from a private dir', () => {
    const calls: ScriptLaunch[] = []
    const file = writeAndLaunchScript(
      { ...job, moves: [], install: { type: 'command', argv: ['/bin/true'] } },
      { platform: 'linux', tmpRoot: root, spawnScript: (launch) => calls.push(launch) },
    )
    expect(calls).toEqual([
      { command: '/bin/sh', args: [file], options: { detached: true, stdio: 'ignore', windowsHide: true }, waitMs: null },
    ])
    expect(statSync(join(file, '..')).mode & 0o777).toBe(0o700)
    expect(statSync(file).mode & 0o777).toBe(0o600)
  })
})
