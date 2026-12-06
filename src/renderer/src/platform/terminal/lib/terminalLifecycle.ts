export interface TerminalStartupProbe {
  binary_path?: string
  version?: string
  duration_ms?: number
  /** The binary does not identify as the CLI it was started as (#402). */
  warning?: string
  /** The CLI is newer than the version Navide last verified it at; disclosure only. */
  untested_version?: string
  /** Why the probe did not vouch for the binary (`not_found`: no CLI on the backend's PATH). */
  reason?: string
  /** The spawn went ahead anyway, leaving the pane's shell the last word. */
  degraded?: boolean
}

export interface TerminalExitDetails {
  reason: string
  exit_code: number | null
  uptime_ms?: number | null
  signal?: string | null
  startup_probe?: TerminalStartupProbe | null
}

export interface CrashLoopState {
  count: number
  open: boolean
}

export const TERMINAL_CREATE_TIMEOUT_MS = 30_000
// terminal.kill answers once the kill is issued, but a loaded host (dozens of
// panes, CPU pinned) can still hold that past the generic 10s request
// deadline; a timed-out kill drops the pane while the backend finishes late.
export const TERMINAL_KILL_TIMEOUT_MS = 30_000
// A create whose backend reports progress (terminal.create.progress) is failed
// after TERMINAL_CREATE_TIMEOUT_MS without a step, not after that long in all:
// on a host with dozens of panes and the CPU pinned each step is slow, yet the
// create is moving. This is the ceiling however many steps arrive.
export const TERMINAL_CREATE_MAX_MS = 180_000

/** A deadline that counts from the last sign of progress. `promise` rejects
 *  with `request <label> timeout` — the wording the fixed deadline used — when
 *  `stallMs` passes without a `progress()` call. */
export function withProgressDeadline<T>(
  run: Promise<T>,
  stallMs: number,
  label: string,
): { promise: Promise<T>; progress: () => void } {
  let timer: ReturnType<typeof setTimeout> | null = null
  let fail: (err: Error) => void = () => {}
  const arm = (): void => {
    if (timer !== null) clearTimeout(timer)
    timer = setTimeout(() => fail(new Error(`request ${label} timeout`)), stallMs)
  }
  const stalled = new Promise<never>((_, reject) => { fail = reject })
  arm()
  const promise = Promise.race([run, stalled]).finally(() => {
    if (timer !== null) clearTimeout(timer)
    timer = null
  })
  return { promise, progress: () => { if (timer !== null) arm() } }
}

const FAST_EXIT_MS = 1_000
// Windows NTSTATUS for a process torn down by a console control event
// (STATUS_CONTROL_C_EXIT). A CLI that dies this way right after spawn lost its
// pseudoconsole rather than crashed on its own; it takes about a second, so the
// plain FAST_EXIT_MS window misses it and the pane would be rebuilt forever.
export const STATUS_CONTROL_C_EXIT = 0xC000013A
const CONTROL_C_EXIT_MS = 5_000
const CRASH_LIMIT = 3
const crashLoops = new Map<string, CrashLoopState>()

export function terminalCrashKey(input: {
  agentKey?: string
  cwd: string
  resumeKey?: string
  command: string | string[]
}): string {
  const command = Array.isArray(input.command) ? input.command.join('\u0000') : input.command
  return [input.agentKey ?? 'terminal', input.cwd, input.resumeKey || command].join('\u0001')
}

export function recordTerminalExit(
  key: string,
  exit: TerminalExitDetails,
  fastExitMs = FAST_EXIT_MS,
  crashLimit = CRASH_LIMIT,
): CrashLoopState {
  const window = exit.exit_code === STATUS_CONTROL_C_EXIT
    ? Math.max(fastExitMs, CONTROL_C_EXIT_MS)
    : fastExitMs
  const isFastCrash = exit.reason === 'exit'
    && typeof exit.uptime_ms === 'number'
    && exit.uptime_ms <= window
  if (!isFastCrash) {
    crashLoops.delete(key)
    return { count: 0, open: false }
  }
  const count = (crashLoops.get(key)?.count ?? 0) + 1
  const state = { count, open: count >= crashLimit }
  crashLoops.set(key, state)
  return state
}

export function isTerminalCrashLoopOpen(key: string): boolean {
  return crashLoops.get(key)?.open ?? false
}

export function resetTerminalCrashLoop(key: string): void {
  crashLoops.delete(key)
}

// Mirrors app.SHELL_NOT_FOUND_EXIT_CODES / CLI_STARTUP_WINDOW_MS in the backend.
// A shell's "command not found": POSIX shells exit 127, cmd.exe 9009.
const SHELL_NOT_FOUND_EXIT_CODES: ReadonlySet<number> = new Set([127, 9009])
/** How long after spawn a CLI pane's exit still counts as its startup failing. */
export const CLI_STARTUP_WINDOW_MS = 10_000

/** The parts of a terminal.exit that say whether the shell missed the CLI. */
export type StartupExitDetails = Pick<Partial<TerminalExitDetails>, 'exit_code' | 'uptime_ms' | 'signal' | 'startup_probe'>

/** The pane's login shell could not find the CLI either: the probe missed it
 *  on the backend's PATH and let the spawn through, and the shell answered
 *  "not found" inside the startup window. A plain terminal pane carries no
 *  probe, and a 127 past startup is something typed into the CLI, so neither
 *  matches. */
export function shellMissedCli(exit: StartupExitDetails): boolean {
  return exit.startup_probe?.reason === 'not_found'
    && !!exit.startup_probe.degraded
    && typeof exit.exit_code === 'number'
    && SHELL_NOT_FOUND_EXIT_CODES.has(exit.exit_code)
    && typeof exit.uptime_ms === 'number'
    && exit.uptime_ms <= CLI_STARTUP_WINDOW_MS
}

/** A CLI pane's process failed inside the startup window for a reason other
 *  than the shell missing the CLI: a non-zero exit code or a signal. A clean
 *  exit 0, or any exit past startup, is the session simply ending. */
export function cliExitedAtStartup(exit: StartupExitDetails): boolean {
  if (shellMissedCli(exit)) return false
  if (typeof exit.uptime_ms !== 'number' || exit.uptime_ms > CLI_STARTUP_WINDOW_MS) return false
  return !!exit.signal || (typeof exit.exit_code === 'number' && exit.exit_code !== 0)
}

export function formatTerminalExit(exit: TerminalExitDetails): string {
  const lifetime = typeof exit.uptime_ms === 'number'
    ? ` ${exit.uptime_ms}ms after spawn`
    : ''
  const cause = exit.signal
    ? `was terminated by ${exit.signal}`
    : exit.exit_code === null
      ? `ended (${exit.reason})`
      : exit.exit_code === STATUS_CONTROL_C_EXIT
        ? `exited with code ${exit.exit_code} (STATUS_CONTROL_C_EXIT: console control event or pseudoconsole closed)`
        : `exited with code ${exit.exit_code}`
  const binary = exit.startup_probe?.binary_path
  return `Process ${cause}${lifetime}${binary ? ` — ${binary}` : ''}`
}
