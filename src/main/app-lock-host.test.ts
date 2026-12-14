import { describe, expect, it } from 'vitest'
import { APP_LOCK_RESULT, handleAppLockRequest } from './app-lock-host'

function client() {
  const sent: Array<[string, Record<string, unknown>]> = []
  return { sent, send: async (type: string, payload: Record<string, unknown>) => { sent.push([type, payload]) } }
}

describe('handleAppLockRequest', () => {
  it('locks and answers the request', async () => {
    let locked = false
    const c = client()
    await handleAppLockRequest(c, { request_id: 'lock:1' }, { lock: () => (locked = true), isLocked: () => locked })
    expect(c.sent).toEqual([[APP_LOCK_RESULT, { request_id: 'lock:1', response: { ok: true, locked: true } }]])
  })

  it('answers not enabled when App Lock is off', async () => {
    const c = client()
    await handleAppLockRequest(c, { request_id: 'lock:2' }, { lock: () => false, isLocked: () => false })
    expect(c.sent[0][1]).toEqual({ request_id: 'lock:2', response: { ok: false, locked: false, error_code: 'NOT_ENABLED' } })
  })

  it('ignores a request without an id', async () => {
    const c = client()
    await handleAppLockRequest(c, {}, { lock: () => true, isLocked: () => true })
    expect(c.sent).toEqual([])
  })
})
