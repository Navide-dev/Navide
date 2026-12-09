import { describe, expect, it } from 'vitest'
import { deadBeforeSwitch, noteSwitchStart, paneProblems, remediesFor, remedyFor, SWITCH_SNAPSHOT_TTL_MS, unrecoveredLines, type PaneCheckInput, type SwitchSnapshot } from '../paneRecoveryCheck'

const healthy: PaneCheckInput = {
  status: 'idle',
  hasPty: true,
  deadBefore: false,
  accountDialog: false,
  staleLimitMenu: false,
  loginExpired: false,
  wrongAccount: false,
  queued: 0,
  deliveryOpen: true,
}

describe('paneProblems', () => {
  it('finds nothing on a pane at work or at its prompt', () => {
    expect(paneProblems(healthy)).toEqual([])
    expect(paneProblems({ ...healthy, status: 'running' })).toEqual([])
  })

  // 12-09 03:45: the CLI exited on the account dialog and nothing noticed.
  it('reports a CLI that is gone, unless it was gone before the event', () => {
    expect(paneProblems({ ...healthy, status: 'exited' })).toEqual(['exited'])
    expect(paneProblems({ ...healthy, hasPty: false })).toEqual(['exited'])
    expect(paneProblems({ ...healthy, status: 'error', deadBefore: true })).toEqual([])
  })

  it('reports a CLI that never came up', () => {
    expect(paneProblems({ ...healthy, status: 'starting', accountDialog: true })).toEqual(['still-starting'])
  })

  it('reports every dialog and account problem on a live pane', () => {
    expect(paneProblems({ ...healthy, status: 'awaiting', accountDialog: true, loginExpired: true }))
      .toEqual(['account-dialog', 'login-expired'])
    expect(paneProblems({ ...healthy, staleLimitMenu: true, wrongAccount: true })).toEqual(['limit-menu', 'wrong-account'])
  })

  it('reports a queue that nothing holds and that is not moving', () => {
    expect(paneProblems({ ...healthy, queued: 2 })).toEqual(['queue-stuck'])
    // Held for a reason (mid-turn, out of quota, typing): it is waiting, not stuck.
    expect(paneProblems({ ...healthy, queued: 2, deliveryOpen: false })).toEqual([])
  })
})

describe('remedies', () => {
  it('gives each problem the one remedy it can get', () => {
    expect(remedyFor('exited')).toBe('reopen')
    expect(remedyFor('wrong-account')).toBe('reopen')
    expect(remedyFor('account-dialog')).toBe('answer-dialog')
    expect(remedyFor('limit-menu')).toBe('leave-menu')
    expect(remedyFor('queue-stuck')).toBe('pump')
    expect(remedyFor('login-expired')).toBeNull()
    expect(remedyFor('still-starting')).toBeNull()
  })

  it('runs a remedy once even when two problems share it', () => {
    expect(remediesFor(['exited', 'wrong-account'])).toEqual(['reopen'])
    expect(remediesFor(['account-dialog', 'login-expired', 'queue-stuck'])).toEqual(['answer-dialog', 'pump'])
  })
})

describe('unrecoveredLines', () => {
  it('names each pane and what is wrong with it', () => {
    const text = unrecoveredLines(
      [{ name: 'IDA指揮', problems: ['account-dialog'] }, { name: 'web', problems: ['exited', 'queue-stuck'] }],
      (p) => p.toUpperCase(),
      ': ',
    )
    expect(text).toBe('IDA指揮: ACCOUNT-DIALOG\nweb: EXITED, QUEUE-STUCK')
  })
})

// Review 12-09: a queued switch that settles more than 90 s after it applied,
// or one that names no CLI, read the panes it killed as dead before it.
describe('the panes dead before a switch', () => {
  it('are the ones dead when the switch began, kept through later events', () => {
    const snaps = new Map<string, SwitchSnapshot>()
    noteSwitchStart(snaps, 'claude', ['old'], 1_000)
    // The settle, minutes later: a pane the switch killed is dead by now.
    noteSwitchStart(snaps, 'claude', ['old', 'killed-by-switch'], 200_000)
    expect([...deadBeforeSwitch(snaps, 'claude', ['old', 'killed-by-switch'], 200_000)]).toEqual(['old'])
  })

  it('takes the earliest fresh one when the switch names no CLI', () => {
    const snaps = new Map<string, SwitchSnapshot>()
    noteSwitchStart(snaps, 'codex', ['a', 'b'], 5_000)
    noteSwitchStart(snaps, 'claude', ['a'], 1_000)
    expect([...deadBeforeSwitch(snaps, undefined, ['a', 'b', 'c'], 9_000)]).toEqual(['a'])
  })

  it('falls back to the panes dead now once no snapshot is fresh', () => {
    const snaps = new Map<string, SwitchSnapshot>()
    noteSwitchStart(snaps, 'claude', ['a'], 0)
    const later = SWITCH_SNAPSHOT_TTL_MS + 1
    expect([...deadBeforeSwitch(snaps, 'claude', ['a', 'b'], later)]).toEqual(['a', 'b'])
    // A new switch then starts a new snapshot.
    noteSwitchStart(snaps, 'claude', ['a', 'b'], later)
    expect([...deadBeforeSwitch(snaps, 'claude', ['a', 'b', 'c'], later + 1)]).toEqual(['a', 'b'])
  })
})
