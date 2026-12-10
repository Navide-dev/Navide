import { describe, expect, it } from 'vitest'
import { updateRestartOutcome } from './updateRestart'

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
