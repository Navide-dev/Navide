import { spawnSync, type SpawnSyncOptionsWithStringEncoding, type SpawnSyncReturns } from 'node:child_process'

/**
 * The two system tools asked how Navide was installed. Each gets a time limit:
 * a tool that hangs (or times out) answers "unknown", and unknown means the
 * installer is downloaded and installed by hand, never a guess at one click.
 */
export const PROBE_TIMEOUT_MS = 5000

export type RunSync = (command: string, args: string[], options: SpawnSyncOptionsWithStringEncoding) => SpawnSyncReturns<string>

const OPTIONS: SpawnSyncOptionsWithStringEncoding = { encoding: 'utf-8', timeout: PROBE_TIMEOUT_MS }

/** macOS: the running bundle and its signing team, read from the signature itself. */
export function macBundle(execPath: string, run: RunSync = spawnSync): { bundlePath: string; teamId: string } | null {
  const marker = '.app/Contents/MacOS/'
  const at = execPath.indexOf(marker)
  if (at < 0) return null
  const bundlePath = execPath.slice(0, at + 4)
  const result = run('codesign', ['-dv', bundlePath], OPTIONS)
  if (result.error) return null
  const team = /^TeamIdentifier=([A-Z0-9]{10})$/m.exec(`${result.stderr ?? ''}${result.stdout ?? ''}`)
  return team ? { bundlePath, teamId: team[1] } : null
}

/** Linux: whether dpkg owns the running executable, i.e. Navide was installed from the .deb. */
export function ownedByDpkg(file: string, run: RunSync = spawnSync): boolean {
  const result = run('dpkg-query', ['-S', file], OPTIONS)
  return !result.error && result.status === 0
}
