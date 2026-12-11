import { describe, expect, it } from 'vitest'
import { RESUME_BOOT_MAX_MS } from './resumeBoot'
import { updateRestartOutcome, updateRestartSettle } from './updateRestart'

describe('updateRestartOutcome', () => {
  it('counts a pane back only when it reopened its conversation and runs', () => {
    expect(updateRestartOutcome([
      { name: 'a', manual: false, outcome: 'opened', running: true },
      { name: 'b', manual: false, outcome: 'already-open', running: true },
      { name: 'c', manual: false, outcome: 'opened', running: false, error: 'spawn failed' },
      { name: 'd', manual: false, outcome: 'fresh-refused', running: false },
      { name: 'e', manual: false, outcome: 'session-unavailable', running: false },
      { name: 'f', manual: true, outcome: null, running: false },
      { name: 'g', manual: false, outcome: 'error', running: false },
    ])).toEqual({
      resumed: ['a', 'b'],
      failed: [
        { name: 'c', reason: 'failed', detail: 'spawn failed' },
        { name: 'd', reason: 'fresh' },
        { name: 'e', reason: 'fresh' },
        { name: 'f', reason: 'manual' },
        { name: 'g', reason: 'failed' },
      ],
    })
  })
})

describe('updateRestartSettle', () => {
  const spawned = 1_000_000
  const at = (over: Partial<Parameters<typeof updateRestartSettle>[0]>) => updateRestartSettle({
    status: 'running', resumeSpawnedAt: spawned, lastSignalAt: 0, pushReady: false, now: spawned + 1500, ...over,
  })

  it('does not count a resumed CLI as back the moment its process starts', () => {
    // VM 12-11: the toast said 4/4 1.5 s after launch; one CLI then printed
    // "No conversation found" and exited.
    expect(at({})).toBe('pending')
  })

  it('counts it back once the CLI itself has said something since the resume', () => {
    expect(at({ lastSignalAt: spawned + 800 })).toBe('up')
    expect(at({ pushReady: true })).toBe('up')
  })

  it('takes a CLI that exits before saying anything as ended', () => {
    expect(at({ status: 'exited' })).toBe('ended')
    expect(at({ status: 'error', lastSignalAt: spawned + 800 })).toBe('ended')
    expect(at({ status: 'stopped' })).toBe('ended')
  })

  it('keeps waiting while the spawn has not run yet', () => {
    expect(at({ status: 'starting' })).toBe('pending')
    expect(at({ status: 'idle', resumeSpawnedAt: 0 })).toBe('pending')
  })

  it('takes a silent CLI that keeps running past the boot hold as back, like message delivery does', () => {
    expect(at({ now: spawned + RESUME_BOOT_MAX_MS })).toBe('up')
  })

  it('takes a CLI that was reattached live (no resume spawn) as back', () => {
    expect(at({ resumeSpawnedAt: 0 })).toBe('up')
  })
})
