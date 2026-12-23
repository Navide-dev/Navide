import type { SpawnOptions, SpawnSyncOptions } from 'node:child_process'
import { chmodSync, mkdtempSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { buildPs1Script, buildShScript, psQuote, type ScriptJob } from './switch-script'

export interface ScriptLaunch {
  command: string
  args: string[]
  options: SpawnOptions
  /** Wait this long for the command to exit before going on; null: let it go. */
  waitMs: number | null
}

export interface SpawnScript {
  (launch: ScriptLaunch): void
}

export interface ScriptSpawner {
  spawn: (command: string, args: string[], options: SpawnOptions) => { unref: () => void }
  spawnSync: (command: string, args: string[], options: SpawnSyncOptions) => { status: number | null; error?: Error }
}

/**
 * How to start the written script so it outlives the App.
 *
 * Windows cannot use `detached`: Node maps it to DETACHED_PROCESS, and
 * Windows PowerShell 5.1 without a console exits 0 before running a line.
 * Without `detached`, though, libuv puts the child in a kill-on-close job
 * that dies with the App. So a short launcher runs with a hidden console
 * (windowsHide = CREATE_NO_WINDOW) and hands the script to Start-Process: the
 * job allows silent breakaway, so that grandchild is outside it, and it gets
 * a console of its own, hidden. The launcher itself is still in the job, and
 * PowerShell takes about a second to start, so the App waits for it to exit
 * before quitting.
 */
export function scriptLaunchFor(platform: NodeJS.Platform, file: string): ScriptLaunch {
  if (platform === 'win32') {
    // Paths cannot contain a double quote; PowerShell 5.1 joins -ArgumentList
    // with spaces and does not quote, so the path is quoted here.
    const scriptArgs = `-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "${file}"`
    const launcher = `Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -ArgumentList ${psQuote(scriptArgs)}`
    return {
      command: 'powershell.exe',
      args: ['-NoProfile', '-NonInteractive', '-EncodedCommand', Buffer.from(launcher, 'utf16le').toString('base64')],
      options: { stdio: 'ignore', windowsHide: true },
      waitMs: 30_000,
    }
  }
  return { command: '/bin/sh', args: [file], options: { detached: true, stdio: 'ignore', windowsHide: true }, waitMs: null }
}

/** Start a launch; throws when a launcher that is waited for does not exit 0. */
export function startScript(launch: ScriptLaunch, io: ScriptSpawner): void {
  if (launch.waitMs === null) {
    io.spawn(launch.command, launch.args, launch.options).unref()
    return
  }
  const result = io.spawnSync(launch.command, launch.args, { ...launch.options, timeout: launch.waitMs })
  if (result.error) throw result.error
  if (result.status !== 0) throw new Error(`${launch.command} exited with ${result.status}`)
}

/**
 * Write the post-quit script into a fresh private temp dir and start it
 * so it outlives the App (see scriptLaunchFor).
 *
 * Windows: the built-in Windows PowerShell 5.1 (powershell.exe, not pwsh),
 * with -ExecutionPolicy Bypass so the default Restricted policy does not
 * block it; the file is UTF-8 with a BOM, which 5.1 needs to read non-ASCII
 * paths (a Chinese user name, for one). A file Node writes carries no
 * Zone.Identifier mark, and Bypass would not check one anyway.
 */
export function writeAndLaunchScript(
  job: ScriptJob,
  options: { platform: NodeJS.Platform; tmpRoot: string; spawnScript: SpawnScript },
): string {
  const dir = mkdtempSync(join(options.tmpRoot, 'navide-version-switch-'))
  chmodSync(dir, 0o700)
  let file: string
  if (options.platform === 'win32') {
    file = join(dir, 'switch.ps1')
    writeFileSync(file, `\uFEFF${buildPs1Script(job)}`, { encoding: 'utf-8', mode: 0o600 })
  } else {
    file = join(dir, 'switch.sh')
    writeFileSync(file, buildShScript(job), { encoding: 'utf-8', mode: 0o600 })
  }
  options.spawnScript(scriptLaunchFor(options.platform, file))
  return file
}
