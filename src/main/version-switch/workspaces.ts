import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { sqlColumn } from './sqlite-read'

/**
 * The projects whose databases a switch backs up or sets aside: every folder
 * in the recent-workspaces list (kept in the main database's kv table) that
 * still has a .agent-team/navide.db. Read-only; a database that cannot be
 * read yields no projects rather than a failed switch here — the backup
 * itself reports a locked main database.
 */
export function listKnownWorkspaces(dataDir: string): string[] {
  const dbPath = join(dataDir, 'navide.db')
  if (!existsSync(dbPath)) return []
  let value: string | undefined
  try {
    const db = new DatabaseSync(dbPath, { readOnly: true, timeout: 5000 })
    try {
      const [first] = sqlColumn(db, 'value', "FROM kv WHERE key = 'recent_workspaces'")
      value = typeof first === 'string' ? first : undefined
    } finally {
      db.close()
    }
  } catch {
    return []
  }
  let recent: unknown
  try {
    recent = (JSON.parse(value ?? '{}') as { recent?: unknown }).recent
  } catch {
    return []
  }
  if (!Array.isArray(recent)) return []
  const paths: string[] = []
  for (const entry of recent) {
    const path = (entry as { path?: unknown })?.path
    if (typeof path !== 'string' || paths.includes(path)) continue
    if (existsSync(join(path, '.agent-team', 'navide.db'))) paths.push(path)
  }
  return paths
}
