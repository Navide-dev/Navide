import { spawn, spawnSync, type ChildProcessWithoutNullStreams, type SpawnOptions } from 'node:child_process'
import { accessSync, constants, realpathSync } from 'node:fs'
import {
  appContainerName,
  assertWindowsSandboxPath,
  buildAppContainerArgs,
  probeWindowsSandbox,
  windowsSandboxedEnvironment,
} from './pluginBackendSandboxWindows'

/**
 * OS sandbox for third-party package backends.
 *
 * A third-party backend is someone else's native code, so it never runs
 * directly: it runs under the platform sandbox built here, or not at all.
 * There is no unsandboxed fallback - a platform without a usable sandbox
 * reports `available: false` and the Host refuses to start the child.
 *
 * What each platform contains (see the third-party-plugin-backend plan):
 * - macOS (verified): Seatbelt via `sandbox-exec`, deny-by-default. The child
 *   reads its own package and private data directory, writes only the data
 *   directory, has no network (not even loopback), no user home, no Keychain.
 *   Children it spawns inherit the same sandbox.
 * - Linux (unverified on real hosts): bubblewrap with every namespace
 *   unshared, including the network. Only the system `bwrap` is used, and only
 *   when a probe proves unprivileged namespaces work on this host.
 * - Windows (unverified on real hosts until the VM round): AppContainer + Job
 *   Object through the bundled navide-sandbox.exe helper
 *   (pluginBackendSandboxWindows.ts). The child reads its own package, writes
 *   only its data directory, has no network capability (loopback included),
 *   cannot open other processes, and everything it starts stays in a job that
 *   dies with the helper. Available only when the helper ships with the Host
 *   and a probe run proves AppContainer works on this machine.
 * No sandbox limits CPU or memory; the resource watchdog does that.
 */

export type BackendSandboxKind = 'seatbelt' | 'bubblewrap' | 'appcontainer'

/**
 * Launch options beyond the paths: the extension point other sandbox work
 * adds to (agreed with C2 and G8 for 0.2.53). Each field defaults to today's
 * behavior on every platform, so an absent option changes nothing.
 * - `network` (owned by C2, backend network): 'none' is the only value until
 *   C2 adds its own; each platform maps it in one place (Seatbelt profile,
 *   bubblewrap args, `appContainerCapabilities`).
 */
export type BackendSandboxNetwork = 'none'

export interface BackendSandboxOptions {
  network?: BackendSandboxNetwork
}

/** AppContainer capabilities for one launch. None: no network at all. The
 * helper accepts internetClient, internetClientServer and
 * privateNetworkClientServer; loopback stays blocked whatever is granted. */
export function appContainerCapabilities(_options: BackendSandboxOptions): string[] {
  return []
}

export interface BackendSandboxPaths {
  /** Canonical, Host-owned package directory (read-only for the child). */
  packageDir: string
  /** Canonical private data directory (the only writable location). */
  dataDir: string
  /** Executable inside packageDir. */
  entryFile: string
  /** The user's real home; its sensitive entries are hidden even from stat. */
  homeDir?: string
}

export type BackendSandboxResolution =
  | {
      available: true
      kind: BackendSandboxKind
      command: string
      args: string[]
      /** AppContainer only: the container (and job) name the helper uses. */
      container?: string
    }
  | { available: false; reason: string }

export interface BackendSandboxProbe {
  platform: NodeJS.Platform
  /** Absolute path of a usable `sandbox-exec`, or null. */
  sandboxExec(): string | null
  /** Absolute path of a system `bwrap` that passed a namespace probe, or null. */
  bubblewrap(): string | null
  /** Windows: path of the bundled navide-sandbox.exe that passed its probe,
   * or null (also while the probe is still running). */
  windowsSandbox?(): string | null
  /** Settles once every asynchronous probe has answered; callers that can
   * wait (admission) await it before reading `windowsSandbox`. */
  ready?(): Promise<void>
}

export interface HostSandboxProbeOptions {
  /** Windows: the bundled helper, or null when this build has none. */
  windowsHelperPath?: () => string | null
  /** Windows: a Host-owned directory the probe may copy the helper into. */
  windowsProbeDir?: string
}

export const SANDBOX_EXEC_PATH = '/usr/bin/sandbox-exec'
const BWRAP_CANDIDATES = ['/usr/bin/bwrap', '/bin/bwrap']

function isExecutable(path: string): boolean {
  try {
    accessSync(path, constants.X_OK)
    return true
  } catch {
    return false
  }
}

let cachedBubblewrap: string | null | undefined

/** Default probe for the running Host. The bwrap probe runs once per process;
 * the AppContainer probe runs once per probe object, asynchronously, started
 * when the probe is created so it is warm before the first backend. */
export function createHostSandboxProbe(
  platform: NodeJS.Platform = process.platform,
  options: HostSandboxProbeOptions = {},
  runWindowsProbe: typeof probeWindowsSandbox = probeWindowsSandbox,
): BackendSandboxProbe {
  let windowsSandbox: string | null = null
  const windowsReady: Promise<void> = (async () => {
    if (platform !== 'win32') return
    // A lookup that throws means no helper, never a rejected ready(): that
    // would fail every backend start instead of reporting the sandbox missing.
    let helper: string | null = null
    try {
      helper = options.windowsHelperPath?.() ?? null
    } catch {
      helper = null
    }
    let usable = false
    if (helper && options.windowsProbeDir) {
      try {
        usable = await runWindowsProbe(helper, options.windowsProbeDir)
      } catch {
        usable = false
      }
    }
    if (usable) {
      windowsSandbox = helper
      return
    }
    console.warn(
      `[plugin-backend] Windows sandbox unavailable: ${helper ? 'the AppContainer probe failed' : 'navide-sandbox.exe is missing from this build'}; third-party backends will not start`,
    )
  })()
  return {
    platform,
    windowsSandbox: () => (platform === 'win32' ? windowsSandbox : null),
    ready: () => windowsReady,
    sandboxExec: () => (platform === 'darwin' && isExecutable(SANDBOX_EXEC_PATH) ? SANDBOX_EXEC_PATH : null),
    bubblewrap: () => {
      if (platform !== 'linux') return null
      if (cachedBubblewrap !== undefined) return cachedBubblewrap
      cachedBubblewrap = null
      for (const candidate of BWRAP_CANDIDATES) {
        if (!isExecutable(candidate)) continue
        // Ubuntu 23.10+ restricts unprivileged user namespaces through
        // AppArmor; only an actual run proves this bwrap can create them.
        const probe = spawnSync(
          candidate,
          ['--unshare-all', '--die-with-parent', '--ro-bind', '/', '/', 'true'],
          { stdio: 'ignore', timeout: 5_000 },
        )
        if (probe.status === 0) {
          cachedBubblewrap = candidate
          break
        }
      }
      return cachedBubblewrap
    },
  }
}

/** Reject paths the profile/argument encoders cannot represent safely. */
function assertSandboxPath(path: string): void {
  if (!path.startsWith('/') || /[\0-\x1f\x7f]/.test(path)) {
    throw new Error('sandbox path must be absolute and free of control characters')
  }
}

function sbplString(value: string): string {
  assertSandboxPath(value)
  return `"${value.replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"`
}

/** Home locations whose existence and metadata the backend must not see.
 * `bsd.sb` grants file-read-metadata everywhere; denying it under all of /Users
 * or /private/tmp makes a real PyInstaller backend exit 255 at start (measured
 * 2026-10-01), so only these known-sensitive locations are hidden. */
export const SENSITIVE_HOME_ENTRIES = [
  '.ssh', '.aws', '.gnupg', '.config', '.kube', '.docker', '.netrc', '.claude', '.codex',
  'Library/Keychains', 'Documents', 'Downloads',
] as const

function sensitiveMetadataDenial(homeDir: string | undefined): string[] {
  if (!homeDir) return []
  const targets = SENSITIVE_HOME_ENTRIES.map((entry) => `(subpath ${sbplString(`${homeDir}/${entry}`)})`)
  return [`(deny file-read-metadata ${targets.join(' ')})`]
}

/**
 * Seatbelt profile for one backend. Measured against a real PyInstaller
 * one-file backend: it needs fork, exec of its own package (it re-executes
 * itself), executable mapping of its package and extraction directory, and
 * SysV semaphores for its loader sync. Exec is limited to the package so every
 * process in the sandbox runs an image from it, which is how the Host finds
 * processes that escaped the tree (see pluginBackendResourceWatchdog.ts).
 * `bsd.sb` supplies the minimal system library and sysctl access; it grants
 * no network, user files or Keychain services.
 */
export function buildSeatbeltProfile(
  paths: Pick<BackendSandboxPaths, 'packageDir' | 'dataDir' | 'homeDir'>,
): string {
  const pkg = sbplString(paths.packageDir)
  const data = sbplString(paths.dataDir)
  return [
    '(version 1)',
    '(deny default)',
    '(import "bsd.sb")',
    ...sensitiveMetadataDenial(paths.homeDir),
    '(allow process-fork)',
    `(allow process-exec (subpath ${pkg}))`,
    `(allow file-read* (subpath ${pkg}) (subpath ${data}))`,
    `(allow file-write* (subpath ${data}))`,
    `(allow file-map-executable (subpath ${pkg}) (subpath ${data}))`,
    '(allow ipc-sysv-sem)',
    '',
  ].join('\n')
}

/** bubblewrap argument vector (everything before the entry file). */
export function buildBubblewrapArgs(paths: BackendSandboxPaths): string[] {
  assertSandboxPath(paths.packageDir)
  assertSandboxPath(paths.dataDir)
  assertSandboxPath(paths.entryFile)
  return [
    '--unshare-all',
    '--die-with-parent',
    '--new-session',
    '--ro-bind', '/usr', '/usr',
    '--ro-bind-try', '/lib', '/lib',
    '--ro-bind-try', '/lib64', '/lib64',
    '--ro-bind-try', '/bin', '/bin',
    '--ro-bind-try', '/etc/ld.so.cache', '/etc/ld.so.cache',
    '--proc', '/proc',
    '--dev', '/dev',
    '--tmpfs', '/tmp',
    '--ro-bind', paths.packageDir, paths.packageDir,
    '--bind', paths.dataDir, paths.dataDir,
    '--chdir', paths.dataDir,
  ]
}

function resolveWindowsSandbox(
  paths: BackendSandboxPaths,
  probe: BackendSandboxProbe,
  options: BackendSandboxOptions,
): BackendSandboxResolution {
  // A machine without the sandbox is reported as such, never as a path problem.
  const helper = probe.windowsSandbox?.() ?? null
  if (!helper) {
    return { available: false, reason: 'the Windows sandbox (AppContainer) is unavailable on this system' }
  }
  try {
    assertWindowsSandboxPath(paths.packageDir)
    assertWindowsSandboxPath(paths.dataDir)
    assertWindowsSandboxPath(paths.entryFile)
  } catch (error) {
    return { available: false, reason: (error as Error).message }
  }
  const container = appContainerName(paths.dataDir)
  return {
    available: true,
    kind: 'appcontainer',
    command: helper,
    args: buildAppContainerArgs(paths, container, appContainerCapabilities(options)),
    container,
  }
}

export function resolveBackendSandbox(
  paths: BackendSandboxPaths,
  probe: BackendSandboxProbe,
  options: BackendSandboxOptions = {},
): BackendSandboxResolution {
  // Platform first: Windows paths are not POSIX paths and are checked by the
  // Windows branch itself.
  if (probe.platform === 'win32') return resolveWindowsSandbox(paths, probe, options)
  if (probe.platform !== 'darwin' && probe.platform !== 'linux') {
    return { available: false, reason: `no backend sandbox for platform ${probe.platform}` }
  }
  try {
    assertSandboxPath(paths.packageDir)
    assertSandboxPath(paths.dataDir)
    assertSandboxPath(paths.entryFile)
  } catch (error) {
    return { available: false, reason: (error as Error).message }
  }
  if (probe.platform === 'darwin') {
    const sandboxExec = probe.sandboxExec()
    if (!sandboxExec) return { available: false, reason: 'macOS sandbox-exec is unavailable' }
    return {
      available: true,
      kind: 'seatbelt',
      command: sandboxExec,
      args: ['-p', buildSeatbeltProfile(paths), paths.entryFile],
    }
  }
  const bwrap = probe.bubblewrap()
  if (!bwrap) {
    return {
      available: false,
      reason: 'bubblewrap is not installed or unprivileged user namespaces are disabled',
    }
  }
  return { available: true, kind: 'bubblewrap', command: bwrap, args: [...buildBubblewrapArgs(paths), '--', paths.entryFile] }
}

/** Environment every sandboxed child sees: the Host map with its home and
 * temporary directories pointed at the private data directory. */
export function sandboxedEnvironment(
  base: Readonly<Record<string, string>> | NodeJS.ProcessEnv | undefined,
  dataDir: string,
): Record<string, string> {
  const env: Record<string, string> = {}
  for (const [key, value] of Object.entries(base ?? {})) {
    if (typeof value === 'string') env[key] = value
  }
  const tmp = `${dataDir}/tmp`
  return {
    ...env,
    HOME: dataDir,
    TMPDIR: `${tmp}/`,
    TMP: tmp,
    TEMP: tmp,
    XDG_CACHE_HOME: `${dataDir}/cache`,
    XDG_CONFIG_HOME: `${dataDir}/config`,
    XDG_DATA_HOME: `${dataDir}/share`,
  }
}

/** Build the supervisor `spawnProcess` replacement for one resolved sandbox.
 * The supervisor's own entry argument must be the sandboxed entry; anything
 * else means the activation changed under us and is refused. */
export function sandboxedSpawnProcess(
  resolution: Extract<BackendSandboxResolution, { available: true }>,
  paths: BackendSandboxPaths,
  spawnImpl: typeof spawn = spawn,
): (entryFile: string, options: SpawnOptions) => ChildProcessWithoutNullStreams {
  return (entryFile, options) => {
    let canonicalEntry: string
    try {
      canonicalEntry = realpathSync(entryFile)
    } catch {
      canonicalEntry = ''
    }
    if (canonicalEntry !== paths.entryFile) {
      throw new Error('sandboxed backend entry does not match the admitted entry')
    }
    const env = resolution.kind === 'appcontainer'
      ? windowsSandboxedEnvironment(options.env, paths.dataDir)
      : sandboxedEnvironment(options.env, paths.dataDir)
    return spawnImpl(resolution.command, resolution.args, {
      ...options,
      shell: false,
      cwd: paths.dataDir,
      env,
      ...(resolution.kind === 'appcontainer' ? { windowsHide: true } : {}),
    }) as ChildProcessWithoutNullStreams
  }
}
