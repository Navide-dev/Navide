import { execFile, spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync } from 'node:fs'
import { join, win32 } from 'node:path'
import type { ProcessSample, ResourceWatchdogDeps } from './pluginBackendResourceWatchdog'
import { createHostWatchdogDeps } from './pluginBackendResourceWatchdog'

/**
 * Windows sandbox for third-party package backends: AppContainer + Job Object
 * through the bundled `navide-sandbox.exe` helper (native/navide-sandbox; see
 * docs/en-US/security/ta-3-windows-unsandboxed-backend.md, option A).
 *
 * The Host spawns the helper instead of the backend. The helper grants the
 * backend's AppContainer SID read+execute on its package and modify on its
 * private data directory, starts the backend suspended under that SID with no
 * capabilities (so no network, loopback included), puts it in a Job Object
 * that kills everything in it when the helper goes away and lets nothing break
 * away, and passes only its own stdio through. The user profile, %APPDATA%
 * (Navide's data, the plugin store, the trust store), other plugins' data and
 * other processes are out of reach.
 *
 * Available only when the helper ships with this Host and a probe run proves
 * AppContainer works on this machine; otherwise the backend does not start.
 */

export const WINDOWS_SANDBOX_HELPER = 'navide-sandbox.exe'
/** The helper's exit code for its own failures (no backend started). */
export const WINDOWS_SANDBOX_HELPER_FAILURE = 121

/** Packaged: resources/bin; checkout: build/sandbox (pnpm build:sandbox). */
export function windowsSandboxHelperPath(isPackaged: boolean, resourcesPath: string, appPath: string): string | null {
  const path = isPackaged
    ? join(resourcesPath, 'bin', WINDOWS_SANDBOX_HELPER)
    : join(appPath, 'build', 'sandbox', WINDOWS_SANDBOX_HELPER)
  return existsSync(path) ? path : null
}

/** Reject anything but a plain absolute drive path (no UNC, no device or
 * `\\?\` prefix, no quotes or control characters). */
export function assertWindowsSandboxPath(path: string): void {
  if (!/^[A-Za-z]:\\/.test(path) || /[\0-\x1f\x7f"]/.test(path)) {
    throw new Error('sandbox path must be an absolute drive path free of quotes and control characters')
  }
}

/** One AppContainer per plugin data directory, so its ACL grants are reused
 * across launches and versions. Windows compares paths case-insensitively. */
export function appContainerName(dataDir: string): string {
  return `navide.plugin.${createHash('sha256').update(dataDir.toLowerCase()).digest('hex').slice(0, 32)}`
}

/** Helper arguments for one backend (everything after the helper path). */
export function buildAppContainerArgs(
  paths: { packageDir: string; dataDir: string; entryFile: string },
  container: string,
  capabilities: readonly string[] = [],
): string[] {
  assertWindowsSandboxPath(paths.packageDir)
  assertWindowsSandboxPath(paths.dataDir)
  assertWindowsSandboxPath(paths.entryFile)
  return [
    'run',
    '--name', container,
    '--read', paths.packageDir,
    '--write', paths.dataDir,
    ...capabilities.flatMap((capability) => ['--capability', capability]),
    '--', paths.entryFile,
  ]
}

/** Windows counterpart of `sandboxedEnvironment`: the profile, application
 * data and temporary directories all point into the data directory, the only
 * place the backend can write. Windows variable names are case-insensitive,
 * so any spelling of an overridden name in `base` is dropped. */
export function windowsSandboxedEnvironment(
  base: Readonly<Record<string, string>> | NodeJS.ProcessEnv | undefined,
  dataDir: string,
): Record<string, string> {
  const tmp = win32.join(dataDir, 'tmp')
  const overrides: Record<string, string> = {
    HOME: dataDir,
    USERPROFILE: dataDir,
    APPDATA: win32.join(dataDir, 'AppData', 'Roaming'),
    LOCALAPPDATA: win32.join(dataDir, 'AppData', 'Local'),
    TMP: tmp,
    TEMP: tmp,
    XDG_CACHE_HOME: win32.join(dataDir, 'cache'),
    XDG_CONFIG_HOME: win32.join(dataDir, 'config'),
    XDG_DATA_HOME: win32.join(dataDir, 'share'),
  }
  const overridden = new Set(Object.keys(overrides))
  const env: Record<string, string> = {}
  for (const [key, value] of Object.entries(base ?? {})) {
    if (typeof value === 'string' && !overridden.has(key.toUpperCase())) env[key] = value
  }
  return { ...env, ...overrides }
}

/** Run the helper's probe once: it copies itself into `probeDir` and runs that
 * copy inside a probe AppContainer and job. Only exit 0 counts. */
export function probeWindowsSandbox(
  helperPath: string,
  probeDir: string,
  run: typeof spawnSync = spawnSync,
): boolean {
  const result = run(helperPath, ['probe', '--dir', probeDir], {
    stdio: 'ignore',
    timeout: 20_000,
    windowsHide: true,
  })
  return result.status === 0
}

/** Parse `navide-sandbox stats` output into watchdog samples: the helper is
 * the tree root and every process in its job is a child of it. */
export function parseAppContainerStats(stdout: string, rootPid: number): ProcessSample[] {
  let parsed: unknown
  try {
    parsed = JSON.parse(stdout)
  } catch {
    return []
  }
  const rows = (parsed as { processes?: unknown }).processes
  if (!Array.isArray(rows)) return []
  const samples: ProcessSample[] = [{ pid: rootPid, ppid: 0, rssBytes: 0, cpuMs: 0 }]
  for (const row of rows) {
    const { pid, rss, cpuMs } = (row ?? {}) as Record<string, unknown>
    if (![pid, rss, cpuMs].every((value) => typeof value === 'number' && Number.isFinite(value))) continue
    if (pid === rootPid) continue
    samples.push({ pid: pid as number, ppid: rootPid, rssBytes: rss as number, cpuMs: cpuMs as number })
  }
  return samples
}

/** Watchdog dependencies for one AppContainer backend: processes come from
 * the helper's job (Windows has no `ps`), everything else is the Host's. */
export function createAppContainerWatchdogDeps(
  helperPath: string,
  container: string,
  rootPid: number,
  exec: typeof execFile = execFile,
): ResourceWatchdogDeps {
  return {
    ...createHostWatchdogDeps(),
    listProcesses: () =>
      new Promise((resolve) => {
        exec(
          helperPath,
          ['stats', '--name', container, '--pid', String(rootPid)],
          { windowsHide: true, timeout: 10_000, maxBuffer: 1024 * 1024 },
          (error, stdout) => resolve(error ? [] : parseAppContainerStats(String(stdout), rootPid)),
        )
      }),
  }
}
