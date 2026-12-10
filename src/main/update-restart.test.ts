import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { UPDATE_RESTART_MAX_AGE_MS, clearUpdateRestart, markUpdateRestart, takeUpdateRestart } from './update-restart'

describe('update restart note', () => {
  let dir: string
  beforeEach(() => { dir = mkdtempSync(join(tmpdir(), 'update-restart-')) })
  afterEach(() => { rmSync(dir, { recursive: true, force: true }) })

  it('is taken once by the next launch', () => {
    markUpdateRestart(dir, 1_000)
    expect(takeUpdateRestart(dir, 2_000)).toBe(true)
    expect(takeUpdateRestart(dir, 3_000)).toBe(false)
  })

  it('is absent after an ordinary quit or an abandoned install', () => {
    expect(takeUpdateRestart(dir)).toBe(false)
    markUpdateRestart(dir, 1_000)
    clearUpdateRestart(dir)
    expect(takeUpdateRestart(dir, 2_000)).toBe(false)
  })

  it('ignores a stale or unreadable note, and removes it', () => {
    markUpdateRestart(dir, 1_000)
    expect(takeUpdateRestart(dir, 1_000 + UPDATE_RESTART_MAX_AGE_MS + 1)).toBe(false)
    writeFileSync(join(dir, 'update-restart.json'), 'not json')
    expect(takeUpdateRestart(dir)).toBe(false)
  })
})
