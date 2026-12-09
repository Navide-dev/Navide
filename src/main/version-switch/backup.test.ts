import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createHash } from 'node:crypto'
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  rmSync,
  statSync,
  utimesSync,
  writeFileSync,
} from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, relative } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import {
  BACKUP_RETENTION_DAYS,
  backupRootFor,
  createVersionSwitchBackup,
  planVersionSwitchBackup,
  pruneVersionSwitchBackups,
  snapshotSqliteFile,
  type BackupSources,
} from './backup'
import { sqlColumn } from './sqlite-read'

// Every path in this file lives under a fresh temp dir: the backup must never
// be pointed at real user data from a test.
let root: string

function put(path: string, content: string | Buffer = 'x'): void {
  mkdirSync(dirname(path), { recursive: true })
  writeFileSync(path, content)
}

function makeDb(path: string, rows: number): void {
  mkdirSync(dirname(path), { recursive: true })
  const db = new DatabaseSync(path)
  db.exec('CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)')
  // exec only: a prepared statement would keep the file locked on Windows.
  for (let i = 0; i < rows; i++) db.exec(`INSERT INTO t (v) VALUES ('row-${i}')`)
  db.close()
}

function countRows(path: string): number {
  const db = new DatabaseSync(path, { readOnly: true })
  const [n] = sqlColumn(db, 'COUNT(*)', 'FROM t')
  db.close()
  return Number(n)
}

function listFiles(dir: string): string[] {
  const out: string[] = []
  const walk = (d: string): void => {
    for (const entry of readdirSync(d, { withFileTypes: true })) {
      const p = join(d, entry.name)
      if (entry.isDirectory()) walk(p)
      else out.push(relative(dir, p).split('\\').join('/'))
    }
  }
  walk(dir)
  return out.sort()
}

function hashTree(dir: string): string {
  const h = createHash('sha256')
  for (const rel of listFiles(dir)) {
    h.update(rel)
    h.update(readFileSync(join(dir, rel)))
  }
  return h.digest('hex')
}

function seed(): BackupSources {
  const dataDir = join(root, 'appdata', 'Agent-Team')
  makeDb(join(dataDir, 'navide.db'), 50)
  // Between transactions the backend's rollback journal sits at zero bytes.
  put(join(dataDir, 'navide.db-journal'), '')
  put(join(dataDir, 'keybindings.json'), '{"k":1}')
  put(join(dataDir, 'ui_settings.json'), '{"theme":"dark"}')
  put(join(dataDir, 'updater-settings.json'), '{"autoDownload":true}')
  put(join(dataDir, '.navide-last-version'), '0.2.55')
  put(join(dataDir, 'tokens.json.migrated-v1'), 'old')
  put(join(dataDir, 'plugin-storage-v2', 'navide.plans', 'state.json'), '{"p":1}')
  put(join(dataDir, 'plugins', 'navide.git', 'manifest.json'), '{}')
  put(join(dataDir, 'workspaces', 'abc123', 'meta.json'), '{}')
  // Not part of the user's data: caches, logs, models, earlier backups.
  put(join(dataDir, 'logs', 'main.log'), 'log')
  put(join(dataDir, 'Cache', 'data_0'), 'cache')
  put(join(dataDir, 'models', 'whisper.bin'), 'model')
  put(join(dataDir, 'store-backups', '0.2.54', 'navide.db'), 'old backup')

  const workspace = join(root, 'projects', 'alpha')
  makeDb(join(workspace, '.agent-team', 'navide.db'), 7)
  put(join(workspace, 'src', 'index.ts'), 'code')

  const login = join(root, 'home', '.navide', 'cli-profiles')
  put(join(login, 'claude', 'acc1', 'config-dir', '.credentials.json'), '{"token":"fake"}')
  put(join(login, 'claude', 'acc1', 'config-dir', 'settings.json'), '{}')
  put(join(login, 'claude', 'acc1', 'config-dir', 'projects', 'p', 'session.jsonl'), 'transcript')
  put(join(login, 'claude', 'acc1', 'config-dir', 'big.json'), Buffer.alloc(2 * 1024 * 1024))

  return { dataDir, userDataDir: dataDir, workspaceDirs: [workspace], loginRoots: [login] }
}

const PLENTY = (): number => 1024 ** 4

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'version-switch-backup-'))
})

afterEach(() => {
  rmSync(root, { recursive: true, force: true })
})

describe('backupRootFor', () => {
  it('puts backups beside the data dir, never inside it', () => {
    const dataDir = join(root, 'appdata', 'Agent-Team')
    const backupRoot = backupRootFor(dataDir)
    expect(dirname(backupRoot)).toBe(dirname(dataDir))
    expect(backupRoot.startsWith(dataDir + '/')).toBe(false)
    expect(backupRoot).not.toBe(dataDir)
  })
})

// Each case copies real SQLite files; a busy Windows runner has taken over 5 s.
describe('createVersionSwitchBackup', { timeout: 30_000 }, () => {
  it('copies the main database, project databases, settings, plugin data and login files', async () => {
    const sources = seed()
    const result = await createVersionSwitchBackup({
      sources,
      backupRoot: backupRootFor(sources.dataDir),
      fromVersion: '0.2.55',
      toVersion: '0.2.50',
      now: new Date('2026-12-08T02:30:00Z'),
      freeBytes: PLENTY,
    })
    expect(result.ok).toBe(true)
    if (!result.ok) return
    const files = listFiles(result.dir)
    expect(files).toEqual(
      expect.arrayContaining([
        'manifest.json',
        'data/navide.db',
        'data/keybindings.json',
        'data/ui_settings.json',
        'data/updater-settings.json',
        'data/.navide-last-version',
        'data/plugin-storage-v2/navide.plans/state.json',
        'data/plugins/navide.git/manifest.json',
        'data/workspaces/abc123/meta.json',
        'projects/0/navide.db',
        'login/0/claude/acc1/config-dir/.credentials.json',
        'login/0/claude/acc1/config-dir/settings.json',
      ]),
    )
    expect(countRows(join(result.dir, 'data', 'navide.db'))).toBe(50)
    expect(countRows(join(result.dir, 'projects', '0', 'navide.db'))).toBe(7)
  })

  it('leaves out caches, logs, models, old backups, journals, transcripts and large login files', async () => {
    const sources = seed()
    const result = await createVersionSwitchBackup({
      sources,
      backupRoot: backupRootFor(sources.dataDir),
      fromVersion: '0.2.55',
      toVersion: '0.2.50',
      now: new Date('2026-12-08T02:30:00Z'),
      freeBytes: PLENTY,
    })
    if (!result.ok) throw new Error('backup failed')
    const files = listFiles(result.dir).join('\n')
    expect(files).not.toMatch(/logs\/|Cache\/|models\/|store-backups\/|-journal|migrated-v1/)
    expect(files).not.toMatch(/projects\/p\/session\.jsonl|big\.json|src\/index\.ts/)
  })

  it('records where each project database came from in the manifest', async () => {
    const sources = seed()
    const result = await createVersionSwitchBackup({
      sources,
      backupRoot: backupRootFor(sources.dataDir),
      fromVersion: '0.2.55',
      toVersion: '0.2.13',
      now: new Date('2026-12-08T02:30:00Z'),
      freeBytes: PLENTY,
    })
    if (!result.ok) throw new Error('backup failed')
    const manifest = JSON.parse(readFileSync(join(result.dir, 'manifest.json'), 'utf-8'))
    expect(manifest).toMatchObject({
      schemaVersion: 1,
      fromVersion: '0.2.55',
      toVersion: '0.2.13',
      createdAt: '2026-12-08T02:30:00.000Z',
      dataDir: sources.dataDir,
      projects: [{ index: 0, workspace: sources.workspaceDirs[0] }],
      loginRoots: [{ index: 0, path: sources.loginRoots[0] }],
    })
  })

  it.skipIf(process.platform === 'win32')('writes every file 0600 and every directory 0700', async () => {
    const sources = seed()
    const result = await createVersionSwitchBackup({
      sources,
      backupRoot: backupRootFor(sources.dataDir),
      fromVersion: '0.2.55',
      toVersion: '0.2.50',
      now: new Date('2026-12-08T02:30:00Z'),
      freeBytes: PLENTY,
    })
    if (!result.ok) throw new Error('backup failed')
    expect(statSync(backupRootFor(sources.dataDir)).mode & 0o777).toBe(0o700)
    const walk = (d: string): void => {
      expect(statSync(d).mode & 0o777).toBe(0o700)
      for (const entry of readdirSync(d, { withFileTypes: true })) {
        const p = join(d, entry.name)
        if (entry.isDirectory()) walk(p)
        else expect(statSync(p).mode & 0o777, p).toBe(0o600)
      }
    }
    walk(result.dir)
  })

  it('does not change a single source file', async () => {
    const sources = seed()
    const before = [hashTree(sources.dataDir), hashTree(sources.workspaceDirs[0]), hashTree(sources.loginRoots[0])]
    await createVersionSwitchBackup({
      sources,
      backupRoot: backupRootFor(sources.dataDir),
      fromVersion: '0.2.55',
      toVersion: '0.2.50',
      now: new Date('2026-12-08T02:30:00Z'),
      freeBytes: PLENTY,
    })
    expect([hashTree(sources.dataDir), hashTree(sources.workspaceDirs[0]), hashTree(sources.loginRoots[0])]).toEqual(before)
  })

  it('copies a separate Electron userData dir as well, and the same dir only once', async () => {
    const sources = seed()
    const userDataDir = join(root, 'config', 'agent-team')
    put(join(userDataDir, 'open-windows.json'), '[]')
    put(join(userDataDir, 'plugin-storage-v2', 'x', 'y.json'), '{}')
    const separate = await createVersionSwitchBackup({
      sources: { ...sources, userDataDir },
      backupRoot: backupRootFor(sources.dataDir),
      fromVersion: '0.2.55',
      toVersion: '0.2.50',
      now: new Date('2026-12-08T02:30:00Z'),
      freeBytes: PLENTY,
    })
    if (!separate.ok) throw new Error('backup failed')
    expect(listFiles(separate.dir)).toEqual(
      expect.arrayContaining(['userdata/open-windows.json', 'userdata/plugin-storage-v2/x/y.json']),
    )

    const same = await createVersionSwitchBackup({
      sources,
      backupRoot: backupRootFor(sources.dataDir),
      fromVersion: '0.2.55',
      toVersion: '0.2.50',
      now: new Date('2026-12-08T02:31:00Z'),
      freeBytes: PLENTY,
    })
    if (!same.ok) throw new Error('backup failed')
    expect(listFiles(same.dir).some((f) => f.startsWith('userdata/'))).toBe(false)
  })

  it('refuses without writing anything when the disk lacks room for the backup plus the installer', async () => {
    const sources = seed()
    const plan = planVersionSwitchBackup(sources)
    const backupRoot = backupRootFor(sources.dataDir)
    const result = await createVersionSwitchBackup({
      sources,
      backupRoot,
      fromVersion: '0.2.55',
      toVersion: '0.2.50',
      now: new Date('2026-12-08T02:30:00Z'),
      extraBytes: 300 * 1024 * 1024,
      freeBytes: () => plan.bytes + 300 * 1024 * 1024 - 1,
    })
    expect(result).toMatchObject({ ok: false, code: 'insufficient-space' })
    if (result.ok || result.code !== 'insufficient-space') return
    expect(result.neededBytes).toBeGreaterThanOrEqual(plan.bytes + 300 * 1024 * 1024)
    expect(existsSync(backupRoot) ? readdirSync(backupRoot) : []).toEqual([])
  })

  it('fails without touching the database when a crash left a hot journal beside it', async () => {
    const sources = seed()
    put(join(sources.dataDir, 'navide.db-journal'), Buffer.alloc(4096, 1))
    const before = hashTree(sources.dataDir)
    const result = await createVersionSwitchBackup({
      sources,
      backupRoot: backupRootFor(sources.dataDir),
      fromVersion: '0.2.55',
      toVersion: '0.2.50',
      now: new Date('2026-12-08T02:30:00Z'),
      freeBytes: PLENTY,
    })
    expect(hashTree(sources.dataDir)).toBe(before)
    expect(result).toMatchObject({ ok: false, code: 'failed' })
  })

  it('names the project whose database could not be read', async () => {
    const sources = seed()
    const ws = sources.workspaceDirs[0]
    put(join(ws, '.agent-team', 'navide.db-journal'), Buffer.alloc(4096, 1))
    const result = await createVersionSwitchBackup({
      sources,
      backupRoot: backupRootFor(sources.dataDir),
      fromVersion: '0.2.55',
      toVersion: '0.2.50',
      now: new Date('2026-12-08T02:30:00Z'),
      freeBytes: PLENTY,
      snapshotSqlite: (src, dest) => {
        if (src.startsWith(ws)) throw new Error('attempt to write a readonly database')
        return snapshotSqliteFile(src, dest)
      },
    })
    expect(result).toMatchObject({ ok: false, code: 'failed', workspace: ws })
  })

  it('leaves no half-written backup behind when a copy fails', async () => {
    const sources = seed()
    const backupRoot = backupRootFor(sources.dataDir)
    const result = await createVersionSwitchBackup({
      sources,
      backupRoot,
      fromVersion: '0.2.55',
      toVersion: '0.2.50',
      now: new Date('2026-12-08T02:30:00Z'),
      freeBytes: PLENTY,
      snapshotSqlite: () => {
        throw new Error('disk I/O error')
      },
    })
    expect(result).toMatchObject({ ok: false, code: 'failed' })
    expect(readdirSync(backupRoot)).toEqual([])
  })

  it("saves only Navide's own top-level databases, never Chromium's beside them", async () => {
    // Windows and macOS: userData is the data dir, so Chromium's databases sit
    // next to navide.db; the running Electron holds them locked on Windows.
    const sources = seed()
    makeDb(join(sources.dataDir, 'claude-quota-history.sqlite3'), 3)
    makeDb(join(sources.dataDir, 'declarative_performance_observer.db'), 1)
    put(join(sources.dataDir, 'Cookies.sqlite'), 'chromium')
    // Linux: a separate userData dir holds the same Chromium files.
    const userDataDir = join(root, 'config', 'agent-team')
    makeDb(join(userDataDir, 'declarative_performance_observer.db'), 1)
    const rels = planVersionSwitchBackup({ ...sources, userDataDir }).entries.map((e) => e.rel)
    expect(rels).toEqual(expect.arrayContaining(['data/navide.db', 'data/claude-quota-history.sqlite3']))
    expect(rels.filter((rel) => /declarative_performance_observer|Cookies/.test(rel))).toEqual([])

    const result = await createVersionSwitchBackup({
      sources,
      backupRoot: backupRootFor(sources.dataDir),
      fromVersion: '0.2.55',
      toVersion: '0.2.50',
      now: new Date('2026-12-08T02:30:00Z'),
      freeBytes: PLENTY,
      snapshotSqlite: (src, dest) => {
        if (src.endsWith('declarative_performance_observer.db')) throw new Error('database is locked')
        return snapshotSqliteFile(src, dest)
      },
    })
    expect(result).toMatchObject({ ok: true })
  })

  it('names the database that failed and the original SQLite error code', async () => {
    const sources = seed()
    const result = await createVersionSwitchBackup({
      sources,
      backupRoot: backupRootFor(sources.dataDir),
      fromVersion: '0.2.55',
      toVersion: '0.2.50',
      now: new Date('2026-12-08T02:30:00Z'),
      freeBytes: PLENTY,
      snapshotSqlite: () => {
        // How node:sqlite reports a backup that stopped on a locked source.
        throw Object.assign(new Error('not an error'), { code: 'ERR_SQLITE_ERROR', errcode: 5, errstr: 'database is locked' })
      },
    })
    expect(result).toMatchObject({ ok: false, code: 'failed' })
    if (result.ok) return
    const message = 'message' in result ? result.message : ''
    expect(message).toContain(join(sources.dataDir, 'navide.db'))
    expect(message).toContain('ERR_SQLITE_ERROR')
    expect(message).toContain('errcode 5')
    expect(message).toContain('database is locked')
  })
})

describe('pruneVersionSwitchBackups', () => {
  async function backupAt(sources: BackupSources, iso: string): Promise<string> {
    const result = await createVersionSwitchBackup({
      sources,
      backupRoot: backupRootFor(sources.dataDir),
      fromVersion: '0.2.55',
      toVersion: '0.2.50',
      now: new Date(iso),
      freeBytes: PLENTY,
    })
    if (!result.ok) throw new Error('backup failed')
    return result.dir
  }

  it(`removes backups older than ${BACKUP_RETENTION_DAYS} days and keeps every newer one`, async () => {
    const sources = seed()
    const old = await backupAt(sources, '2026-11-01T00:00:00Z')
    const recent = [
      await backupAt(sources, '2026-11-20T00:00:00Z'),
      await backupAt(sources, '2026-12-01T00:00:00Z'),
      await backupAt(sources, '2026-12-05T00:00:00Z'),
      await backupAt(sources, '2026-12-08T00:00:00Z'),
    ]
    const removed = pruneVersionSwitchBackups(backupRootFor(sources.dataDir), new Date('2026-12-08T03:00:00Z'))
    expect(removed).toEqual([old])
    expect(existsSync(old)).toBe(false)
    for (const dir of recent) expect(existsSync(dir)).toBe(true)
  })

  it('never removes anything it did not write', () => {
    const backupRoot = join(root, 'appdata', 'Agent-Team-version-backups')
    put(join(backupRoot, 'someone-elses', 'file.txt'), 'keep me')
    const stale = new Date('2020-01-01T00:00:00Z')
    utimesSync(join(backupRoot, 'someone-elses'), stale, stale)
    expect(pruneVersionSwitchBackups(backupRoot, new Date('2026-12-08T00:00:00Z'))).toEqual([])
    expect(existsSync(join(backupRoot, 'someone-elses', 'file.txt'))).toBe(true)
  })

  it('is a no-op when no backup has been made yet', () => {
    expect(pruneVersionSwitchBackups(join(root, 'nope'), new Date())).toEqual([])
  })
})
