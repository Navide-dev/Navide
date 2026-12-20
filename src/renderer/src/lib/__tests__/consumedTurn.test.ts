import { describe, expect, it } from 'vitest'
import { consumeStartsTurn, quietTurnInFlight } from '../agentMessaging'

// 2026-12-20 drill S3: Claude ends its turn BEFORE it dequeues a message typed
// in mid-turn, so the dequeued envelope's user record is older than the turn
// end Navide just received. It was read as the ended turn's history, the turn
// clocks never moved, and a quit in the next seconds saved the pane as idle.
const turnActivityAt = Date.parse('2026-12-20T03:00:12.022Z')
const turnEndAt = Date.parse('2026-12-20T03:01:03.129Z')
const dequeuedRecord = '2026-12-20T03:01:03.078Z'

describe('consumeStartsTurn', () => {
  it('a dequeued envelope newer than the last activity starts the next turn', () => {
    expect(consumeStartsTurn({ timestamp: dequeuedRecord, replayedBeforeResume: false, lastActiveAt: turnActivityAt })).toBe(true)
  })

  it('a late envelope record of the ended turn itself does not', () => {
    // The turn's own hooks were stamped after its prompt record was written.
    expect(consumeStartsTurn({
      timestamp: '2026-12-20T03:00:11.700Z', replayedBeforeResume: false, lastActiveAt: turnActivityAt,
    })).toBe(false)
  })

  it('a record a relaunch replays does not', () => {
    expect(consumeStartsTurn({ timestamp: dequeuedRecord, replayedBeforeResume: true, lastActiveAt: turnActivityAt })).toBe(false)
  })

  it('a record without a readable time does not', () => {
    expect(consumeStartsTurn({ timestamp: undefined, replayedBeforeResume: false, lastActiveAt: turnActivityAt })).toBe(false)
    expect(consumeStartsTurn({ timestamp: 'garbage', replayedBeforeResume: false, lastActiveAt: turnActivityAt })).toBe(false)
  })
})

describe('quietTurnInFlight with a consumed delivery', () => {
  const base = { trustsTurnEnd: true, lastActiveAt: turnActivityAt, lastTurnEndAt: turnEndAt }

  it('reads the pane as working once its dequeued message is consumed after the turn end', () => {
    expect(quietTurnInFlight({ ...base, lastConsumedAt: turnEndAt + 50, now: turnEndAt + 400 })).toBe(true)
  })

  it('an old history record that consumed nothing leaves the ended turn idle', () => {
    expect(quietTurnInFlight({ ...base, lastConsumedAt: 0, now: turnEndAt + 400 })).toBe(false)
    expect(quietTurnInFlight({ ...base, now: turnEndAt + 400 })).toBe(false)
  })

  it('the next turn end makes it idle again', () => {
    expect(quietTurnInFlight({
      ...base, lastConsumedAt: turnEndAt + 50, lastTurnEndAt: turnEndAt + 60_000, now: turnEndAt + 61_000,
    })).toBe(false)
  })

  it('stays bounded by the quiet-turn fuse', () => {
    expect(quietTurnInFlight({ ...base, lastConsumedAt: turnEndAt + 50, now: turnEndAt + 50 + 30 * 60_000 })).toBe(false)
  })

  it('never for a CLI whose turn end is inferred from silence', () => {
    expect(quietTurnInFlight({ ...base, trustsTurnEnd: false, lastConsumedAt: turnEndAt + 50, now: turnEndAt + 400 })).toBe(false)
  })
})
