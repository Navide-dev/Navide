import { describe, expect, it } from 'vitest'
import { createRevivalHolds, paneQueueEnded } from '../paneRevival'

describe('createRevivalHolds', () => {
  it('holds a name until every wave holding it has released it', () => {
    const holds = createRevivalHolds()
    holds.hold(['a', 'b'])
    holds.hold(['a'])
    holds.release(['a', 'b'])
    expect(holds.has('a')).toBe(true)
    expect(holds.has('b')).toBe(false)
    holds.release(['a'])
    expect(holds.has('a')).toBe(false)
  })

  it('ignores an empty name and a release of a name never held', () => {
    const holds = createRevivalHolds()
    holds.hold([''])
    holds.release(['x'])
    expect(holds.has('')).toBe(false)
    expect(holds.has('x')).toBe(false)
  })
})

describe('paneQueueEnded', () => {
  const base = { realized: true, acp: false, reviving: false }

  it('is ended for an exited or error pane nothing will bring back', () => {
    expect(paneQueueEnded({ ...base, status: 'exited' })).toBe(true)
    expect(paneQueueEnded({ ...base, status: 'error' })).toBe(true)
  })

  it('is not ended while a wave, the PTY-lost batch or a restore is bringing it back', () => {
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
