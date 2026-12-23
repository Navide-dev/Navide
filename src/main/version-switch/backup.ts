import {
  chmodSync,
  copyFileSync,
  existsSync,
  lstatSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  renameSync,
  rmSync,
  statfsSync,
  statSync,
  writeFileSync,
} from 'node:fs'
import { basename, dirname, join, resolve } from 'node:path'
import { backup as sqliteBackup, DatabaseSync } from 'node:sqlite'
import { isMac, isWindows } from '../../shared/osplat'

/**
 * The full backup taken before switching to another App version.
 *
 * It covers what a version switch can damage: the main database, each
 * project's database, settings, plugin data and the CLI login files. It lives
 * beside the data dir rather than in it, so no version's own cleanup (the
 * backend keeps only two store-backups) reaches it and moving the data dir
 * aside for a red version leaves it in place. Files are 0600 and dirs 0700:
 * the copy holds the same secrets as the original. Nothing here is uploaded.
 *
 * Electron-free so it can run against temp dirs in tests.
 */

export const BACKUP_RETENTION_DAYS = 30
export const BACKUP_MANIFEST = 'manifest.json'
const PARTIAL_PREFIX = '.partial-'

/** Room kept free on top of the backup and the installer. */
export const SPACE_MARGIN_BYTES = 256 * 1024 * 1024

export interface BackupSources {
  /** The backend data dir (AGENT_TEAM_DATA_DIR or the platform default). */
  dataDir: string
  /** Electron userData; the same dir as dataDir on macOS and Windows. */
  userDataDir: string
  /** Project roots; each one's .agent-team/navide.db is copied. */
  workspaceDirs: string[]
  /** CLI login homes (dirs or single files); only small files are copied. */
  loginRoots: string[]
}

/** Dirs under the data dir (and userData) that hold user data. */
const DATA_DIRS = [
  'plugin-storage-v2',
  'plugins',
  'plugin-secrets',
  'plugin-local-trust',
  'workspaces',
  'device-trust',
  'Local Storage',
]

/** Login-home dirs that hold transcripts, caches and other bulk, not logins. */
const LOGIN_SKIP_DIRS = new Set([
  'projects',
  'cache',
  'file-history',
  'paste-cache',
  'shell-snapshots',
  'session-env',
  'sessions',
  'plugins',
  'backups',
  'todos',
  'statsig',
  'logs',
  'agent-memory',
  'skills',
  'agents',
  'ide',
])
const LOGIN_MAX_FILE_BYTES = 1024 * 1024

const SQLITE_RE = /\.(db|sqlite|sqlite3)$/i
const SIDECAR_RE = /-(journal|wal|shm)$/i
const TOP_LEVEL_FILE_RE = /\.json$/i
/**
 * The databases Navide itself keeps at the top of the data dir. Named, not
 * matched by extension: on macOS and Windows userData is the same dir, and
 * Chromium's own databases beside these (declarative_performance_observer.db)
 * are held under an exclusive lock by the running App on Windows.
 */
const TOP_LEVEL_DATABASES = new Set(['navide.db', 'claude-quota-history.sqlite3'])

export interface BackupEntry {
  src: string
  /** Path inside the backup dir, '/'-separated. */
  rel: string
  sqlite: boolean
  bytes: number
}

export interface BackupPlan {
  entries: BackupEntry[]
  bytes: number
  separateUserData: boolean
}

export function backupRootFor(dataDir: string): string {
  const dir = resolve(dataDir)
  return join(dirname(dir), `${basename(dir)}-version-backups`)
}

function samePath(a: string, b: string): boolean {
  const ra = resolve(a)
  const rb = resolve(b)
  if (ra === rb) return true
  // macOS and Windows file systems are case-insensitive by default, which is
  // why userData "agent-team" and the backend's "Agent-Team" are one dir there.
  if (isMac() || isWindows()) {
    if (ra.toLowerCase() !== rb.toLowerCase()) return false
    try {
      const sa = statSync(ra)
      const sb = statSync(rb)
      return sa.ino === sb.ino && sa.dev === sb.dev
    } catch {
      return false
    }
  }
  return false
}

function walk(
  dir: string,
  rel: string,
  out: BackupEntry[],
  filter: (name: string, isDir: boolean, bytes: number) => boolean,
): void {
  let names: string[]
  try {
    names = readdirSync(dir)
  } catch {
    return
  }
  for (const name of names.sort()) {
    const src = join(dir, name)
    let st
    try {
      st = lstatSync(src)
    } catch {
      continue
    }
    // Links are never followed: they could lead out of the tree being saved.
    if (st.isSymbolicLink()) continue
    if (st.isDirectory()) {
      if (filter(name, true, 0)) walk(src, `${rel}/${name}`, out, filter)
    } else if (st.isFile()) {
      if (SIDECAR_RE.test(name) || !filter(name, false, st.size)) continue
      out.push({ src, rel: `${rel}/${name}`, sqlite: SQLITE_RE.test(name), bytes: st.size })
    }
  }
}

function planDataDir(dir: string, prefix: string, out: BackupEntry[]): void {
  let names: string[]
  try {
    names = readdirSync(dir)
  } catch {
    return
  }
  for (const name of names.sort()) {
    const src = join(dir, name)
    let st
    try {
      st = lstatSync(src)
    } catch {
      continue
    }
    if (st.isFile()) {
      const wanted = TOP_LEVEL_FILE_RE.test(name) || TOP_LEVEL_DATABASES.has(name) || name.startsWith('.navide-')
      if (!wanted || SIDECAR_RE.test(name)) continue
      out.push({ src, rel: `${prefix}/${name}`, sqlite: SQLITE_RE.test(name), bytes: st.size })
    } else if (st.isDirectory() && DATA_DIRS.includes(name)) {
      walk(src, `${prefix}/${name}`, out, () => true)
    }
  }
}

export function planVersionSwitchBackup(sources: BackupSources): BackupPlan {
  const entries: BackupEntry[] = []
  planDataDir(sources.dataDir, 'data', entries)
  const separateUserData = !samePath(sources.dataDir, sources.userDataDir)
  if (separateUserData) planDataDir(sources.userDataDir, 'userdata', entries)

  sources.workspaceDirs.forEach((workspace, index) => {
    const db = join(workspace, '.agent-team', 'navide.db')
    try {
      const st = lstatSync(db)
      if (st.isFile()) entries.push({ src: db, rel: `projects/${index}/navide.db`, sqlite: true, bytes: st.size })
    } catch {
      // A project without a database has nothing to save.
    }
  })

  sources.loginRoots.forEach((loginRoot, index) => {
    let st
    try {
      st = lstatSync(loginRoot)
    } catch {
      return
    }
    const loginFilter = (name: string, isDir: boolean, bytes: number): boolean =>
      isDir ? !LOGIN_SKIP_DIRS.has(name) && !name.includes('.deleted-') : bytes <= LOGIN_MAX_FILE_BYTES
    if (st.isDirectory()) {
      walk(loginRoot, `login/${index}`, entries, loginFilter)
    } else if (st.isFile() && st.size <= LOGIN_MAX_FILE_BYTES) {
      entries.push({ src: loginRoot, rel: `login/${index}/${basename(loginRoot)}`, sqlite: false, bytes: st.size })
    }
  })

  return { entries, bytes: entries.reduce((sum, e) => sum + e.bytes, 0), separateUserData }
}

/** Free bytes on the volume holding `path` (or its nearest existing parent). */
export function freeBytesAt(path: string): number {
  let dir = resolve(path)
  while (!existsSync(dir)) {
    const parent = dirname(dir)
    if (parent === dir) break
    dir = parent
  }
  const st = statfsSync(dir)
  return Number(st.bavail) * Number(st.bsize)
}

/** A consistent copy of a live SQLite database, via SQLite's online backup. */
export async function snapshotSqliteFile(src: string, dest: string): Promise<void> {
  // Read-only, so the source is never changed: a hot journal left by a crash
  // makes the open fail (and the switch stop) instead of being rolled back
  // here. The timeout rides out a commit in progress on the live database.
  const db = new DatabaseSync(src, { readOnly: true, timeout: 5000 })
  try {
    await sqliteBackup(db, dest)
  } finally {
    db.close()
  }
}

export interface CreateBackupOptions {
  sources: BackupSources
  backupRoot: string
  fromVersion: string
  toVersion: string
  now: Date
  /** Bytes needed beyond the backup itself, e.g. the installer download. */
  extraBytes?: number
  /** Projects the user chose to switch without; listed in the manifest. */
  skippedProjects?: string[]
  freeBytes?: (path: string) => number
  snapshotSqlite?: (src: string, dest: string) => void | Promise<void>
}

export type CreateBackupResult =
  | { ok: true; dir: string; bytes: number; files: number }
  | { ok: false; code: 'insufficient-space'; neededBytes: number; freeBytes: number }
  /** workspace: set when a project's database is what could not be read. */
  | { ok: false; code: 'failed'; message: string; workspace?: string }

function ensurePrivateDir(dir: string): void {
  mkdirSync(dir, { recursive: true, mode: 0o700 })
  chmodSync(dir, 0o700)
}

function stamp(now: Date): string {
  return now.toISOString().replace(/[-:]/g, '').replace(/\.\d+Z$/, 'Z')
}

function safeVersion(version: string): string {
  return version.replace(/[^0-9A-Za-z.-]/g, '_')
}

export async function createVersionSwitchBackup(options: CreateBackupOptions): Promise<CreateBackupResult> {
  const { sources, backupRoot, fromVersion, toVersion, now } = options
  const plan = planVersionSwitchBackup(sources)
  const neededBytes = plan.bytes + (options.extraBytes ?? 0) + SPACE_MARGIN_BYTES
  const free = (options.freeBytes ?? freeBytesAt)(backupRoot)
  if (free < neededBytes) return { ok: false, code: 'insufficient-space', neededBytes, freeBytes: free }

  const name = `${stamp(now)}_${safeVersion(fromVersion)}_to_${safeVersion(toVersion)}`
  let finalDir = join(backupRoot, name)
  for (let n = 2; existsSync(finalDir); n++) finalDir = join(backupRoot, `${name}-${n}`)
  const partial = join(backupRoot, `${PARTIAL_PREFIX}${basename(finalDir)}`)
  const snapshot = options.snapshotSqlite ?? snapshotSqliteFile
  let current: BackupEntry | null = null

  try {
    ensurePrivateDir(backupRoot)
    ensurePrivateDir(partial)
    for (const entry of plan.entries) {
      current = entry
      const dest = join(partial, ...entry.rel.split('/'))
      // Every level gets 0700, not only the leaf.
      const parents: string[] = []
      for (let d = dirname(dest); d !== partial && !existsSync(d); d = dirname(d)) parents.unshift(d)
      for (const d of parents) ensurePrivateDir(d)
      if (entry.sqlite) await snapshot(entry.src, dest)
      else copyFileSync(entry.src, dest)
      chmodSync(dest, 0o600)
    }
    const manifest = {
      schemaVersion: 1,
      createdAt: now.toISOString(),
      fromVersion,
      toVersion,
      dataDir: sources.dataDir,
      userDataDir: plan.separateUserData ? sources.userDataDir : undefined,
      projects: sources.workspaceDirs.map((workspace, index) => ({ index, workspace })),
      ...(options.skippedProjects?.length ? { skippedProjects: options.skippedProjects } : {}),
      loginRoots: sources.loginRoots.map((path, index) => ({ index, path })),
      files: plan.entries.length,
      bytes: plan.bytes,
    }
    const manifestPath = join(partial, BACKUP_MANIFEST)
    writeFileSync(manifestPath, JSON.stringify(manifest, null, 2), { mode: 0o600 })
    chmodSync(manifestPath, 0o600)
    renameSync(partial, finalDir)
    return { ok: true, dir: finalDir, bytes: plan.bytes, files: plan.entries.length }
  } catch (error) {
    rmSync(partial, { recursive: true, force: true })
    const message = current ? `${current.src}: ${describeError(error)}` : describeError(error)
    const project = current?.rel.match(/^projects\/(\d+)\//)
    const workspace = project ? sources.workspaceDirs[Number(project[1])] : undefined
    return workspace ? { ok: false, code: 'failed', message, workspace } : { ok: false, code: 'failed', message }
  }
}

/**
 * node:sqlite can lose SQLite's own code from the message ("not an error"
 * for a backup stopped by a locked source); it is still on the error.
 */
function describeError(error: unknown): string {
  if (!(error instanceof Error)) return String(error)
  const e = error as Error & { code?: unknown; errcode?: unknown; errstr?: unknown }
  const details: string[] = []
  if (typeof e.code === 'string') details.push(e.code)
  if (typeof e.errcode === 'number') details.push(`errcode ${e.errcode}`)
  if (typeof e.errstr === 'string' && e.errstr !== e.message) details.push(e.errstr)
  return details.length > 0 ? `${e.message} (${details.join(', ')})` : e.message
}

function manifestCreatedAt(dir: string): number | null {
  try {
    const doc = JSON.parse(readFileSync(join(dir, BACKUP_MANIFEST), 'utf-8')) as { createdAt?: unknown }
    const at = typeof doc.createdAt === 'string' ? Date.parse(doc.createdAt) : Number.NaN
    return Number.isNaN(at) ? null : at
  } catch {
    return null
  }
}

/**
 * Delete backups older than the retention window. Only dirs this module
 * wrote (a manifest with a creation time) are touched, plus partial dirs a
 * crash left behind; there is no count limit, so switching back and forth
 * never pushes out the one good backup.
 */
export function pruneVersionSwitchBackups(
  backupRoot: string,
  now: Date,
  retentionDays: number = BACKUP_RETENTION_DAYS,
): string[] {
  let names: string[]
  try {
    names = readdirSync(backupRoot)
  } catch {
    return []
  }
  const cutoff = now.getTime() - retentionDays * 24 * 60 * 60 * 1000
  const removed: string[] = []
  for (const name of names.sort()) {
    const dir = join(backupRoot, name)
    let createdAt: number | null
    if (name.startsWith(PARTIAL_PREFIX)) {
      // An interrupted backup: never complete, so judge it by its age alone.
      try {
        createdAt = statSync(dir).mtimeMs
      } catch {
        continue
      }
      if (now.getTime() - createdAt < 24 * 60 * 60 * 1000) continue
    } else {
      createdAt = manifestCreatedAt(dir)
      if (createdAt === null || createdAt >= cutoff) continue
    }
    rmSync(dir, { recursive: true, force: true })
    removed.push(dir)
  }
  return removed
}
