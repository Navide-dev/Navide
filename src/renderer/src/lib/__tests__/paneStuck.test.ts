import { describe, expect, it } from 'vitest'
import { isTurnInFlight } from '../agentMessaging'
import { PANE_STUCK_AFTER_MS, paneStuckSince, turnOpen } from '../paneStuck'

const MIN = 60_000
const NOW = 100 * MIN

describe('paneStuckSince — a turn in flight with no sign of life', () => {
  it('flags a turn with no log activity and no output for the threshold', () => {
    expect(paneStuckSince({ turnInFlight: true, lastLogActivityAt: NOW - 25 * MIN, lastOutputAt: NOW - 21 * MIN, now: NOW }))
      .toBe(NOW - 21 * MIN)
  })

  it('is not stuck while the terminal still prints (a long command, a test run)', () => {
    expect(paneStuckSince({ turnInFlight: true, lastLogActivityAt: NOW - 60 * MIN, lastOutputAt: NOW - MIN, now: NOW })).toBeNull()
  })

  it('is not stuck while the log still moves', () => {
    expect(paneStuckSince({ turnInFlight: true, lastLogActivityAt: NOW - MIN, lastOutputAt: NOW - 60 * MIN, now: NOW })).toBeNull()
  })

  it('is not stuck between turns, or for a pane that never reported activity', () => {
    expect(paneStuckSince({ turnInFlight: false, lastLogActivityAt: NOW - 60 * MIN, lastOutputAt: 0, now: NOW })).toBeNull()
    expect(paneStuckSince({ turnInFlight: true, lastLogActivityAt: 0, lastOutputAt: 0, now: NOW })).toBeNull()
  })

  it('uses a 20-minute threshold by default', () => {
    expect(PANE_STUCK_AFTER_MS).toBe(20 * MIN)
    const at = NOW - PANE_STUCK_AFTER_MS
    expect(paneStuckSince({ turnInFlight: true, lastLogActivityAt: at, lastOutputAt: at, now: NOW })).toBe(at)
    expect(paneStuckSince({ turnInFlight: true, lastLogActivityAt: at + 1, lastOutputAt: at, now: NOW })).toBeNull()
  })
})

describe('a hung turn can be flagged at all', () => {
  // A turn that started 25 minutes ago, has not ended, and has been silent
  // since: the log's last activity is after its last turn end.
  const lastActiveAt = NOW - 25 * MIN
  const lastTurnEndAt = NOW - 30 * MIN

  it('was never flagged through isTurnInFlight: its two-minute fuse ends the turn first', () => {
    for (let quiet = PANE_STUCK_AFTER_MS; quiet <= 24 * 60 * MIN; quiet += MIN) {
      const now = lastActiveAt + quiet
      const turnInFlight = isTurnInFlight(lastActiveAt, lastTurnEndAt, now)
      expect(paneStuckSince({ turnInFlight, lastLogActivityAt: lastActiveAt, lastOutputAt: lastActiveAt, now })).toBeNull()
    }
  })

  it('is flagged through turnOpen, which the fuse does not end', () => {
    const turnInFlight = turnOpen({ trustsTurnEnd: true, lastActiveAt, lastTurnEndAt })
    expect(paneStuckSince({ turnInFlight, lastLogActivityAt: lastActiveAt, lastOutputAt: NOW - 21 * MIN, now: NOW }))
      .toBe(NOW - 21 * MIN)
  })
})

describe('turnOpen', () => {
  it('is open from activity after the last turn end, for as long as no end comes', () => {
    expect(turnOpen({ trustsTurnEnd: true, lastActiveAt: 10, lastTurnEndAt: 5 })).toBe(true)
  })

  it('is closed by a turn end or an interrupt at or after the last activity', () => {
    expect(turnOpen({ trustsTurnEnd: true, lastActiveAt: 10, lastTurnEndAt: 10 })).toBe(false)
    expect(turnOpen({ trustsTurnEnd: true, lastActiveAt: 10, lastTurnEndAt: 12 })).toBe(false)
    expect(turnOpen({ trustsTurnEnd: true, lastActiveAt: 0, lastTurnEndAt: 0 })).toBe(false)
  })

  it('is never open for a CLI whose turn end is only inferred from silence', () => {
    expect(turnOpen({ trustsTurnEnd: false, lastActiveAt: 10, lastTurnEndAt: 5 })).toBe(false)
  })
})
