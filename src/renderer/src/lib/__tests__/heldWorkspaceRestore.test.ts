import { describe, it, expect, vi } from 'vitest'
import { peekHeldWorkspace } from '../heldWorkspaceRestore'

const noSleep = (): Promise<void> => Promise.resolve()

describe('peekHeldWorkspace', () => {
  it('waits for the backend before the first peek', async () => {
    const order: string[] = []
    let ready!: () => void
    const waitReady = vi.fn(() => {
      order.push('wait')
      return new Promise<void>((r) => { ready = r })
    })
    const peek = vi.fn(async () => { order.push('peek'); return { ok: 1 } })
    const p = peekHeldWorkspace({ peek, waitReady, sleep: noSleep })
    await Promise.resolve()
    expect(peek).not.toHaveBeenCalled()
    ready()
    expect(await p).toEqual({ ok: 1 })
    expect(order).toEqual(['wait', 'peek'])
  })

  it('retries a peek that times out instead of giving up on the first one', async () => {
    const peek = vi.fn()
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce({ panes: [] })
    const result = await peekHeldWorkspace({ peek, waitReady: async () => {}, sleep: noSleep })
    expect(result).toEqual({ panes: [] })
    expect(peek).toHaveBeenCalledTimes(3)
  })

  it('returns null only after every attempt failed', async () => {
    const peek = vi.fn().mockResolvedValue(null)
    const sleep = vi.fn(noSleep)
    const result = await peekHeldWorkspace({ peek, waitReady: async () => {}, sleep, attempts: 3 })
    expect(result).toBeNull()
    expect(peek).toHaveBeenCalledTimes(3)
    // A pause between attempts, none after the last.
    expect(sleep).toHaveBeenCalledTimes(2)
  })
})
