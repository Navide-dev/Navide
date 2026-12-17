import { existsSync, lstatSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { randomUUID } from 'node:crypto'
import { join } from 'node:path'

export const GUARD_MASTER_FILE = '.navide-guard-master.json'

/**
 * This Host's copy of Guard's master switch, which the backend keeps. With
 * the master off, no plugin's "Only allow declared network hosts" applies;
 * each plugin keeps its own switch for when the master is back on. The main
 * window reports the switch on every change and at start; this copy lets a
 * view started before that report follow the last known state. A missing or
 * unreadable copy reads as on: the limits apply, never silently lifted.
 */
export class PluginGuardMasterStore {
  private readonly path: string
  private value: boolean

  constructor(root: string) {
    this.path = join(root, GUARD_MASTER_FILE)
    this.value = this.read()
  }

  on(): boolean {
    return this.value
  }

  set(on: boolean): void {
    if (on === this.value) return
    this.value = on
    mkdirSync(join(this.path, '..'), { recursive: true, mode: 0o700 })
    const tmp = `${this.path}.${randomUUID()}.tmp`
    writeFileSync(tmp, `${JSON.stringify({ schemaVersion: 1, on })}\n`, { mode: 0o600 })
    renameSync(tmp, this.path)
  }

  private read(): boolean {
    try {
      if (!existsSync(this.path)) return true
      const entry = lstatSync(this.path)
      if (!entry.isFile() || entry.isSymbolicLink()) return true
      const parsed = JSON.parse(readFileSync(this.path, 'utf8')) as { schemaVersion?: unknown; on?: unknown }
      return !(parsed?.schemaVersion === 1 && parsed.on === false)
    } catch {
      return true
    }
  }
}
