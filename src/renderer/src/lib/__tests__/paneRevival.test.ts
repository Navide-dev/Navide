import { describe, expect, it } from 'vitest'
import { createRevivalHolds, heldThrough, paneQueueEnded } from '../paneRevival'

describe('createRevivalHolds', () => {
  it('holds pane ids until the hold is released', () => {
    const holds = createRevivalHolds()
    const hold = holds.hold(['a', 'b'])
    expect(holds.has('a')).toBe(true)
    expect(holds.has('b')).toBe(true)
    hold.release()
    expect(holds.has('a')).toBe(false)
    expect(holds.has('b')).toBe(false)
  })

  it('keeps a pane held until every wave holding it has released it', () => {
    const holds = createRevivalHolds()
    const first = holds.hold(['a'])
    const second = holds.hold(['a'])
    first.release()
    expect(holds.has('a')).toBe(true)
    second.release()
    expect(holds.has('a')).toBe(false)
  })

  it('follows a pane to the id that replaces it, whatever its name becomes', () => {
    const holds = createRevivalHolds()
    const hold = holds.hold(['a'])
    holds.transfer('a', 'a2')
    holds.transfer('a2', 'a3')
    expect(holds.has('a')).toBe(false)
    expect(holds.has('a2')).toBe(false)
    expect(holds.has('a3')).toBe(true)
    hold.release()
    expect(holds.has('a3')).toBe(false)
  })

  it('a release is idempotent and a transfer of an unheld id does nothing', () => {
    const holds = createRevivalHolds()
    const hold = holds.hold(['a'])
    const other = holds.hold(['b'])
    holds.transfer('x', 'y')
    hold.release()
    hold.release()
    expect(holds.has('b')).toBe(true)
    expect(holds.has('y')).toBe(false)
    other.release()
  })
})

describe('heldThrough', () => {
  it('keeps the hold when the wave finishes: its retries release it later', async () => {
    const holds = createRevivalHolds()
    const hold = holds.hold(['a'])
    await expect(heldThrough(hold, async () => 7)).resolves.toBe(7)
    expect(holds.has('a')).toBe(true)
  })

  it('releases the hold when the wave throws, so the pane is not held for good', async () => {
    const holds = createRevivalHolds()
    const hold = holds.hold(['a'])
    await expect(heldThrough(hold, async () => { throw new Error('boom') })).rejects.toThrow('boom')
    expect(holds.has('a')).toBe(false)
  })
})

describe('paneQueueEnded', () => {
  const base = { realized: true, acp: false, reviving: false }

  it('is ended for an exited or error pane nothing will bring back', () => {
    expect(paneQueueEnded({ ...base, status: 'exited' })).toBe(true)
    expect(paneQueueEnded({ ...base, status: 'error' })).toBe(true)
  })

  it('is not ended while something is bringing it back', () => {
    expect(paneQueueEnded({ ...base, status: 'exited', reviving: true })).toBe(false)
    expect(paneQueueEnded({ ...base, status: 'error', reviving: true })).toBe(false)
  })

  it('is not ended for a placeholder, an ACP pane or a live CLI', () => {
    expect(paneQueueEnded({ ...base, status: 'exited', realized: false })).toBe(false)
    expect(paneQueueEnded({ ...base, status: 'exited', acp: true })).toBe(false)
    for (const status of ['idle', 'running', 'starting', 'stopped', 'awaiting', undefined]) {
      expect(paneQueueEnded({ ...base, status })).toBe(false)
    }
  })
})
