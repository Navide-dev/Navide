import { describe, expect, it, vi } from 'vitest'
import { withProgressDeadline } from '../terminalLifecycle'

describe('withProgressDeadline', () => {
  it('rejects only after the stall window passes without progress', async () => {
    vi.useFakeTimers()
    try {
      let finish: (v: string) => void = () => {}
      const run = new Promise<string>((r) => { finish = r })
      const d = withProgressDeadline(run, 1_000, 'x.y')
      await vi.advanceTimersByTimeAsync(900)
      d.progress()
      await vi.advanceTimersByTimeAsync(900)
      finish('ok')
      await expect(d.promise).resolves.toBe('ok')
      const stalled = withProgressDeadline(new Promise<string>(() => {}), 1_000, 'x.y')
      const seen = expect(stalled.promise).rejects.toThrow('request x.y timeout')
      await vi.advanceTimersByTimeAsync(1_000)
      await seen
    } finally {
      vi.useRealTimers()
    }
  })
})
