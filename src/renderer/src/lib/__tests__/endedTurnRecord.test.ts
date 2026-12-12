import { describe, expect, it } from 'vitest'
import { isRecordOfEndedTurn, quietTurnInFlight } from '../agentMessaging'

// 0.2.57 (Windows be-account, 12-12): the Stop hook's turn_complete reached the
// window first; the log reader delivered the turn's last assistant record
// (written a second BEFORE the hook) afterwards. Stamped with its receive time,
// that record read as activity after the turn end, and the pane stayed
// "mid-turn" for reclaim with its screen quiet for 10+ minutes.
describe('isRecordOfEndedTurn', () => {
  const local = { agentKey: 'claude' }
  const turnEndReceivedAt = Date.parse('2026-12-11T18:49:54.200Z')

  it('a record written before the turn end the window already has is that turn\'s history', () => {
    expect(isRecordOfEndedTurn('2026-12-11T18:49:52.706Z', turnEndReceivedAt, local)).toBe(true)
  })

  it('a record written after it is new work', () => {
    expect(isRecordOfEndedTurn('2026-12-11T18:50:10.000Z', turnEndReceivedAt, local)).toBe(false)
  })

  it('counts what it cannot judge: no record time (a hook), no turn end, another clock', () => {
    expect(isRecordOfEndedTurn('', turnEndReceivedAt, local)).toBe(false)
    expect(isRecordOfEndedTurn(undefined, turnEndReceivedAt, local)).toBe(false)
    expect(isRecordOfEndedTurn('not a time', turnEndReceivedAt, local)).toBe(false)
    expect(isRecordOfEndedTurn('2026-12-11T18:49:52.706Z', 0, local)).toBe(false)
    expect(isRecordOfEndedTurn('2026-12-11T18:49:52.706Z', turnEndReceivedAt, { agentKey: 'claude', remote: {} })).toBe(false)
    expect(isRecordOfEndedTurn('2026-12-11T18:49:52.706Z', turnEndReceivedAt, { agentKey: 'claude', sshRemote: {} })).toBe(false)
    expect(isRecordOfEndedTurn('2026-12-11T18:49:52.706Z', turnEndReceivedAt, { agentKey: 'cursor' })).toBe(false)
  })

  it('the be-account order: hook turn end, then the late record, leaves the pane out of a turn', () => {
    let lastActiveAt = turnEndReceivedAt - 2_000
    const lastTurnEndAt = turnEndReceivedAt
    const lateRecordReceivedAt = turnEndReceivedAt + 900
    if (!isRecordOfEndedTurn('2026-12-11T18:49:52.706Z', lastTurnEndAt, local)) lastActiveAt = lateRecordReceivedAt
    expect(quietTurnInFlight({
      trustsTurnEnd: true, lastActiveAt, lastTurnEndAt, now: turnEndReceivedAt + 10 * 60_000,
    })).toBe(false)
  })
})
