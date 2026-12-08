import { chmodSync, mkdtempSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { buildPs1Script, buildShScript, type ScriptJob } from './switch-script'

export interface SpawnDetached {
  (command: string, args: string[]): void
}

/**
 * Write the post-quit script into a fresh private temp dir and start it
 * detached, so it outlives the App.
 *
 * Windows: the built-in Windows PowerShell 5.1 (powershell.exe, not pwsh),
 * with -ExecutionPolicy Bypass so the default Restricted policy does not
 * block it; the file is UTF-8 with a BOM, which 5.1 needs to read non-ASCII
 * paths (a Chinese user name, for one). A file Node writes carries no
 * Zone.Identifier mark, and Bypass would not check one anyway.
 */
export function writeAndLaunchScript(
  job: ScriptJob,
  options: { platform: NodeJS.Platform; tmpRoot: string; spawnDetached: SpawnDetached },
): string {
  const dir = mkdtempSync(join(options.tmpRoot, 'navide-version-switch-'))
  chmodSync(dir, 0o700)
  if (options.platform === 'win32') {
    const file = join(dir, 'switch.ps1')
    writeFileSync(file, `\uFEFF${buildPs1Script(job)}`, { encoding: 'utf-8', mode: 0o600 })
    options.spawnDetached('powershell.exe', [
      '-NoProfile',
      '-NonInteractive',
      '-ExecutionPolicy',
      'Bypass',
      '-WindowStyle',
      'Hidden',
      '-File',
      file,
    ])
    return file
  }
  const file = join(dir, 'switch.sh')
  writeFileSync(file, buildShScript(job), { encoding: 'utf-8', mode: 0o600 })
  options.spawnDetached('/bin/sh', [file])
  return file
}
