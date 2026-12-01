import { describe, it, expect, afterEach, vi } from 'vitest'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { EventEmitter } from 'node:events'

import { prewarmBackendOnce } from './backend-prewarm'

const made: string[] = []
afterEach(() => {
  for (const d of made.splice(0)) rmSync(d, { recursive: true, force: true })
})

function marker(): string {
  const d = mkdtempSync(join(tmpdir(), 'navide-backend-prewarm-'))
  made.push(d)
  return join(d, 'backend-prewarm-version')
}

function fakeSpawn() {
  const child = Object.assign(new EventEmitter(), { unref: vi.fn() })
  const fn = vi.fn(() => child)
  return { fn, child }
}

describe('prewarmBackendOnce', () => {
  it('starts --prewarm detached, hidden and unwaited on the first start of a version', () => {
    const path = marker()
    const { fn, child } = fakeSpawn()
    expect(prewarmBackendOnce('C:/app/agent_team_backend.exe', path, '0.2.52', fn as never)).toBe(true)
    expect(fn).toHaveBeenCalledWith('C:/app/agent_team_backend.exe', ['--prewarm'], {
      detached: true,
      stdio: 'ignore',
      windowsHide: true,
    })
    expect(child.unref).toHaveBeenCalled()
    expect(readFileSync(path, 'utf8')).toBe('0.2.52')
  })

  it('does nothing again for the same version, and runs once more after an update', () => {
    const path = marker()
    writeFileSync(path, '0.2.52')
    const { fn } = fakeSpawn()
    expect(prewarmBackendOnce('exe', path, '0.2.52', fn as never)).toBe(false)
    expect(fn).not.toHaveBeenCalled()
    expect(prewarmBackendOnce('exe', path, '0.2.53', fn as never)).toBe(true)
    expect(fn).toHaveBeenCalledTimes(1)
  })

  it('never throws: a spawn that fails or errors later changes nothing', () => {
    const path = marker()
    const throwing = vi.fn(() => {
      throw new Error('ENOENT')
    })
    expect(prewarmBackendOnce('missing.exe', path, '0.2.52', throwing as never)).toBe(false)
    const { fn, child } = fakeSpawn()
    expect(prewarmBackendOnce('missing.exe', path, '0.2.52', fn as never)).toBe(true)
    expect(() => child.emit('error', new Error('ENOENT'))).not.toThrow()
  })
})
