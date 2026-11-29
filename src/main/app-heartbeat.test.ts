import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { HEARTBEAT_INTERVAL_MS, startAppHeartbeat } from './app-heartbeat'

describe('startAppHeartbeat', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('posts a beat with the host token on every interval', () => {
    const fetchFn = vi.fn().mockResolvedValue({ ok: true })
    const stop = startAppHeartbeat(() => ({ host: '127.0.0.1', port: 5000, hostSessionToken: 'tok' }), fetchFn)
    vi.advanceTimersByTime(HEARTBEAT_INTERVAL_MS * 2)
    expect(fetchFn).toHaveBeenCalledTimes(2)
    const [url, init] = fetchFn.mock.calls[0]
    expect(url).toBe('http://127.0.0.1:5000/app/heartbeat')
    expect(init.method).toBe('POST')
    expect(init.headers).toEqual({ authorization: 'Bearer tok' })
    stop()
    vi.advanceTimersByTime(HEARTBEAT_INTERVAL_MS * 2)
    expect(fetchFn).toHaveBeenCalledTimes(2)
  })

  it('skips a beat while there is no backend or no token, and swallows a failed one', async () => {
    let target: { host: string; port: number; hostSessionToken: string } | null = null
    const fetchFn = vi.fn().mockRejectedValue(new Error('ECONNREFUSED'))
    const stop = startAppHeartbeat(() => target, fetchFn)
    vi.advanceTimersByTime(HEARTBEAT_INTERVAL_MS)
    target = { host: '127.0.0.1', port: 5000, hostSessionToken: '' }
    vi.advanceTimersByTime(HEARTBEAT_INTERVAL_MS)
    expect(fetchFn).not.toHaveBeenCalled()
    target = { host: '127.0.0.1', port: 5000, hostSessionToken: 'tok' }
    vi.advanceTimersByTime(HEARTBEAT_INTERVAL_MS)
    await Promise.resolve()
    expect(fetchFn).toHaveBeenCalledTimes(1)
    stop()
  })
})
