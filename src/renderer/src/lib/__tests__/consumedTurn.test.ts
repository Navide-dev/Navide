import { describe, expect, it } from 'vitest'
import { consumedDeliveryInFlight, consumedRecordAt, quietTurnInFlight, QUIET_TURN_STALE_MS } from '../agentMessaging'

// 2026-12-20 drill S3: Claude ends its turn BEFORE it dequeues a message typed
// in mid-turn, so the dequeued envelope's user record is older than the turn
// end Navide received. It was read as the ended turn's history, the turn
// clocks never moved, and a quit in the next seconds saved the pane as idle.
// The record and the Stop hook travel separately, so either can arrive first.
const ms = (iso: string): number => Date.parse(iso)
const endedTurnActivity = ms('2026-12-20T03:00:12.022Z')  // receipt clock
const endedTurnLogged = ms('2026-12-20T03:00:12.500Z')    // its log turn end
const dequeuedRecord = '2026-12-20T03:01:03.078Z'          // transcript clock
const hookStopReceived = ms('2026-12-20T03:01:03.129Z')
const recordReceived = ms('2026-12-20T03:01:03.150Z')

/** What paneQuietTurnInFlight answers from the window's clocks. */
function inFlight(c: {
  lastActiveAt: number
  turnEndReceivedAt: number
  consumed?: { recordAt: number; receivedAt: number }
  lastLoggedTurnEndAt: number
  lastInterruptedAt?: number
  now: number
  trustsTurnEnd?: boolean
}): boolean {
  const trustsTurnEnd = c.trustsTurnEnd ?? true
  return quietTurnInFlight({
    trustsTurnEnd, lastActiveAt: c.lastActiveAt,
    lastTurnEndAt: Math.max(c.turnEndReceivedAt, c.lastInterruptedAt ?? 0), now: c.now,
  }) || consumedDeliveryInFlight({
    trustsTurnEnd, consumed: c.consumed, lastLoggedTurnEndAt: c.lastLoggedTurnEndAt,
    lastInterruptedAt: c.lastInterruptedAt ?? 0, now: c.now,
  })
}

describe('consumedRecordAt', () => {
  it('dates a live envelope record on the transcript clock', () => {
    expect(consumedRecordAt(dequeuedRecord, false)).toBe(ms(dequeuedRecord))
  })
  it('is no evidence for a record a relaunch replays, or one without a readable time', () => {
    expect(consumedRecordAt(dequeuedRecord, true)).toBeNull()
    expect(consumedRecordAt(undefined, false)).toBeNull()
    expect(consumedRecordAt('garbage', false)).toBeNull()
  })
})

describe('a message Claude dequeues after its Stop', () => {
  const consumed = { recordAt: ms(dequeuedRecord), receivedAt: recordReceived }

  it('Stop hook first, envelope record second: working', () => {
    expect(inFlight({
      lastActiveAt: endedTurnActivity, turnEndReceivedAt: hookStopReceived,
      consumed, lastLoggedTurnEndAt: endedTurnLogged, now: recordReceived + 400,
    })).toBe(true)
  })

  it('envelope record first, Stop hook and the logged turn end after it: still working', () => {
    // The record was taken as work on arrival, then the ended turn's ends
    // landed with later receipt times.
    const lateStop = recordReceived + 200
    expect(inFlight({
      lastActiveAt: recordReceived, turnEndReceivedAt: lateStop,
      consumed, lastLoggedTurnEndAt: endedTurnLogged, now: lateStop + 400,
    })).toBe(true)
  })

  it('without the consumed delivery the same clocks read idle (the bug)', () => {
    expect(inFlight({
      lastActiveAt: endedTurnActivity, turnEndReceivedAt: hookStopReceived,
      lastLoggedTurnEndAt: endedTurnLogged, now: recordReceived + 400,
    })).toBe(false)
  })

  it('the dequeued turn logging its own end makes it idle', () => {
    expect(inFlight({
      lastActiveAt: endedTurnActivity, turnEndReceivedAt: recordReceived + 60_000,
      consumed, lastLoggedTurnEndAt: ms('2026-12-20T03:02:03.000Z'), now: recordReceived + 61_000,
    })).toBe(false)
  })

  it('an interrupt received after it makes it idle', () => {
    expect(inFlight({
      lastActiveAt: endedTurnActivity, turnEndReceivedAt: hookStopReceived,
      consumed, lastLoggedTurnEndAt: endedTurnLogged,
      lastInterruptedAt: recordReceived + 5_000, now: recordReceived + 6_000,
    })).toBe(false)
  })

  it('stays bounded by the quiet-turn fuse', () => {
    expect(inFlight({
      lastActiveAt: endedTurnActivity, turnEndReceivedAt: hookStopReceived,
      consumed, lastLoggedTurnEndAt: endedTurnLogged, now: recordReceived + QUIET_TURN_STALE_MS,
    })).toBe(false)
  })

  it('never for a CLI whose turn end is inferred from silence', () => {
    expect(inFlight({
      trustsTurnEnd: false, lastActiveAt: endedTurnActivity, turnEndReceivedAt: hookStopReceived,
      consumed, lastLoggedTurnEndAt: endedTurnLogged, now: recordReceived + 400,
    })).toBe(false)
  })
})

describe('records that are history', () => {
  it('an old non-envelope record arriving after the turn end consumed nothing: idle', () => {
    // isRecordOfEndedTurn already keeps it off the activity clock; no
    // delivery was released, so nothing is consumed.
    expect(inFlight({
      lastActiveAt: endedTurnActivity, turnEndReceivedAt: hookStopReceived,
      lastLoggedTurnEndAt: endedTurnLogged, now: hookStopReceived + 400,
    })).toBe(false)
  })

  it("a late envelope record of the ended turn's own prompt: idle once that turn's end is logged", () => {
    const ownPrompt = { recordAt: ms('2026-12-20T03:00:11.700Z'), receivedAt: recordReceived }
    expect(inFlight({
      lastActiveAt: endedTurnActivity, turnEndReceivedAt: hookStopReceived,
      consumed: ownPrompt, lastLoggedTurnEndAt: endedTurnLogged, now: recordReceived + 400,
    })).toBe(false)
  })
})
