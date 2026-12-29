import { describe, expect, it } from 'vitest'
import { WakeClaims, joinedRealizeOutcome, openPaneSessionId, paneOpenAnswer, realizeSettled, sessionHeldElsewhere, sessionRunningElsewhere, type SessionHolder } from '../paneOpenAnswer'

describe('joinedRealizeOutcome', () => {
  it('turns a restore that opened fresh into a refusal for a caller that requires the saved conversation', () => {
    // ui.pane.open{requireResume} that lands on a realize already running (the window's own
    // cold restore under "never") gets that realize's answer, which did not require it.
    expect(joinedRealizeOutcome('fresh', true)).toBe('fresh-refused')
  })

  it('passes every other answer through, and every answer for other callers', () => {
    expect(joinedRealizeOutcome('opened', true)).toBe('opened')
    expect(joinedRealizeOutcome('session-unavailable', true)).toBe('session-unavailable')
    expect(joinedRealizeOutcome('fresh', false)).toBe('fresh')
  })
})

describe('paneOpenAnswer', () => {
  it('reports the session the pane was launched on', () => {
    expect(paneOpenAnswer({ paneId: 'p2', reason: 'opened', realized: true, requireResume: true,
      launchedSessionId: 'sess-1' })).toEqual({ realized: true, reason: 'opened', paneId: 'p2', launchedSessionId: 'sess-1' })
  })

  it('does not report a fresh pane as realized to a caller that requires the saved conversation', () => {
    expect(paneOpenAnswer({ paneId: 'p2', reason: 'fresh', realized: true, requireResume: true,
      launchedSessionId: '' })).toEqual({ realized: false, reason: 'fresh-refused', paneId: 'p2', launchedSessionId: '' })
    expect(paneOpenAnswer({ paneId: 'p2', reason: 'fresh-refused', realized: true, requireResume: true,
      launchedSessionId: '' }).realized).toBe(false)
  })

  it('answers an already open pane with the session it was launched on, or null when unknown', () => {
    expect(paneOpenAnswer({ paneId: 'p1', reason: 'already-open', realized: true, requireResume: true,
      launchedSessionId: undefined })).toEqual({ realized: true, reason: 'already-open', paneId: 'p1', launchedSessionId: null })
  })

  it('leaves other callers exactly as before, fresh included', () => {
    expect(paneOpenAnswer({ paneId: 'p2', reason: 'fresh', realized: true, requireResume: false,
      launchedSessionId: '' })).toEqual({ realized: true, reason: 'fresh', paneId: 'p2', launchedSessionId: '' })
  })
})

describe('openPaneSessionId (what an already open pane answers a wake)', () => {
  // 12-25: a scheduled job's target was open on the very conversation asked for, but had not
  // been opened from a placeholder, so nothing was recorded as launched and the run was skipped.
  it('answers the conversation the pane is on when no launch was recorded', () => {
    expect(openPaneSessionId({}, 'sess-1')).toBe('sess-1')
  })

  it('answers the conversation it moved on to, not the one it was launched on', () => {
    expect(openPaneSessionId({ launchedSessionId: 'sess-1' }, 'sess-2')).toBe('sess-2')
    expect(openPaneSessionId({ launchedSessionId: '' }, 'sess-2')).toBe('sess-2')
  })

  it('never answers the saved conversation for a pane started fresh that only shows its id', () => {
    expect(openPaneSessionId({ launchedSessionId: '', pinnedFromRestore: true }, 'saved')).toBe('')
    expect(openPaneSessionId({ pinnedFromRestore: true }, 'saved')).toBeUndefined()
  })

  it('falls back to the launched one while the pane has no session yet', () => {
    expect(openPaneSessionId({ launchedSessionId: 'sess-1' }, '')).toBe('sess-1')
  })
})

describe('sessionHeldElsewhere', () => {
  const placeholder = { id: 'bound', agentKey: 'claude', sessionId: 'sess-1', realized: false, restoring: false }
  const other = (over: Partial<typeof placeholder>) => ({ ...placeholder, id: 'other', ...over })

  it('finds another pane running the session', () => {
    expect(sessionHeldElsewhere([placeholder, other({ realized: true })], 'bound', 'claude', 'sess-1', new Set())).toBe(true)
  })

  it('finds another pane the window is restoring onto the session right now', () => {
    // A cold restore registers it as a placeholder and realizes it seconds later.
    expect(sessionHeldElsewhere([placeholder, other({ restoring: true })], 'bound', 'claude', 'sess-1', new Set())).toBe(true)
  })

  it('finds another pane queued in the cold restore that has not started yet', () => {
    expect(sessionHeldElsewhere([placeholder, other({})], 'bound', 'claude', 'sess-1', new Set(['other']))).toBe(true)
  })

  it('ignores the pane itself, an idle placeholder, another CLI and an empty session', () => {
    expect(sessionHeldElsewhere([{ ...placeholder, realized: true }], 'bound', 'claude', 'sess-1', new Set(['bound']))).toBe(false)
    expect(sessionHeldElsewhere([placeholder, other({})], 'bound', 'claude', 'sess-1', new Set())).toBe(false)
    expect(sessionHeldElsewhere([placeholder, other({ realized: true, agentKey: 'codex' })], 'bound', 'claude', 'sess-1', new Set())).toBe(false)
    expect(sessionHeldElsewhere([placeholder, other({ realized: true, sessionId: '' })], 'bound', 'claude', '', new Set())).toBe(false)
  })
})

describe('sessionRunningElsewhere', () => {
  const twin: SessionHolder = { id: 'twin', agentKey: 'claude', sessionId: 'sess-1', realized: true, restoring: false }
  const running = (holder: SessionHolder, ended: string[] = []) =>
    sessionRunningElsewhere([{ ...twin, id: 'own' }, holder], 'own', 'claude', 'sess-1', (id) => ended.includes(id))

  it('counts a pane whose CLI runs the conversation, or is being restored onto it', () => {
    expect(running(twin)).toBe(true)
    expect(running({ ...twin, realized: false, restoring: true })).toBe(true)
  })

  // A pane stays realized after its CLI ended: two ended panes must not hold each other back.
  it('does not count one whose CLI ended, a placeholder, or the pane itself', () => {
    expect(running(twin, ['twin'])).toBe(false)
    expect(running({ ...twin, realized: false })).toBe(false)
    expect(running({ ...twin, sessionId: 'sess-2' })).toBe(false)
    expect(sessionRunningElsewhere([{ ...twin, id: 'own' }], 'own', 'claude', 'sess-1', () => false)).toBe(false)
  })
})

describe('WakeClaims', () => {
  // Review LOW-12: only a wake that actually brought the conversation back may keep a later
  // restore off it; a failed wake leaves restores exactly as on main.
  it('lets an ordinary restore through again after a wake that did not open', () => {
    for (const outcome of ['fresh-refused', 'resume-unavailable', 'session-unavailable', 'session-open-elsewhere',
      'error', 'cancelled', 'superseded']) {
      const claims = new WakeClaims()
      claims.claim('bound', 'claude:sess-1')
      claims.settle('bound', outcome)
      expect(claims.holds('claude:sess-1')).toBe(false)
    }
  })

  it('keeps the claim of a wake that opened the conversation', () => {
    const claims = new WakeClaims()
    claims.claim('bound', 'claude:sess-1')
    claims.settle('bound', 'opened')
    expect(claims.holds('claude:sess-1')).toBe(true)
  })

  it('does not drop a claim another wake made for the same conversation', () => {
    const claims = new WakeClaims()
    claims.claim('first', 'claude:sess-1')
    claims.settle('first', 'opened')
    claims.settle('second', 'session-open-elsewhere') // refused before it claimed anything
    expect(claims.holds('claude:sess-1')).toBe(true)
  })
})

describe('realizeSettled (ui.pane.open on a pane a live reattach is still realizing)', () => {
  // VM 0.2.52 (Windows arm64): a scheduled job's wake reopened the workspace, the window
  // reattached the still-running CLI under a new pane id, and ui.pane.open landed while
  // that realize still awaited the backend's record: realized, but no launched session
  // recorded yet. The wake read a mismatch for the very conversation it asked for.
  type Pane = { id: string; formerPaneIds?: string[]; launchedSessionId?: string }

  function reattach(launchedOn: string | Error) {
    const pane: Pane = { id: 'new-id', formerPaneIds: ['old-id'] }
    let finish!: () => void
    const realizing = new Promise<string>((resolve, reject) => {
      finish = () => {
        if (launchedOn instanceof Error) return reject(launchedOn)
        pane.launchedSessionId = launchedOn
        resolve('opened')
      }
    })
    const inFlight = new Map<string, Promise<unknown>>([['old-id', realizing]])
    return { pane, finish, inFlight }
  }

  async function answer(pane: Pane, inFlight: Map<string, Promise<unknown>>) {
    await realizeSettled(pane, (id) => inFlight.get(id))
    return paneOpenAnswer({ paneId: pane.id, reason: 'already-open', realized: true, requireResume: true,
      launchedSessionId: pane.launchedSessionId })
  }

  it('answered without waiting, the reattached pane carries no session (the regression)', () => {
    const { pane } = reattach('sess-1')
    expect(paneOpenAnswer({ paneId: pane.id, reason: 'already-open', realized: true, requireResume: true,
      launchedSessionId: pane.launchedSessionId }).launchedSessionId).toBeNull()
  })

  it('waits for the realize keyed by the replaced placeholder id and answers its session', async () => {
    const { pane, finish, inFlight } = reattach('sess-1')
    const answered = answer(pane, inFlight)
    finish()
    expect(await answered).toEqual({ realized: true, reason: 'already-open', paneId: 'new-id',
      launchedSessionId: 'sess-1' })
  })

  it('still reports a fresh launch, so a wake for the saved conversation keeps refusing it', async () => {
    const { pane, finish, inFlight } = reattach('')
    const answered = answer(pane, inFlight)
    finish()
    expect((await answered).launchedSessionId).toBe('')
  })

  it('does not throw when the realize fails, and does not wait when none runs', async () => {
    const failed = reattach(new Error('spawn failed'))
    const answered = answer(failed.pane, failed.inFlight)
    failed.finish()
    expect((await answered).launchedSessionId).toBeNull()
    const settled: Pane = { id: 'p', launchedSessionId: 'sess-2' }
    expect((await answer(settled, new Map())).launchedSessionId).toBe('sess-2')
  })
})
