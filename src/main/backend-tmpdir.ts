import { chmodSync, mkdirSync, readdirSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { warnMain } from './main-log'

/**
 * Where the packaged backend keeps its temporary files: a directory of its
 * own under the data dir, not the OS temp directory.
 *
 * The frozen backend used to be a PyInstaller onefile binary (it is a onedir
 * build now, which unpacks nothing; bundled plugin backends still are). A
 * onefile binary unpacks itself into
 * the temp directory at start and keeps reading from there for as long as it
 * runs -- package metadata, data files and rarely imported extensions are
 * only read on first use. The OS temp cleaners do not know that: macOS removes
 * files under $TMPDIR that have not been accessed for three days, and on
 * 2026-11-08 that took every bundled package's METADATA out from under a
 * backend that had been up since 11-04, after which no MCP session could
 * initialize until the app was restarted. Nothing sweeps the data dir. The
 * sweep below still clears `_MEI*` an earlier onefile version left behind.
 */
export function persistentBackendTmpDir(dataDir: string): string {
  return join(dataDir, 'backend-tmp')
}

/**
 * Where one plugin's packaged backend children keep their temporary files:
 * `backend-tmp/plugins/<pluginId>/`. Bundled plugin backends (Plans and the
 * like) are PyInstaller onefile binaries too, and the same three-day temp
 * sweep applies to them. All instances of one plugin share the directory;
 * each child unpacks into its own uniquely named `_MEI*` inside it.
 *
 * Returns `null` for an id that is not one plain path component, so a bad id
 * can never point a child outside its own directory.
 */
export function pluginBackendTmpDir(dataDir: string, pluginId: string): string | null {
  if (pluginId === '' || pluginId === '.' || pluginId === '..' || /[/\\\0]/.test(pluginId)) return null
  return join(persistentBackendTmpDir(dataDir), 'plugins', pluginId)
}

/**
 * Create `dir` and drop extraction directories (`_MEI*`) a backend left behind
 * when it did not exit cleanly; a clean exit removes its own. Called right
 * before a backend is spawned, when no earlier backend of this app is running.
 *
 * Only `dir`'s own entries are looked at: plugin backends live in
 * `plugins/` below the main backend's directory and may still be running.
 * With `sweep` false the directory is only created -- for a plugin whose
 * other instances may be running and reading their own `_MEI*`.
 *
 * Returns `dir`, or `null` when it cannot be created -- the caller then leaves
 * the OS default temp directory alone rather than point the backend at a path
 * it cannot unpack into.
 */
export function prepareBackendTmpDir(dir: string, sweep = true): string | null {
  try {
    // Owner-only, like any temp directory: what a backend unpacks and writes
    // here is its own. The chmod covers a directory an earlier build created
    // with the default mode; Windows has no mode bits to set.
    mkdirSync(dir, { recursive: true, mode: 0o700 })
    if (process.platform !== 'win32') chmodSync(dir, 0o700)
  } catch {
    return null
  }
  if (!sweep) return dir
  let entries: string[]
  try {
    entries = readdirSync(dir)
  } catch {
    return dir
  }
  for (const name of entries) {
    if (!name.startsWith('_MEI')) continue
    try {
      rmSync(join(dir, name), { recursive: true, force: true })
    } catch {
      // Still in use or already gone; either way not ours to fight over.
    }
  }
  return dir
}

/** What a supervisor reports about one child it spawned into a tracked directory. */
export interface ExtractionDirObserver {
  /** The child answered its first health check: its `_MEI*` exists by now. */
  started(): void
  /** The child exited (or never started). Safe to call more than once. */
  exited(): void
}

interface ExtractionTicket {
  /** `_MEI*` names present right before this child was spawned; null when unreadable. */
  before: Set<string> | null
  /** Another child of this directory was starting at the same time. */
  overlapped: boolean
  resolved: boolean
  /** Resolved without telling which directory is its own. */
  unknown: boolean
  /** The child's own `_MEI*`, once attributed. */
  name: string | null
}

/**
 * Which `_MEI*` extraction directory in one plugin temp directory belongs to
 * which running child. A onefile bootloader removes its own directory only
 * when it gets to exit normally; one that was killed (on Windows, every kill
 * is TerminateProcess) leaves it behind, about 19MB a child.
 *
 * Each child's directory is found by comparing the entries before its spawn
 * with those after its first health reply. Two children starting at the same
 * time cannot be told apart, so neither is attributed: such a child protects
 * every directory (no sweep) until it exits. Never removing a running child's
 * directory matters more than removing every leftover.
 */
export class ExtractionDirTracker {
  private readonly live = new Set<ExtractionTicket>()

  constructor(
    private readonly dir: string,
    private readonly warn: (message: string) => void = warnMain,
  ) {}

  /** Call right before spawning a child into the directory. Drops every
   * `_MEI*` no running child can be using, then starts tracking the new one. */
  beforeSpawn(): ExtractionDirObserver {
    this.sweep()
    const ticket: ExtractionTicket = {
      before: this.extractionDirs(),
      overlapped: false,
      resolved: false,
      unknown: false,
      name: null,
    }
    for (const other of this.live) {
      if (other.resolved) continue
      other.overlapped = true
      ticket.overlapped = true
    }
    this.live.add(ticket)
    return {
      started: () => this.resolve(ticket),
      exited: () => this.exited(ticket),
    }
  }

  private extractionDirs(): Set<string> | null {
    try {
      return new Set(readdirSync(this.dir).filter((name) => name.startsWith('_MEI')))
    } catch {
      return null
    }
  }

  private resolve(ticket: ExtractionTicket): void {
    if (ticket.resolved) return
    ticket.resolved = true
    const before = ticket.before
    const now = ticket.overlapped || !before ? null : this.extractionDirs()
    if (!before || !now) {
      ticket.unknown = true
      return
    }
    const owned = new Set([...this.live].map((other) => other.name))
    const added = [...now].filter((name) => !before.has(name) && !owned.has(name))
    // None added: the child unpacks nothing here (not a onefile build).
    if (added.length === 1) ticket.name = added[0]
    else if (added.length > 1) ticket.unknown = true
  }

  private exited(ticket: ExtractionTicket): void {
    if (!this.live.has(ticket)) return
    this.resolve(ticket)
    this.live.delete(ticket)
    if (ticket.name) this.remove(ticket.name)
  }

  private sweep(): void {
    // A running child whose directory is unknown may be using any of them.
    for (const ticket of this.live) {
      if (!ticket.resolved || ticket.unknown) return
    }
    const owned = new Set([...this.live].map((ticket) => ticket.name))
    for (const name of this.extractionDirs() ?? []) {
      if (!owned.has(name)) this.remove(name)
    }
  }

  /**
   * Call once every child has been stopped (the quit, after the plugin
   * backends): remove each `_MEI*` left in the directory. A killed onefile
   * child on Windows leaves its directory behind, and removing it the moment
   * the bootloader exits can fail while the files are still locked (its
   * Python process going down, a virus scanner). Each failure is retried
   * every `retryMs` within about `budgetMs`, so the quit is held at most that
   * long; what is still locked after that is logged and left for the sweep
   * before the next spawn. Does nothing while any child is running.
   */
  async sweepAfterExit(
    retryMs = 100,
    budgetMs = 1000,
    sleep: (ms: number) => Promise<void> = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
  ): Promise<void> {
    const attempts = Math.max(1, Math.floor(budgetMs / retryMs))
    let pending = this.live.size > 0 ? [] : [...(this.extractionDirs() ?? [])]
    for (let attempt = 1; pending.length > 0; attempt++) {
      const last = attempt >= attempts
      pending = pending.filter((name) => !this.remove(name, last))
      if (last || pending.length === 0) return
      await sleep(retryMs)
      // A child spawned meanwhile may be unpacking into the directory.
      if (this.live.size > 0) return
    }
  }

  /** Remove one extraction directory; false when it is still there. */
  private remove(name: string, logFailure = true): boolean {
    const path = join(this.dir, name)
    try {
      rmSync(path, { recursive: true, force: true })
      return true
    } catch (error) {
      // Windows keeps a file open by a process that is still going locked;
      // the next sweep tries again.
      if (logFailure) {
        const code = (error as NodeJS.ErrnoException | null)?.code
        const message = error instanceof Error ? error.message : String(error)
        this.warn(`[plugin-backend] could not remove ${path}${code ? ` (${code})` : ''}: ${message}`)
      }
      return false
    }
  }
}

const trackers = new Map<string, ExtractionDirTracker>()

/** The one tracker for `dir`: every child spawned into a directory has to be
 * known to the same tracker, or a sweep could remove a running child's files. */
export function extractionDirTracker(dir: string): ExtractionDirTracker {
  let tracker = trackers.get(dir)
  if (!tracker) {
    tracker = new ExtractionDirTracker(dir)
    trackers.set(dir, tracker)
  }
  return tracker
}

/** After the quit has stopped every backend: the last chance this run gets to
 * remove the extraction directories a killed child left behind
 * ({@link ExtractionDirTracker.sweepAfterExit}), every directory at once. */
export async function sweepExtractionDirsAfterQuit(): Promise<void> {
  await Promise.all([...trackers.values()].map((tracker) => tracker.sweepAfterExit()))
}
