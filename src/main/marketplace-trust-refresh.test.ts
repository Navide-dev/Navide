import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { TRUST_REFRESH_RESULT, createTrustRefreshSchedule, handleTrustRefreshRequest, readTrustRefreshEnabled, writeTrustRefreshEnabled } from './marketplace-trust-refresh'

let dir = ''
afterEach(() => { if (dir) rmSync(dir, { recursive: true, force: true }) })

function fakeTimers() {
  const timers: Array<{ fn: () => void; ms: number; cleared: boolean; unref: () => void }> = []
  return {
    timers,
    setInterval: (fn: () => void, ms: number) => { const t = { fn, ms, cleared: false, unref: () => {} }; timers.push(t); return t },
    clearInterval: (t: unknown) => { (t as { cleared: boolean }).cleared = true },
  }
}

describe('Marketplace trust refresh setting', () => {
  it('defaults to on and persists a change', () => {
    dir = mkdtempSync(join(tmpdir(), 'trust-refresh-'))
    const file = join(dir, 'marketplace-settings.json')
    expect(readTrustRefreshEnabled(file)).toBe(true)
    writeFileSync(file, '{not json')
    expect(readTrustRefreshEnabled(file)).toBe(true)
    expect(writeTrustRefreshEnabled(file, false)).toBe(false)
    expect(readTrustRefreshEnabled(file)).toBe(false)
  })

  it('runs nothing while off, and restarts when turned back on', () => {
    const refresh = vi.fn()
    const t = fakeTimers()
    const schedule = createTrustRefreshSchedule({ refresh, enabled: false, ...t })
    schedule.start()
    expect(refresh).not.toHaveBeenCalled()
    expect(t.timers).toHaveLength(0)
    schedule.setEnabled(true)
    expect(refresh).toHaveBeenCalledTimes(1)
    expect(t.timers).toHaveLength(1)
    expect(t.timers[0]!.ms).toBe(15 * 60 * 1000)
    schedule.setEnabled(false)
    expect(t.timers[0]!.cleared).toBe(true)
  })

  it('runs at start and on the interval while on', () => {
    const refresh = vi.fn()
    const t = fakeTimers()
    const schedule = createTrustRefreshSchedule({ refresh, enabled: true, ...t })
    schedule.setEnabled(true)
    expect(refresh).not.toHaveBeenCalled()
    schedule.start()
    expect(refresh).toHaveBeenCalledTimes(1)
    t.timers[0]!.fn()
    expect(refresh).toHaveBeenCalledTimes(2)
  })
})

describe('handleTrustRefreshRequest — the settings registry over the Host socket', () => {
  function client() {
    const sent: Array<{ type: string; payload: Record<string, unknown> }> = []
    return { sent, send: async (type: string, payload: Record<string, unknown>) => { sent.push({ type, payload }) } }
  }

  it('answers get and set through the same read/write the IPC uses', async () => {
    let value = true
    const host = { get: () => value, set: vi.fn((next: boolean) => (value = next)) }
    const c = client()
    await handleTrustRefreshRequest(c, { request_id: 'r1', action: 'get' }, host)
    await handleTrustRefreshRequest(c, { request_id: 'r2', action: 'set', enabled: false }, host)
    expect(host.set).toHaveBeenCalledWith(false)
    expect(c.sent).toEqual([
      { type: TRUST_REFRESH_RESULT, payload: { request_id: 'r1', response: { ok: true, enabled: true } } },
      { type: TRUST_REFRESH_RESULT, payload: { request_id: 'r2', response: { ok: true, enabled: false } } },
    ])
  })

  it('refuses a malformed set and ignores a request without an id', async () => {
    const host = { get: () => true, set: vi.fn(() => true) }
    const c = client()
    await handleTrustRefreshRequest(c, { request_id: 'r3', action: 'set', enabled: 'no' }, host)
    await handleTrustRefreshRequest(c, { action: 'get' }, host)
    expect(host.set).not.toHaveBeenCalled()
    expect(c.sent).toEqual([
      { type: TRUST_REFRESH_RESULT, payload: { request_id: 'r3', response: { ok: false, error_code: 'BAD_REQUEST' } } },
    ])
  })
})
