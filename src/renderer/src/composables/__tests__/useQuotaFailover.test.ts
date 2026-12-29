// @vitest-environment happy-dom
// useQuotaFailover — the renderer's side of the quota_failover.* contract,
// driven through a fake backend: prepare answered per pane and re-answered
// when a busy pane frees up, commit acted on exactly once per pane with no
// prompt sent, reconnect alignment, announcement buttons carrying the epoch
// the backend checks, and the manual switch-back surviving a closed incident.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick, ref } from 'vue'

const store = vi.hoisted(() => new Map<string, unknown>())
vi.mock('@navide/plugin-ui/shared', () => ({
  settingsGet: (key: string, fallback: unknown) => (store.has(key) ? store.get(key) : fallback),
  settingsSet: (key: string, value: unknown) => {
    store.set(key, value)
  },
}))

import {
  ackPayload,
  noticeFromIncident,
  PREPARE_RECHECK_MS,
  useQuotaFailover,
  type CommitEvent,
  type FailoverCandidate,
  type FailoverIncident,
  type FailoverState,
  type FailoverTransaction,
  type PaneReadiness,
  type PrepareEvent,
  type QuotaFailoverHooks,
} from '../useQuotaFailover'
import { __resetQuotaAnnouncementsForTest, useAnnouncements } from '../useAnnouncements'

type Handler = (raw: unknown) => void

const T0 = '2026-09-21T10:00:00.000Z'
const T1 = '2026-09-21T10:01:00.000Z'

function incident(patch: Partial<FailoverIncident> = {}): FailoverIncident {
  return {
    id: 'inc-1',
    agentKey: 'claude',
    authScope: 'claude',
    outgoingSlotId: 'slot-a',
    epoch: 7,
    state: 'detected',
    reason: null,
    trusted: true,
    attribution: 'pane-history',
    autoAllowed: true,
    tried: [],
    panes: [
      { paneId: 'p1', workspacePath: '/ws/a' },
      { paneId: 'p2', workspacePath: '/ws/a' },
      { paneId: 'p3', workspacePath: '/ws/b' },
    ],
    transactionIds: [],
    detectedAt: T0,
    resetsAt: '2026-09-21T15:00:00.000Z',
    windowKind: 'session',
    closedAt: null,
    updatedAt: T0,
    ...patch,
  }
}

function transaction(patch: Partial<FailoverTransaction> = {}): FailoverTransaction {
  return {
    id: 'tx-1',
    incidentId: 'inc-1',
    agentKey: 'claude',
    authScope: 'claude',
    fromSlotId: 'slot-a',
    toSlotId: 'slot-b',
    automatic: false,
    idempotencyKey: 'k1',
    switchMode: 'restart',
    restartStrategy: 'resume',
    confirmation: 'none',
    state: 'preparing',
    reason: null,
    error: null,
    swapped: false,
    epochBefore: 7,
    epochAfter: null,
    panes: [
      { paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a', ack: null, ackReason: null, settle: null, settleReason: null },
      { paneId: 'p2', termId: 't2', agentKey: 'claude', workspacePath: '/ws/a', ack: null, ackReason: null, settle: null, settleReason: null },
    ],
    createdAt: T0,
    committedAt: null,
    closedAt: null,
    ...patch,
  }
}

function state(patch: Partial<FailoverState> = {}): FailoverState {
  return {
    policy: { mode: 'notify', updatedAt: null },
    capabilities: {
      claude: { agentKey: 'claude', supported: true, switchMode: 'hot', authScope: 'claude', evidence: 'source', resume: 'native', scopes: [], hasSlots: true, todo: '' },
    },
    budget: {},
    epochs: { claude: 7 },
    incidents: [],
    transactions: [],
    ...patch,
  }
}

const labels = {
  agentLabel: (k: string) => (k === 'claude' ? 'Claude Code' : k),
  slotLabel: (_k: string, slot: string) => (slot === '__default__' ? 'Default' : `${slot}@example.com`),
}

describe('noticeFromIncident (pure)', () => {
  const cands: FailoverCandidate[] = [
    { slotId: 'slot-b', tier: 'fresh-headroom', loginState: 'ok', excluded: null, headroom: 78.4, fetchedAt: T0 },
    { slotId: '__default__', tier: 'unknown', loginState: 'ok', excluded: null, headroom: null, fetchedAt: null },
    { slotId: 'slot-a', tier: 'unknown', loginState: 'ok', excluded: 'current', headroom: null, fetchedAt: null },
    { slotId: 'slot-c', tier: 'unknown', loginState: 'signed-out', excluded: 'signed-out', headroom: null, fetchedAt: null },
    { slotId: 'slot-d', tier: 'reset-expected', loginState: 'ok', excluded: 'exhausted', headroom: null, fetchedAt: null },
  ]

  it('lists candidates (default slot included) and the excluded with reasons, current omitted', () => {
    const n = noticeFromIncident(incident(), [], cands, labels)
    expect(n).toMatchObject({
      status: 'detected',
      epoch: 7,
      untrusted: false,
      sourceLabel: 'slot-a@example.com',
      affected: { workspaces: 2, panes: 3 },
      resetExpectedAt: Date.parse('2026-09-21T15:00:00.000Z'),
    })
    expect(n.candidates).toEqual([
      { slotId: 'slot-b', label: 'slot-b@example.com', tier: 'fresh-headroom', detail: '78%' },
      { slotId: '__default__', label: 'Default', tier: 'unknown', detail: undefined },
    ])
    expect(n.excluded).toEqual([
      { label: 'slot-c@example.com', reason: 'signed-out' },
      { label: 'slot-d@example.com', reason: 'exhausted' },
    ])
    expect(n.switchBack).toBeUndefined()
  })

  it('an untrusted incident offers nothing and carries the backend reason', () => {
    const n = noticeFromIncident(incident({ trusted: false, reason: 'usage-window-disagrees' }), [], cands, labels)
    expect(n.untrusted).toBe(true)
    expect(n.candidates).toEqual([])
    expect(n.reason).toBe('usage-window-disagrees')
  })

  it('a failed switch names the account that failed and the one still in use', () => {
    const failed = transaction({ state: 'failed', fromSlotId: 'slot-c', toSlotId: 'slot-b' })
    const n = noticeFromIncident(incident({ state: 'notify-stopped', reason: 'swap-failed' }), [failed], cands, labels)
    expect([n.targetLabel, n.activeLabel]).toEqual(['slot-b@example.com', 'slot-c@example.com'])
    expect(noticeFromIncident(incident({ reason: 'chained-exhaustion' }), [], cands, labels).targetLabel).toBe('slot-a@example.com')
  })

  it('shows awaiting-confirmation from the transaction, and partial from a partial one', () => {
    const awaiting = noticeFromIncident(incident(), [transaction({ state: 'awaiting-confirmation', confirmation: 'required', restartStrategy: 'new-conversation' })], cands, labels)
    expect(awaiting.status).toBe('awaiting-confirmation')
    expect(awaiting.targetLabel).toBe('slot-b@example.com')
    expect(awaiting.candidates).toEqual([])

    const partial = noticeFromIncident(
      incident({ state: 'notify-stopped', reason: 'resume-failed' }),
      [transaction({ state: 'partial', swapped: true, epochAfter: 8, committedAt: T1, panes: [
        { paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a', ack: 'ready', ackReason: null, settle: 'resumed', settleReason: null },
        { paneId: 'p2', termId: 't2', agentKey: 'claude', workspacePath: '/ws/a', ack: 'ready', ackReason: null, settle: 'failed', settleReason: 'missing-session' },
      ] })],
      cands,
      labels,
    )
    expect(partial.status).toBe('partial')
    expect(partial.retryResume).toBe(true)
    expect(partial.epoch).toBe(8)
    expect(partial.switchBack).toEqual({ slotId: 'slot-a', label: 'slot-a@example.com' })
  })

  it('after a commit the buttons carry the post-switch epoch and a switch-back, never more candidates', () => {
    const n = noticeFromIncident(
      incident({ state: 'ready', reason: 'quota-confirmed', closedAt: T1, updatedAt: T1 }),
      [transaction({ state: 'committed', swapped: true, epochAfter: 8, committedAt: T1, closedAt: T1 })],
      cands,
      labels,
    )
    expect(n.status).toBe('ready')
    expect(n.epoch).toBe(8)
    expect(n.candidates).toEqual([])
    expect(n.switchBack).toEqual({ slotId: 'slot-a', label: 'slot-a@example.com' })
    expect(n.retryResume).toBe(false)
  })
})

describe('ackPayload (pure)', () => {
  it('a ready pane claims a turn boundary and names its session', () => {
    expect(ackPayload('tx-1', 'p1', { ready: true, sessionId: 's1', resumable: true })).toEqual({
      transaction_id: 'tx-1', pane_id: 'p1', ready: true, idle: 'turn-boundary', resume: { session_id: 's1', resumable: true },
    })
    expect(ackPayload('tx-1', 'p1', { ready: true, sessionId: null, resumable: false, fresh: true })).toMatchObject({
      ready: true, resume: { session_id: '', resumable: false, fresh: true },
    })
    expect(ackPayload('tx-1', 'p1', { ready: true, sessionId: 's1', resumable: true, asks: true })).toEqual({
      transaction_id: 'tx-1', pane_id: 'p1', ready: true, idle: 'turn-boundary', asks: true, resume: { session_id: 's1', resumable: true },
    })
    expect(ackPayload('tx-1', 'p1', { ready: false, reason: 'busy' })).toEqual({ transaction_id: 'tx-1', pane_id: 'p1', ready: false, reason: 'busy' })
  })
})

describe('useQuotaFailover (fake backend)', () => {
  const handlers = new Map<string, Handler>()
  const sent: { type: string; payload: Record<string, unknown> }[] = []
  let responder: (type: string, payload: Record<string, unknown>) => unknown
  const status = ref<'connected' | 'disconnected'>('disconnected')
  const backend = {
    status,
    send: vi.fn(async (type: string, payload: Record<string, unknown>) => {
      sent.push({ type, payload })
      const answer = responder(type, payload)
      if (answer && typeof answer === 'object' && 'error' in (answer as object)) {
        const e = (answer as { error: { code: string; message: string; details?: Record<string, unknown> } }).error
        return { ok: false, payload: null, error: e }
      }
      return { ok: true, payload: answer, error: null }
    }),
    on: vi.fn((type: string, cb: Handler) => {
      handlers.set(type, cb)
      return () => handlers.delete(type)
    }),
  }
  const readiness = new Map<string, PaneReadiness>()
  const owned = new Set(['p1', 'p2'])
  const termIds = new Map<string, string>([['p1', 't1'], ['p2', 't2']])
  const sessionIds = new Map<string, string>([['p1', 's-p1'], ['p2', 's-p2']])
  let hooks: QuotaFailoverHooks & { restartPane: ReturnType<typeof vi.fn>; openNewConversation: ReturnType<typeof vi.fn>; onSwitchCommitted: ReturnType<typeof vi.fn>; onSwitchRefused: ReturnType<typeof vi.fn>; confirmNewConversation: ReturnType<typeof vi.fn>; confirmLiveIsCurrent: ReturnType<typeof vi.fn>; onIncidentReady: ReturnType<typeof vi.fn> }
  let api: ReturnType<typeof useQuotaFailover>

  function emit(type: string, payload: unknown): void {
    handlers.get(type)?.(payload)
  }
  function sentOf(type: string) {
    return sent.filter((s) => s.type === type).map((s) => s.payload)
  }
  async function flush(): Promise<void> {
    for (let i = 0; i < 6; i++) await Promise.resolve()
  }
  async function reconnect(): Promise<void> {
    status.value = 'disconnected'
    await nextTick()
    status.value = 'connected'
    await nextTick()
    await flush()
  }

  beforeEach(async () => {
    vi.useFakeTimers()
    store.clear()
    store.set('agentTeam.announcements.readIds', [])
    handlers.clear()
    sent.length = 0
    readiness.clear()
    owned.clear(); owned.add('p1'); owned.add('p2')
    termIds.clear(); termIds.set('p1', 't1'); termIds.set('p2', 't2')
    sessionIds.clear(); sessionIds.set('p1', 's-p1'); sessionIds.set('p2', 's-p2')
    responder = (type) => {
      if (type === 'quota_failover.get_state') return state()
      if (type === 'quota_failover.candidates') return { candidates: [] }
      if (type === 'quota_failover.ack' || type === 'quota_failover.settle' || type === 'quota_failover.cancel' || type === 'quota_failover.cancel_confirmation' || type === 'quota_failover.confirm' || type === 'quota_failover.switch') return { transaction: transaction() }
      if (type === 'quota_failover.set_policy') return state({ policy: { mode: 'auto', updatedAt: T0 } })
      return {}
    }
    hooks = {
      ownsPane: (id) => owned.has(id),
      paneReadiness: (id) => readiness.get(id) ?? { ready: true, sessionId: `s-${id}`, resumable: true },
      restartPane: vi.fn(async (pane) => ({ outcome: 'resumed' as const, paneId: `${pane.paneId}-new`, termId: `${pane.termId}-new`, sessionId: `s-${pane.paneId}` })),
      openNewConversation: vi.fn(async (pane) => ({ outcome: 'new-conversation' as const, paneId: `${pane.paneId}-fresh`, termId: `${pane.termId}-fresh` })),
      confirmNewConversation: vi.fn(async () => true),
      confirmLiveIsCurrent: vi.fn(async () => true),
      paneTermId: (id) => termIds.get(id) ?? null,
      paneSessionId: (id) => sessionIds.get(id) ?? null,
      agentLabel: labels.agentLabel,
      slotLabel: labels.slotLabel,
      onSwitchCommitted: vi.fn(),
      onIncidentReady: vi.fn(),
      onSwitchRefused: vi.fn(),
    }
    __resetQuotaAnnouncementsForTest()
    api = useQuotaFailover()
    api.__resetQuotaFailoverForTest()
    api.initQuotaFailover(backend as never, hooks)
    status.value = 'connected'
    await nextTick()
    await flush()
  })

  afterEach(() => {
    api.__resetQuotaFailoverForTest()
    status.value = 'disconnected'
    vi.useRealTimers()
  })

  it('loads state on connect and mirrors a trusted incident into the feed with the backend candidates', async () => {
    expect(sentOf('quota_failover.get_state')).toHaveLength(1)
    responder = (type) => {
      if (type === 'quota_failover.candidates') {
        return { candidates: [{ slotId: 'slot-b', tier: 'fresh-headroom', loginState: 'ok', excluded: null, headroom: 60, fetchedAt: T0 }] }
      }
      return {}
    }
    emit('quota_failover.changed', state({ incidents: [incident()] }))
    await flush()
    expect(sentOf('quota_failover.candidates')).toEqual([{ agent_key: 'claude' }])
    const row = useAnnouncements().items.value.find((i) => i.id === 'quota:inc-1')
    expect(row?.actions).toEqual([
      { kind: 'quota-switch', incidentId: 'inc-1', agentKey: 'claude', epoch: 7, slotId: 'slot-b', label: 'slot-b@example.com', tier: 'fresh-headroom' },
    ])
    // The same incident re-broadcast unchanged is not re-fetched.
    emit('quota_failover.changed', state({ incidents: [incident()] }))
    await flush()
    expect(sentOf('quota_failover.candidates')).toHaveLength(1)
  })

  it('answers prepare per owned pane, parks on a busy one and re-acks when it frees up', async () => {
    readiness.set('p2', { ready: false, reason: 'busy' })
    const ev: PrepareEvent = {
      transactionId: 'tx-1', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
      restartStrategy: 'resume', automatic: true, deadlineAt: T1,
      panes: [
        { paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a' },
        { paneId: 'p2', termId: 't2', agentKey: 'claude', workspacePath: '/ws/a' },
        { paneId: 'p9', termId: 't9', agentKey: 'claude', workspacePath: '/ws/z' },
      ],
    }
    emit('quota_failover.prepare', ev)
    await flush()
    expect(sentOf('quota_failover.ack')).toEqual([
      { transaction_id: 'tx-1', pane_id: 'p1', ready: true, idle: 'turn-boundary', resume: { session_id: 's-p1', resumable: true } },
      { transaction_id: 'tx-1', pane_id: 'p2', ready: false, reason: 'busy' },
    ])
    // Still busy at the first recheck: nothing new, keep waiting.
    await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
    expect(sentOf('quota_failover.ack')).toHaveLength(3)
    expect(sentOf('quota_failover.ack')[2]).toMatchObject({ pane_id: 'p2', ready: false, reason: 'busy' })
    // Turn boundary reached: the ready ack goes out and the polling stops.
    readiness.set('p2', { ready: true, sessionId: 's-p2', resumable: true })
    await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
    expect(sentOf('quota_failover.ack')[3]).toMatchObject({ pane_id: 'p2', ready: true, resume: { session_id: 's-p2', resumable: true } })
    await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS * 3)
    expect(sentOf('quota_failover.ack')).toHaveLength(4)
    // Nothing was restarted or typed by a prepare.
    expect(hooks.restartPane).not.toHaveBeenCalled()
  })

  it('a pane waiting on a permission prompt or holding unsent input refuses once, without polling, where it cannot stay behind', async () => {
    // 12-20 five-hour stall; design B decided by the CEO (Navide指揮) under
    // the user's authority (12-20 12:24)
    // (fix/failover-stall-0259 → feat/failover-per-pane-0259): a prompt holds only its own pane where the
    // backend lets it stay on its account (deferredPanes, tests below). Where it
    // does not (one shared credential, a manual switch) the answer still refuses.
    readiness.set('p1', { ready: false, reason: 'permission-pending' })
    emit('quota_failover.prepare', {
      transactionId: 'tx-1', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
      restartStrategy: 'resume', automatic: true, deadlineAt: T1,
      panes: [{ paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a' }],
    } satisfies PrepareEvent)
    await flush()
    expect(sentOf('quota_failover.ack')).toEqual([{ transaction_id: 'tx-1', pane_id: 'p1', ready: false, reason: 'permission-pending' }])
    await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS * 3)
    expect(sentOf('quota_failover.ack')).toHaveLength(1)
  })

  describe('a pane parked on a prompt stays behind (12-20 five-hour stall; design B decided by the CEO (Navide指揮) under the user\'s authority (12-20 12:24))', () => {
    const prepare: PrepareEvent = {
      transactionId: 'tx-1', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
      restartStrategy: 'resume', automatic: true, deadlineAt: T1,
      panes: [
        { paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a' },
        { paneId: 'p2', termId: 't2', agentKey: 'claude', workspacePath: '/ws/a' },
      ],
    }
    const heldPane = { paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a', ack: 'deferred' as const, ackReason: 'permission-pending', settle: null, settleReason: null }
    function held(patch: Partial<FailoverTransaction> = {}, follow?: Partial<typeof heldPane> & { follow?: 'moved' | 'stayed' | 'current' | 'closed'; followTransactionId?: string }): FailoverTransaction {
      return transaction({ automatic: true, panes: [transaction().panes[1]], deferredPanes: [{ ...heldPane, ...follow }], ...patch })
    }
    const committed = { state: 'committed' as const, swapped: true, epochAfter: 8, committedAt: T1 }

    beforeEach(() => {
      readiness.set('p1', { ready: false, reason: 'permission-pending' })
      responder = (type) => {
        if (type === 'quota_failover.get_state') return state()
        if (type === 'quota_failover.candidates') return { candidates: [] }
        if (type === 'quota_failover.ack') return { transaction: held() }
        return { transaction: transaction() }
      }
    })

    it('12-20 reproduction: 33 panes, one on a prompt; 32 switch and carry on, then it alone switches and carries on', async () => {
      // The app's carry-on note, as App.vue keeps it: set when a pane the quota
      // stopped is found ready under a switch, dropped when that switch is
      // reported closed, read once by the restart of that switch (or of the
      // follow-up that names it).
      const ids = Array.from({ length: 33 }, (_, i) => `p${i}`)
      for (const id of ids) { owned.add(id); termIds.set(id, `t-${id}`); sessionIds.set(id, `s-${id}`) }
      const notes = new Map<string, string>()
      const carriedOn: string[] = []
      readiness.clear()
      readiness.set('p11', { ready: false, reason: 'permission-pending' })
      hooks.paneReadiness = (id, opts) => {
        notes.delete(id)
        const r = readiness.get(id) ?? { ready: true, sessionId: `s-${id}`, resumable: true }
        if (r.ready && opts.transactionId) notes.set(id, opts.transactionId)
        return r
      }
      hooks.onTransactionClosed = vi.fn((txId: string) => {
        for (const [id, tx] of [...notes]) if (tx === txId) notes.delete(id)
      })
      hooks.restartPane = vi.fn(async (pane, ev) => {
        if (notes.get(pane.paneId) === (ev.followsTransactionId ?? ev.transactionId)) carriedOn.push(pane.paneId)
        notes.delete(pane.paneId)
        return { outcome: 'resumed' as const, paneId: `${pane.paneId}-new`, termId: `${pane.termId}-new`, sessionId: `s-${pane.paneId}` }
      })
      const pane = (id: string) => ({ paneId: id, termId: `t-${id}`, agentKey: 'claude', workspacePath: `/ws/${id}` })
      const row = (id: string) => ({ ...pane(id), ack: 'ready' as const, ackReason: null, settle: null, settleReason: null })
      const waiting = { ...pane('p11'), ack: 'deferred' as const, ackReason: 'permission-pending', settle: null, settleReason: null }
      const others = ids.filter((id) => id !== 'p11')
      const main = (patch: Partial<FailoverTransaction>, follow?: { follow: 'moved'; followTransactionId: string }) =>
        transaction({ automatic: true, panes: others.map(row), deferredPanes: [{ ...waiting, ...follow }], ...patch })
      responder = (type) => (type === 'quota_failover.ack' ? { transaction: main({}) } : { candidates: [] })
      // 33 panes answer one after another: let every round trip finish.
      const drain = async () => { for (let n = 0; n < 2000; n++) await Promise.resolve() }

      emit('quota_failover.prepare', { ...prepare, panes: ids.map(pane) })
      await drain()
      expect(sentOf('quota_failover.ack')).toHaveLength(33)
      expect(sentOf('quota_failover.ack')[11]).toEqual({ transaction_id: 'tx-1', pane_id: 'p11', ready: false, reason: 'permission-pending' })
      // The switch: the 32 restart onto the new account and each carries on.
      emit('quota_failover.commit', {
        transactionId: 'tx-1', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
        epoch: 8, switchMode: 'restart', restartStrategy: 'resume', state: 'committed', needsLogin: false, needsLoginReason: null,
        panes: others.map(pane),
      } satisfies CommitEvent)
      await drain()
      expect(carriedOn).toEqual(others)
      // The run settles and closes while p11 still waits: nothing is said to be closed yet.
      emit('quota_failover.changed', state({ epochs: { claude: 8 }, recentTransactions: [main({ ...committed, closedAt: T1 })] }))
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS * 3)
      expect(hooks.restartPane).toHaveBeenCalledTimes(32)
      expect(hooks.onTransactionClosed).not.toHaveBeenCalledWith('tx-1')
      // Answered; its turn hits the spent account's limit and it is ready.
      responder = (type) => (type === 'quota_failover.ack'
        ? { transaction: main({ ...committed, closedAt: T1 }, { follow: 'moved', followTransactionId: 'tx-f' }) }
        : { candidates: [] })
      readiness.set('p11', { ready: true, sessionId: 's-p11', resumable: true })
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      await drain()
      expect(sentOf('quota_failover.ack')[33]).toMatchObject({ pane_id: 'p11', ready: true })
      // A state broadcast lands before the follow-up's commit: the note stays.
      emit('quota_failover.changed', state({ epochs: { claude: 8 }, recentTransactions: [main({ ...committed, closedAt: T1 }, { follow: 'moved', followTransactionId: 'tx-f' })] }))
      await drain()
      expect(hooks.onTransactionClosed).not.toHaveBeenCalledWith('tx-1')
      emit('quota_failover.commit', {
        transactionId: 'tx-f', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
        epoch: 8, switchMode: 'restart', restartStrategy: 'resume', state: 'committed', needsLogin: false, needsLoginReason: null,
        panes: [pane('p11')], followsTransactionId: 'tx-1',
      } satisfies CommitEvent)
      await drain()
      // It alone switched, resumed and carries on; then the switch is closed.
      expect(hooks.restartPane).toHaveBeenCalledTimes(33)
      expect(hooks.restartPane.mock.calls[32][0]).toMatchObject({ paneId: 'p11' })
      expect(carriedOn).toEqual([...others, 'p11'])
      expect(sentOf('quota_failover.settle').at(-1)).toEqual(
        { transaction_id: 'tx-f', pane_id: 'p11', outcome: 'resumed', new_pane_id: 'p11-new', term_id: 't-p11-new', session_id: 's-p11' })
      expect(hooks.onTransactionClosed).toHaveBeenCalledWith('tx-1')
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS * 5)
      expect(sentOf('quota_failover.ack')).toHaveLength(34)
    })

    it('a pane held by background work is not reported again until that is gone', async () => {
      readiness.set('p1', { ready: false, reason: 'background-work' })
      emit('quota_failover.prepare', prepare)
      await flush()
      emit('quota_failover.changed', state({ epochs: { claude: 8 }, transactions: [held(committed)] }))
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS * 3)
      const ofP1 = () => sentOf('quota_failover.ack').filter((a) => (a as { pane_id: string }).pane_id === 'p1')
      expect(ofP1()).toEqual([{ transaction_id: 'tx-1', pane_id: 'p1', ready: false, reason: 'background-work' }])
      readiness.set('p1', { ready: true, sessionId: 's1', resumable: true })
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      expect(ofP1()[1]).toMatchObject({ pane_id: 'p1', ready: true })
    })

    const commitTo = (id: string, patch: Partial<CommitEvent> = {}): CommitEvent => ({
      transactionId: id, incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
      epoch: 8, switchMode: 'restart', restartStrategy: 'resume', state: 'committed', needsLogin: false, needsLoginReason: null,
      panes: [{ paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a' }], ...patch,
    })

    it.each([
      ['the switch', commitTo('tx-1')],
      ['its follow-up', commitTo('tx-f', { followsTransactionId: 'tx-1' })],
    ])('a pane that is not free at its turn in %s waits and is asked again, not reported as failed', async (_what, ev) => {
      responder = (type) => (type === 'quota_failover.settle' || type === 'quota_failover.ack'
        ? { transaction: held({ ...committed, id: ev.transactionId }, { ackReason: 'input-pending' }) } : { candidates: [] })
      readiness.set('p1', { ready: false, reason: 'input-pending' })
      hooks.restartPane.mockResolvedValueOnce({ outcome: 'failed', reason: 'input-pending' })
      emit('quota_failover.commit', ev)
      await flush()
      expect(sentOf('quota_failover.settle')).toEqual([{ transaction_id: ev.transactionId, pane_id: 'p1', outcome: 'held', reason: 'input-pending' }])
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS * 2)
      expect(sentOf('quota_failover.ack')).toEqual([])
      readiness.set('p1', { ready: true, sessionId: 's-p1', resumable: true })
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      expect(sentOf('quota_failover.ack')[0]).toMatchObject({ transaction_id: ev.transactionId, pane_id: 'p1', ready: true })
    })

    it('where the backend lets no pane stay behind, it is still reported as failed', async () => {
      responder = (_type, payload) => (payload.outcome === 'held' ? { error: { code: 'BAD_REQUEST', message: 'no' } } : { transaction: transaction() })
      hooks.restartPane.mockResolvedValueOnce({ outcome: 'failed', reason: 'busy' })
      emit('quota_failover.commit', commitTo('tx-1'))
      await flush()
      expect(sentOf('quota_failover.settle').map((s) => s.outcome)).toEqual(['held', 'failed'])
    })

    it('a held pane a later switch asks is judged for that switch only', async () => {
      emit('quota_failover.prepare', prepare)
      await flush()
      const later = transaction({ id: 'tx-2', state: 'waiting-safe' })
      emit('quota_failover.changed', state({ epochs: { claude: 8 }, transactions: [held(committed), later] }))
      const asked = vi.fn(async () => ({ ready: true as const, sessionId: 's1', resumable: true }))
      hooks.paneReadiness = asked
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS * 3)
      expect(asked).not.toHaveBeenCalled()
      emit('quota_failover.changed', state({ epochs: { claude: 8 }, transactions: [held(committed)], recentTransactions: [{ ...later, state: 'cancelled', closedAt: T1 }] }))
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      expect(asked).toHaveBeenCalledWith('p1', { needsResume: true, transactionId: 'tx-1' })
    })

    it('the other panes are still answered, and the held one is not asked into a stop', async () => {
      emit('quota_failover.prepare', prepare)
      await flush()
      expect(sentOf('quota_failover.ack')).toEqual([
        { transaction_id: 'tx-1', pane_id: 'p1', ready: false, reason: 'permission-pending' },
        { transaction_id: 'tx-1', pane_id: 'p2', ready: true, idle: 'turn-boundary', resume: { session_id: 's-p2', resumable: true } },
      ])
      // 3a: while it waits nothing is sent for it, nothing restarts it, and
      // nothing answers its prompt.
      emit('quota_failover.changed', state({ transactions: [held(committed)] }))
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS * 10)
      expect(sentOf('quota_failover.ack')).toHaveLength(2)
      expect(hooks.restartPane).not.toHaveBeenCalled()
      expect(sent.every((s) => s.type.startsWith('quota_failover.'))).toBe(true)
    })

    it('answered after the switch, it says so once with its session and stops being watched', async () => {
      emit('quota_failover.prepare', prepare)
      await flush()
      emit('quota_failover.changed', state({ transactions: [held(committed)] }))
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      // The prompt is answered; the turn runs: still nothing to say.
      readiness.set('p1', { ready: false, reason: 'busy' })
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      expect(sentOf('quota_failover.ack')).toHaveLength(2)
      responder = (type) => (type === 'quota_failover.ack'
        ? { transaction: held(committed, { follow: 'moved', followTransactionId: 'tx-f' }) }
        : { candidates: [] })
      readiness.set('p1', { ready: true, sessionId: 's-p1', resumable: true })
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      expect(sentOf('quota_failover.ack')[2]).toEqual(
        { transaction_id: 'tx-1', pane_id: 'p1', ready: true, idle: 'turn-boundary', resume: { session_id: 's-p1', resumable: true } })
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS * 5)
      expect(sentOf('quota_failover.ack')).toHaveLength(3)
    })

    it('watches a pane the backend held on its own, and answers once it is free', async () => {
      readiness.set('p1', { ready: false, reason: 'busy' })
      emit('quota_failover.changed', state({ transactions: [held(committed)] }))
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      expect(sentOf('quota_failover.ack')).toEqual([])
      readiness.set('p1', { ready: true, sessionId: 's-p1', resumable: true })
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      expect(sentOf('quota_failover.ack')[0]).toMatchObject({ transaction_id: 'tx-1', pane_id: 'p1', ready: true })
    })

    it.each(['at once', 'after its turn', 'after a reconnect'])('a pane whose window had not answered is followed when it answers %s', async (when) => {
      const late = held({ ...committed, closedAt: T1 }, { ackReason: 'no-answer' })
      const st = state({ epochs: { claude: 8 }, recentTransactions: [late] })
      responder = (type) => {
        if (type === 'quota_failover.get_state') return st
        if (type === 'quota_failover.ack') return { transaction: held({ ...committed, closedAt: T1 }, { follow: 'moved', followTransactionId: 'tx-f' }) }
        if (type === 'quota_failover.settle') return { transaction: transaction({ id: 'tx-f' }) }
        return { candidates: [] }
      }
      readiness.set('p1', when === 'after its turn' ? { ready: false, reason: 'busy' } : { ready: true, sessionId: 's-p1', resumable: true })
      if (when === 'after a reconnect') await reconnect()
      else emit('quota_failover.changed', st)
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      if (when === 'after its turn') {
        expect(sentOf('quota_failover.ack')).toEqual([])
        readiness.set('p1', { ready: true, sessionId: 's-p1', resumable: true })
        await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      }
      expect(sentOf('quota_failover.ack')).toEqual([
        { transaction_id: 'tx-1', pane_id: 'p1', ready: true, idle: 'turn-boundary', resume: { session_id: 's-p1', resumable: true } },
      ])
      emit('quota_failover.commit', commitTo('tx-f', { followsTransactionId: 'tx-1' }))
      await flush()
      expect(hooks.restartPane).toHaveBeenCalledTimes(1)
      expect(sentOf('quota_failover.settle')).toEqual([
        { transaction_id: 'tx-f', pane_id: 'p1', outcome: 'resumed', new_pane_id: 'p1-new', term_id: 't1-new', session_id: 's-p1' },
      ])
    })

    it('answered before the switch went through, it joins it', async () => {
      emit('quota_failover.prepare', prepare)
      await flush()
      responder = (type) => (type === 'quota_failover.ack'
        ? { transaction: transaction({ automatic: true, deferredPanes: [] }) }
        : { candidates: [] })
      readiness.set('p1', { ready: true, sessionId: 's-p1', resumable: true })
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      expect(sentOf('quota_failover.ack')[2]).toMatchObject({ pane_id: 'p1', ready: true })
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS * 5)
      expect(sentOf('quota_failover.ack')).toHaveLength(3)
    })

    it('stops watching once the backend lets it go (it stayed, or the wait expired)', async () => {
      emit('quota_failover.prepare', prepare)
      await flush()
      emit('quota_failover.changed', state({ transactions: [held(committed, { follow: 'stayed' })] }))
      readiness.set('p1', { ready: true, sessionId: 's-p1', resumable: true })
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS * 5)
      expect(sentOf('quota_failover.ack')).toHaveLength(2)
    })

    it('after a reload, a held pane the backend still waits for is watched again', async () => {
      responder = (type) => {
        if (type === 'quota_failover.get_state') return state({ epochs: { claude: 8 }, recentTransactions: [held({ ...committed, closedAt: T1 })] })
        if (type === 'quota_failover.ack') return { transaction: held({ ...committed, closedAt: T1 }, { follow: 'moved', followTransactionId: 'tx-f' }) }
        return { candidates: [] }
      }
      await reconnect()
      readiness.set('p1', { ready: true, sessionId: 's-p1', resumable: true })
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      expect(sentOf('quota_failover.ack')).toEqual([
        { transaction_id: 'tx-1', pane_id: 'p1', ready: true, idle: 'turn-boundary', resume: { session_id: 's-p1', resumable: true } },
      ])
    })

    it('a pane behind on its copied session stays held without an answer, and says so once it caught up', async () => {
      responder = (type) => {
        if (type === 'quota_failover.get_state') return state({ epochs: { claude: 8 }, recentTransactions: [held({ ...committed, closedAt: T1 })] })
        if (type === 'quota_failover.ack') return { transaction: held({ ...committed, closedAt: T1 }, { follow: 'moved', followTransactionId: 'tx-f' }) }
        return { candidates: [] }
      }
      readiness.set('p1', { ready: false, reason: 'session-drifted' })
      await reconnect()
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS * 3)
      expect(sentOf('quota_failover.ack')).toEqual([])
      readiness.set('p1', { ready: true, sessionId: 'the-copy', resumable: true })
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      expect(sentOf('quota_failover.ack')).toEqual([
        { transaction_id: 'tx-1', pane_id: 'p1', ready: true, idle: 'turn-boundary', resume: { session_id: 'the-copy', resumable: true } },
      ])
    })

    it.each(['no-session', 'not-resumable', 'refused', 'input-pending'] as const)('a pane left behind for %s does not say so again, and follows once it can', async (reason) => {
      const left = { ackReason: reason }
      responder = (type) => {
        if (type === 'quota_failover.get_state') return state({ epochs: { claude: 8 }, recentTransactions: [held({ ...committed, closedAt: T1 }, left)] })
        if (type === 'quota_failover.ack') return { transaction: held({ ...committed, closedAt: T1 }, { ...left, follow: 'moved', followTransactionId: 'tx-f' }) }
        return { candidates: [] }
      }
      readiness.set('p1', { ready: false, reason })
      await reconnect()
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS * 3)
      expect(sentOf('quota_failover.ack')).toEqual([])
      readiness.set('p1', { ready: true, sessionId: 's-p1', resumable: true })
      await vi.advanceTimersByTimeAsync(PREPARE_RECHECK_MS)
      expect(sentOf('quota_failover.ack')).toMatchObject([{ pane_id: 'p1', ready: true }])
    })

    it('the follow-up commit restarts only that pane and settles under the follow-up (3b: onto the account named there)', async () => {
      const ev: CommitEvent = {
        transactionId: 'tx-f', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-c',
        epoch: 9, switchMode: 'restart', restartStrategy: 'resume', state: 'committed', needsLogin: false, needsLoginReason: null,
        panes: [{ paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a' }], followsTransactionId: 'tx-1',
      }
      emit('quota_failover.commit', ev)
      await flush()
      expect(hooks.restartPane).toHaveBeenCalledTimes(1)
      expect(hooks.restartPane.mock.calls[0][1]).toMatchObject({ toSlotId: 'slot-c', followsTransactionId: 'tx-1' })
      expect(sentOf('quota_failover.settle')).toEqual([
        { transaction_id: 'tx-f', pane_id: 'p1', outcome: 'resumed', new_pane_id: 'p1-new', term_id: 't1-new', session_id: 's-p1' },
      ])
    })

    it('3c: a follow-up whose restart failed offers the retry, and the retry restarts only that pane', async () => {
      const main = transaction({ ...committed, automatic: true, closedAt: T1, panes: [{ ...transaction().panes[1], ack: 'ready', settle: 'resumed' }],
        deferredPanes: [{ ...heldPane, follow: 'moved', followTransactionId: 'tx-f' }] })
      const follow = transaction({ id: 'tx-f', state: 'partial', reason: 'resume-failed', swapped: true, epochAfter: 8, committedAt: T1,
        followsTransactionId: 'tx-1', panes: [{ ...transaction().panes[0], ack: 'ready', settle: 'failed', settleReason: 'missing-session' }] })
      const inc = incident({ state: 'notify-stopped', reason: 'resume-failed', closedAt: T1, transactionIds: ['tx-1', 'tx-f'] })
      const n = noticeFromIncident(inc, [main, { ...follow, createdAt: T1 }], null, labels)
      expect(n.status).toBe('partial')
      expect(n.retryResume).toBe(true)
      emit('quota_failover.changed', state({ epochs: { claude: 8 }, recentIncidents: [inc], recentTransactions: [main], transactions: [{ ...follow, createdAt: T1 }] }))
      await flush()
      await api.actOn({ kind: 'quota-retry-resume', incidentId: 'inc-1', agentKey: 'claude', epoch: 8 })
      expect(hooks.restartPane).toHaveBeenCalledTimes(1)
      expect(hooks.restartPane.mock.calls[0][0]).toMatchObject({ paneId: 'p1' })
      expect(sentOf('quota_failover.settle')).toEqual([
        { transaction_id: 'tx-f', pane_id: 'p1', outcome: 'resumed', new_pane_id: 'p1-new', term_id: 't1-new', session_id: 's-p1' },
      ])
    })
  })

  it('commit with resume restarts each owned pane exactly once, settles with the new PTY, and sends no prompt', async () => {
    const ev: CommitEvent = {
      transactionId: 'tx-1', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
      epoch: 8, switchMode: 'restart', restartStrategy: 'resume', state: 'committed', needsLogin: false, needsLoginReason: null,
      panes: [
        { paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a' },
        { paneId: 'p9', termId: 't9', agentKey: 'claude', workspacePath: '/ws/z' },
      ],
    }
    emit('quota_failover.commit', ev)
    await flush()
    expect(hooks.onSwitchCommitted).toHaveBeenCalledWith({ ...ev, panes: [ev.panes[0]] })
    expect(hooks.restartPane).toHaveBeenCalledTimes(1)
    expect(hooks.restartPane.mock.calls[0][0]).toMatchObject({ paneId: 'p1' })
    expect(sentOf('quota_failover.settle')).toEqual([
      { transaction_id: 'tx-1', pane_id: 'p1', outcome: 'resumed', new_pane_id: 'p1-new', term_id: 't1-new', session_id: 's-p1' },
    ])
    // The same commit replayed (a second window relays it, a reconnect
    // re-reads it): no second restart, no second settle.
    emit('quota_failover.commit', ev)
    await flush()
    expect(hooks.restartPane).toHaveBeenCalledTimes(1)
    expect(sentOf('quota_failover.settle')).toHaveLength(1)
    // Nothing else was sent into the pane by the switch itself.
    expect(sent.every((s) => s.type.startsWith('quota_failover.'))).toBe(true)
  })

  // The user's own switch restarts the same panes and may reach one first
  // (12-28: every pane back, the run closed as unconfirmed two minutes later).
  it('a pane the user\'s own switch replaced before its turn settles with the pane put in its place', async () => {
    const ev: CommitEvent = {
      transactionId: 'tx-1', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
      epoch: 8, switchMode: 'restart', restartStrategy: 'resume', state: 'committed', needsLogin: false, needsLoginReason: null,
      panes: [
        { paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a' },
        { paneId: 'p2', termId: 't2', agentKey: 'claude', workspacePath: '/ws/a' },
      ],
    }
    owned.delete('p1'); owned.add('p1-user')
    termIds.delete('p1'); termIds.set('p1-user', 't-user')
    sessionIds.delete('p1'); sessionIds.set('p1-user', 's-p1')
    hooks.paneSuccessor = (id) => (id === 'p1' ? 'p1-user' : undefined)
    emit('quota_failover.commit', ev)
    await flush()
    expect(hooks.restartPane).toHaveBeenCalledTimes(1)
    expect(hooks.restartPane.mock.calls[0][0]).toMatchObject({ paneId: 'p2' })
    expect(sentOf('quota_failover.settle')).toEqual([
      { transaction_id: 'tx-1', pane_id: 'p1', outcome: 'resumed', new_pane_id: 'p1-user', term_id: 't-user', session_id: 's-p1' },
      { transaction_id: 'tx-1', pane_id: 'p2', outcome: 'resumed', new_pane_id: 'p2-new', term_id: 't2-new', session_id: 's-p2' },
    ])
    // Its next turn is the evidence the run waits for.
    emit('quota_failover.changed', state({ transactions: [transaction({ id: 'tx-1', state: 'committed', swapped: true, epochAfter: 8, committedAt: T1 })] }))
    sent.length = 0
    api.noteTurnComplete('p1-user', 't-user', Date.parse(T1) + 5000)
    expect(sentOf('quota_failover.settle')).toEqual([expect.objectContaining({ pane_id: 'p1', outcome: 'turn-complete', term_id: 't-user' })])
  })

  // Up to the pane being reported, it was said as restarted elsewhere and the run went on.
  it.each([
    ['one opened before the switch was recorded: said as restarted elsewhere, once', { reason: 'started-before-commit' }, ['resumed', 'failed'], []],
    ['anything else (another account, a conversation not known yet): it stays refused, asked about again', undefined, ['resumed'], ['resumed']],
  ] as const)('the pane the user\'s own switch put there, refused as %s', async (_what, details, outcomes, later) => {
    owned.delete('p1'); owned.add('p1-user')
    termIds.delete('p1'); termIds.set('p1-user', 't-user')
    sessionIds.delete('p1'); sessionIds.set('p1-user', 's-p1')
    hooks.paneSuccessor = (id) => (id === 'p1' ? 'p1-user' : undefined)
    responder = (type, payload) => type === 'quota_failover.settle' && payload.outcome === 'resumed'
      ? { error: { code: 'BAD_RESTART_PROOF', message: 'refused', details } } : { transaction: transaction() }
    emit('quota_failover.commit', {
      transactionId: 'tx-1', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
      epoch: 8, switchMode: 'restart', restartStrategy: 'resume', state: 'committed', needsLogin: false, needsLoginReason: null,
      panes: [{ paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a' }],
    } satisfies CommitEvent)
    await flush()
    expect(hooks.restartPane).not.toHaveBeenCalled()
    expect(sentOf('quota_failover.settle').map((s) => s.outcome)).toEqual(outcomes)
    if (details) expect(sentOf('quota_failover.settle')[1]).toEqual({ transaction_id: 'tx-1', pane_id: 'p1', outcome: 'failed', reason: 'restarted-elsewhere' })
    // Nothing is sent over and over: only the pane's conversation being named asks again.
    sent.length = 0
    emit('session.detected', { pane_id: 'p1-user' })
    await flush()
    expect(sentOf('quota_failover.settle').map((s) => s.outcome)).toEqual(later)
  })

  it('a switch that opens new conversations does not take the pane the user\'s own switch put there for its own', async () => {
    owned.delete('p1'); owned.add('p1-user')
    termIds.delete('p1'); termIds.set('p1-user', 't-user')
    hooks.paneSuccessor = (id) => (id === 'p1' ? 'p1-user' : undefined)
    emit('quota_failover.commit', {
      transactionId: 'tx-1', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
      epoch: 8, switchMode: 'restart', restartStrategy: 'new-conversation', state: 'committed', needsLogin: false, needsLoginReason: null,
      panes: [{ paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a' }],
    } satisfies CommitEvent)
    await flush()
    expect(hooks.openNewConversation).not.toHaveBeenCalled()
    expect(sentOf('quota_failover.settle')).toEqual([])
  })

  it('a pane that is gone with nothing in its place is passed over as before', async () => {
    owned.delete('p1')
    hooks.paneSuccessor = () => undefined
    emit('quota_failover.commit', {
      transactionId: 'tx-1', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
      epoch: 8, switchMode: 'restart', restartStrategy: 'resume', state: 'committed', needsLogin: false, needsLoginReason: null,
      panes: [{ paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a' }],
    } satisfies CommitEvent)
    await flush()
    expect(hooks.restartPane).not.toHaveBeenCalled()
    expect(sentOf('quota_failover.settle')).toEqual([])
  })

  it('a hot commit restarts nothing; a failed restart settles as failed', async () => {
    emit('quota_failover.commit', {
      transactionId: 'tx-h', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
      epoch: 8, switchMode: 'hot', restartStrategy: 'none', state: 'committed', needsLogin: false, needsLoginReason: null,
      panes: [{ paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a' }],
    } satisfies CommitEvent)
    await flush()
    expect(hooks.restartPane).not.toHaveBeenCalled()
    expect(sentOf('quota_failover.settle')).toEqual([])

    hooks.restartPane.mockResolvedValueOnce({ outcome: 'failed', reason: 'missing-session' })
    emit('quota_failover.commit', {
      transactionId: 'tx-r', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
      epoch: 8, switchMode: 'restart', restartStrategy: 'resume', state: 'committed', needsLogin: false, needsLoginReason: null,
      panes: [{ paneId: 'p2', termId: 't2', agentKey: 'claude', workspacePath: '/ws/a' }],
    } satisfies CommitEvent)
    await flush()
    expect(sentOf('quota_failover.settle')).toEqual([{ transaction_id: 'tx-r', pane_id: 'p2', outcome: 'failed', reason: 'missing-session' }])
  })

  it('commitStands: only while the switch is open and no other one came after it; null when the backend cannot say', async () => {
    const ev = { transactionId: 'tx-1', agentKey: 'claude', epoch: 8 } as CommitEvent
    const open = transaction({ state: 'committed', swapped: true, epochAfter: 8 })
    let answer: unknown = state({ epochs: { claude: 8 }, transactions: [open] })
    responder = (type) => (type === 'quota_failover.get_state' ? answer : {})
    expect(await api.commitStands(ev)).toBe(true)
    answer = state({ epochs: { claude: 8 }, transactions: [], recentTransactions: [{ ...open, closedAt: T1 }] })
    expect(await api.commitStands(ev)).toBe(false)
    answer = state({ epochs: { claude: 9 }, transactions: [open] })
    expect(await api.commitStands(ev)).toBe(false)
    answer = { error: { code: 'ERROR', message: 'offline' } }
    expect(await api.commitStands(ev)).toBeNull()
    // Asking restarts nothing.
    expect(hooks.restartPane).not.toHaveBeenCalled()
  })

  it('new-conversation keeps the old pane and opens a fresh one, settled as such', async () => {
    emit('quota_failover.commit', {
      transactionId: 'tx-n', incidentId: 'inc-1', agentKey: 'aider', authScope: 'aider', fromSlotId: 'slot-a', toSlotId: 'slot-b',
      epoch: 8, switchMode: 'manual', restartStrategy: 'new-conversation', state: 'committed', needsLogin: false, needsLoginReason: null,
      panes: [{ paneId: 'p1', termId: 't1', agentKey: 'aider', workspacePath: '/ws/a' }],
    } satisfies CommitEvent)
    await flush()
    expect(hooks.restartPane).not.toHaveBeenCalled()
    expect(hooks.openNewConversation).toHaveBeenCalledTimes(1)
    expect(sentOf('quota_failover.settle')).toEqual([{ transaction_id: 'tx-n', pane_id: 'p1', outcome: 'new-conversation', new_pane_id: 'p1-fresh', term_id: 't1-fresh', session_id: '' }])
  })

  it('a turn completed by the restarted pane settles as turn-complete under the listed pane id', async () => {
    emit('quota_failover.commit', {
      transactionId: 'tx-1', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'slot-a', toSlotId: 'slot-b',
      epoch: 8, switchMode: 'restart', restartStrategy: 'resume', state: 'committed', needsLogin: false, needsLoginReason: null,
      panes: [{ paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a' }],
    } satisfies CommitEvent)
    await flush()
    emit('quota_failover.changed', state({ transactions: [transaction({ id: 'tx-1', state: 'committed', swapped: true, epochAfter: 8, committedAt: T1 })] }))
    sent.length = 0
    const startedAt = Date.parse(T1) + 5000
    api.noteTurnComplete('p1-new', 't1-new', startedAt)
    expect(sentOf('quota_failover.settle')).toEqual([
      { transaction_id: 'tx-1', pane_id: 'p1', outcome: 'turn-complete', term_id: 't1-new', turn_started_at: new Date(startedAt).toISOString() },
    ])
    // A pane no transaction lists says nothing.
    sent.length = 0
    api.noteTurnComplete('p7', 't7', startedAt)
    expect(sentOf('quota_failover.settle')).toEqual([])
  })

  it('a hot-switched pane reports its turn with the turn start, and only while the transaction is unsettled', async () => {
    emit('quota_failover.changed', state({ transactions: [transaction({ id: 'tx-h', switchMode: 'hot', restartStrategy: 'none', state: 'committed', swapped: true, epochAfter: 8, committedAt: T1 })] }))
    sent.length = 0
    api.noteTurnComplete('p1', 't1', Date.parse(T1) + 1000)
    expect(sentOf('quota_failover.settle')).toEqual([
      { transaction_id: 'tx-h', pane_id: 'p1', outcome: 'turn-complete', term_id: 't1', turn_started_at: new Date(Date.parse(T1) + 1000).toISOString() },
    ])
    emit('quota_failover.changed', state({ recentTransactions: [transaction({ id: 'tx-h', switchMode: 'hot', restartStrategy: 'none', state: 'committed', swapped: true, epochAfter: 8, committedAt: T1, closedAt: T1 })] }))
    sent.length = 0
    api.noteTurnComplete('p1', 't1', Date.parse(T1) + 2000)
    expect(sentOf('quota_failover.settle')).toEqual([])
  })

  it('on reconnect, a different PTY on the expected session is not restart proof', async () => {
    termIds.set('p1', 't1-after')
    responder = (type) => {
      if (type === 'quota_failover.get_state') {
        return state({ transactions: [transaction({ state: 'committed', swapped: true, epochAfter: 8, committedAt: T1, panes: [
          { paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a', ack: 'ready', ackReason: null, settle: null, settleReason: null, sessionId: 's-p1' },
        ] })] })
      }
      return { transaction: transaction() }
    }
    await reconnect()
    expect(hooks.restartPane).not.toHaveBeenCalled()
    expect(sentOf('quota_failover.settle')).toEqual([])
    termIds.set('p1', 't1')
  })

  it('on reconnect, a different PTY/session cannot be claimed as our new conversation', async () => {
    termIds.set('p1', 't1-after')
    sessionIds.set('p1', 's-other')
    responder = (type) => {
      if (type === 'quota_failover.get_state') {
        return state({ transactions: [transaction({ state: 'committed', swapped: true, epochAfter: 8, committedAt: T1, panes: [
          { paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a', ack: 'ready', ackReason: null, settle: null, settleReason: null, sessionId: 's-p1' },
        ] })] })
      }
      return { transaction: transaction() }
    }
    await reconnect()
    expect(hooks.restartPane).not.toHaveBeenCalled()
    expect(sentOf('quota_failover.settle')).toEqual([])
    termIds.set('p1', 't1')
    sessionIds.set('p1', 's-p1')
  })

  it('installs a missed hot commit gate when restore realizes the pane after state arrived', async () => {
    const visible = ref(false)
    api.__resetQuotaFailoverForTest()
    hooks.ownsPane = (id) => visible.value && id === 'p1'
    responder = () => state({ transactions: [transaction({ state: 'committed', swapped: true, epochAfter: 8, switchMode: 'hot', restartStrategy: 'none' })] })
    api.initQuotaFailover(backend as never, hooks)
    await flush(); await nextTick()
    expect(hooks.onSwitchCommitted).not.toHaveBeenCalled()
    visible.value = true
    await nextTick(); await flush()
    expect(hooks.onSwitchCommitted).toHaveBeenCalledTimes(1)
    expect(hooks.onSwitchCommitted).toHaveBeenCalledWith(expect.objectContaining({ panes: [expect.objectContaining({ paneId: 'p1' })] }))
    expect(hooks.restartPane).not.toHaveBeenCalled()
  })

  it('replays a missed hot commit gate once, before validated ready releases it', async () => {
    const tx = transaction({ state: 'committed', swapped: true, epochAfter: 8, switchMode: 'hot', restartStrategy: 'none', hotSwitchedPanes: [{ paneId: 'p1', termId: 't1', profileId: 'slot-b' }] })
    const ready = incident({ state: 'ready', transactionIds: [tx.id] })
    responder = () => state({ transactions: [tx], incidents: [ready] })
    await reconnect()
    expect(hooks.onSwitchCommitted).toHaveBeenCalledTimes(1)
    expect(hooks.onSwitchCommitted).toHaveBeenCalledWith(expect.objectContaining({ hotSwitchedPanes: tx.hotSwitchedPanes }))
    expect(hooks.onIncidentReady).toHaveBeenCalledWith(ready)
    expect(hooks.onSwitchCommitted.mock.invocationCallOrder[0]).toBeLessThan(hooks.onIncidentReady.mock.invocationCallOrder[0])
    await reconnect()
    emit('quota_failover.commit', hooks.onSwitchCommitted.mock.calls[0][0])
    expect(hooks.onSwitchCommitted).toHaveBeenCalledTimes(1)
    expect(hooks.restartPane).not.toHaveBeenCalled()
  })

  it.each(['disconnected', 'BAD_RESTART_PROOF', 'session-detected'])('retains a completed replacement after %s and retries proof without rebuilding', async (failure) => {
    const tx = transaction({ state: 'committed', swapped: true, epochAfter: 8, panes: [transaction().panes[0]] })
    const ev: CommitEvent = {
      transactionId: tx.id, incidentId: tx.incidentId, agentKey: tx.agentKey, authScope: tx.authScope,
      fromSlotId: tx.fromSlotId, toSlotId: tx.toSlotId, epoch: 8, switchMode: 'restart', restartStrategy: 'resume',
      state: 'committed', needsLogin: false, needsLoginReason: null, panes: tx.panes,
    }
    let accepted = false
    responder = (type) => type === 'quota_failover.get_state' ? state({ transactions: [tx] })
      : type === 'quota_failover.settle' && !accepted ? { error: { code: 'BAD_RESTART_PROOF', message: 'session pending' } } : { transaction: tx }
    hooks.restartPane.mockImplementationOnce(async () => {
      owned.delete('p1'); owned.add('p1-new'); termIds.set('p1-new', 't1-new'); sessionIds.set('p1-new', 's-p1')
      if (failure === 'disconnected') status.value = 'disconnected'
      return { outcome: 'resumed', paneId: 'p1-new', termId: 't1-new', sessionId: 's-p1' }
    })
    emit('quota_failover.changed', state({ transactions: [tx] }))
    emit('quota_failover.commit', ev)
    await flush()
    accepted = true
    if (failure === 'disconnected') await reconnect()
    else if (failure === 'session-detected') { emit('session.detected', { pane_id: 'p1-new', session_id: 's-p1' }); await flush() }
    else await api.noteTurnComplete('p1-new', 't1-new', Date.parse(T1) + 1000)
    expect(hooks.restartPane).toHaveBeenCalledTimes(1)
    expect(sentOf('quota_failover.settle')).toContainEqual({ transaction_id: tx.id, pane_id: 'p1', outcome: 'resumed', new_pane_id: 'p1-new', term_id: 't1-new', session_id: 's-p1' })
    sent.length = 0
    await api.noteTurnComplete('p1-new', 't1-new', Date.parse(T1) + 2000)
    expect(sentOf('quota_failover.settle')).toEqual([expect.objectContaining({ pane_id: 'p1', outcome: 'turn-complete', term_id: 't1-new' })])
    await api.noteTurnComplete('p1-new', 'unrelated-term', Date.parse(T1) + 2000)
    expect(sentOf('quota_failover.settle')).toHaveLength(1)
  })

  it('restores a backend-validated new pane mapping after renderer state loss', async () => {
    owned.delete('p1'); owned.add('replacement')
    termIds.set('replacement', 'new-term'); sessionIds.set('replacement', 'new-session')
    const tx = transaction({ state: 'committed', swapped: true, epochAfter: 8, panes: [{
      ...transaction().panes[0], sessionId: 'expected-session', settle: 'resumed',
      newPaneId: 'replacement', newTermId: 'new-term', newSessionId: 'new-session',
    }] })
    responder = () => state({ transactions: [tx] })
    await reconnect()
    expect(hooks.restartPane).not.toHaveBeenCalled()
    expect(hooks.onSwitchCommitted).toHaveBeenCalledWith(expect.objectContaining({ panes: [expect.objectContaining({ paneId: 'replacement' })] }))
    await api.noteTurnComplete('replacement', 'new-term', Date.parse(T1) + 1000)
    expect(sentOf('quota_failover.settle')).toEqual([expect.objectContaining({ pane_id: 'p1', outcome: 'turn-complete', term_id: 'new-term' })])
    await reconnect()
    expect(hooks.onSwitchCommitted).toHaveBeenCalledTimes(1)
  })

  it('after a reload, reports the conversation the pane went on in, not the prepared one', async () => {
    owned.delete('p1'); owned.add('replacement'); termIds.set('replacement', 'new-term')
    responder = () => state({ transactions: [transaction({ state: 'committed', swapped: true, epochAfter: 8, panes: [{
      ...transaction().panes[0], sessionId: 'prepared', newPaneId: 'replacement', newTermId: 'new-term', newSessionId: '',
    }] })] })
    sessionIds.set('replacement', 'went-on')
    await reconnect()
    expect(sentOf('quota_failover.settle')).toEqual([expect.objectContaining({ pane_id: 'p1', outcome: 'resumed', session_id: 'went-on' })])
  })

  it('does not accept backend mapping when the current replacement term disagrees', async () => {
    owned.delete('p1'); owned.add('replacement'); termIds.set('replacement', 'unrelated')
    responder = () => state({ transactions: [transaction({ state: 'committed', swapped: true, epochAfter: 8, panes: [{
      ...transaction().panes[0], settle: 'resumed', newPaneId: 'replacement', newTermId: 'proof-term', newSessionId: 'proof-session',
    }] })] })
    await reconnect()
    await api.noteTurnComplete('replacement', 'unrelated', Date.parse(T1) + 1000)
    expect(hooks.restartPane).not.toHaveBeenCalled()
    expect(hooks.onSwitchCommitted).not.toHaveBeenCalled()
    expect(sentOf('quota_failover.settle')).toEqual([])
  })

  it('on reconnect, a transaction still preparing gets our panes re-acked', async () => {
    responder = (type) => {
      if (type === 'quota_failover.get_state') return state({ transactions: [transaction({ state: 'waiting-safe' })] })
      return { transaction: transaction() }
    }
    await reconnect()
    expect(sentOf('quota_failover.ack').map((a) => a.pane_id)).toEqual(['p1', 'p2'])
  })

  it('a switch button sends the backend the ids and epoch it carries, automatic:false', async () => {
    emit('quota_failover.changed', state({ incidents: [incident()] }))
    await flush()
    await api.actOn({ kind: 'quota-switch', incidentId: 'inc-1', agentKey: 'claude', epoch: 7, slotId: 'slot-b', label: 'b', tier: 'fresh-headroom' })
    const [sw] = sentOf('quota_failover.switch')
    expect(sw).toMatchObject({ agent_key: 'claude', to_slot_id: 'slot-b', incident_id: 'inc-1', expected_current_slot_id: 'slot-a', expected_epoch: 7, automatic: false })
    expect(typeof sw.idempotency_key).toBe('string')
    expect(sw.force).toBeUndefined()
  })

  it('a switch button on an account that is not the one in use leaves the one in use, when that ran out too', async () => {
    emit('quota_failover.changed', state({ incidents: [incident()], currentSlots: { claude: 'slot-d' } }))
    await flush()
    await api.actOn({ kind: 'quota-switch', incidentId: 'inc-1', agentKey: 'claude', epoch: 7, slotId: 'slot-b', label: 'b', tier: 'fresh-headroom' })
    expect(sentOf('quota_failover.switch')).toEqual([expect.objectContaining({ expected_current_slot_id: 'slot-d', to_slot_id: 'slot-b' })])
    sent.length = 0
    emit('quota_failover.changed', state({ incidents: [incident()], currentSlots: {} }))
    await flush()
    await api.actOn({ kind: 'quota-switch', incidentId: 'inc-1', agentKey: 'claude', epoch: 7, slotId: 'slot-b', label: 'b', tier: 'fresh-headroom' })
    expect(sentOf('quota_failover.switch')).toEqual([expect.objectContaining({ expected_current_slot_id: incident().outgoingSlotId })])
  })

  it('a stale click withdraws the row buttons and reports the refusal; other refusals only report', async () => {
    emit('quota_failover.changed', state({ incidents: [incident()] }))
    await flush()
    responder = () => ({ error: { code: 'STALE_EPOCH', message: 'epoch moved', details: { epoch: 8 } } })
    await api.actOn({ kind: 'quota-switch', incidentId: 'inc-1', agentKey: 'claude', epoch: 7, slotId: 'slot-b', label: 'b', tier: 'fresh-headroom' })
    expect(hooks.onSwitchRefused).toHaveBeenCalledWith('STALE_EPOCH', 'epoch moved', { epoch: 8 })
    expect(useAnnouncements().items.value.find((i) => i.id === 'quota:inc-1')?.actions).toBeUndefined()

    responder = () => ({ error: { code: 'AUTO_BUDGET_EXHAUSTED', message: 'budget', details: { retryAfter: 600 } } })
    await api.actOn({ kind: 'quota-switch', incidentId: 'inc-1', agentKey: 'claude', epoch: 7, slotId: 'slot-b', label: 'b', tier: 'fresh-headroom' })
    expect(hooks.onSwitchRefused).toHaveBeenLastCalledWith('AUTO_BUDGET_EXHAUSTED', 'budget', { retryAfter: 600 })
  })

  it('a switch that needs a new conversation asks the user first, then confirms or cancels', async () => {
    const awaiting = transaction({ id: 'tx-c', state: 'awaiting-confirmation', confirmation: 'required', switchMode: 'manual', restartStrategy: 'new-conversation' })
    responder = (type) => (type === 'quota_failover.switch' ? { transaction: awaiting } : { transaction: { ...awaiting, confirmation: 'confirmed', state: 'preparing' } })
    await api.actOn({ kind: 'quota-switch', incidentId: 'inc-1', agentKey: 'claude', epoch: 7, slotId: 'slot-b', label: 'b', tier: 'unknown' })
    expect(hooks.confirmNewConversation).toHaveBeenCalledTimes(1)
    expect(sentOf('quota_failover.confirm')).toEqual([{ transaction_id: 'tx-c' }])

    hooks.confirmNewConversation.mockResolvedValueOnce(false)
    await api.actOn({ kind: 'quota-switch', incidentId: 'inc-1', agentKey: 'claude', epoch: 7, slotId: 'slot-b', label: 'b', tier: 'unknown' })
    // The dialog's "no" only cancels while the question is still open: once a
    // chat said yes, the backend refuses it instead of undoing the switch.
    expect(sentOf('quota_failover.cancel_confirmation')).toEqual([{ transaction_id: 'tx-c' }])
    expect(sentOf('quota_failover.cancel')).toEqual([])
  })

  it('a new-conversation question answered from a chat closes the dialog and sends nothing', async () => {
    const awaiting = transaction({ id: 'tx-c', state: 'awaiting-confirmation', confirmation: 'required', switchMode: 'manual', restartStrategy: 'new-conversation' })
    responder = (type) => (type === 'quota_failover.switch' ? { transaction: awaiting } : { transaction: awaiting })
    let answer: (ok: boolean) => void = () => undefined
    hooks.confirmNewConversation.mockImplementationOnce(() => new Promise<boolean>((resolve) => { answer = resolve }))
    const dismissed: string[] = []
    hooks.dismissNewConversation = (txId: string) => { dismissed.push(txId); answer(false) }
    const acting = api.actOn({ kind: 'quota-switch', incidentId: 'inc-1', agentKey: 'claude', epoch: 7, slotId: 'slot-b', label: 'b', tier: 'unknown' })
    await flush()
    expect(hooks.confirmNewConversation).toHaveBeenCalledTimes(1)
    // Still waiting: another state broadcast leaves the dialog alone.
    emit('quota_failover.changed', state({ transactions: [awaiting] }))
    expect(dismissed).toEqual([])
    // The chat's answer moved the switch on.
    emit('quota_failover.changed', state({ transactions: [{ ...awaiting, confirmation: 'confirmed', state: 'preparing' }] }))
    await acting
    expect(dismissed).toEqual(['tx-c'])
    expect(sentOf('quota_failover.confirm')).toEqual([])
    expect(sentOf('quota_failover.cancel')).toEqual([])
  })

  it('an accepted confirmation the backend then refuses is reported, not swallowed', async () => {
    const awaiting = transaction({ id: 'tx-c', state: 'awaiting-confirmation', confirmation: 'required', switchMode: 'manual', restartStrategy: 'new-conversation' })
    responder = (type) =>
      type === 'quota_failover.switch'
        ? { transaction: awaiting }
        : { error: { code: 'STALE_STATE', message: 'account moved', details: { currentSlotId: 'slot-c' } } }
    await api.actOn({ kind: 'quota-switch', incidentId: 'inc-1', agentKey: 'claude', epoch: 7, slotId: 'slot-b', label: 'b', tier: 'unknown' })
    expect(hooks.confirmNewConversation).toHaveBeenCalledTimes(1)
    expect(sentOf('quota_failover.confirm')).toEqual([{ transaction_id: 'tx-c' }])
    expect(hooks.onSwitchRefused).toHaveBeenCalledWith('STALE_STATE', 'account moved', { currentSlotId: 'slot-c' })
  })

  describe('unverifiable live drift on a manual switch', () => {
    const drift = (reason: 'live-drift' | 'live-drift-unverified', liveFingerprint: string | null = 'fp-1') =>
      transaction({ id: 'tx-d', state: 'cancelled', reason, swapped: false, liveIdentity: { email: null, signedIn: true }, liveFingerprint })
    const click = () => api.actOn({ kind: 'quota-switch', incidentId: 'inc-1', agentKey: 'claude', epoch: 7, slotId: 'slot-b', label: 'b', tier: 'fresh-headroom' })

    beforeEach(async () => {
      emit('quota_failover.changed', state({ incidents: [incident()] }))
      await flush()
    })

    it('asks the user, then resends the same switch with the assumption under a NEW request id', async () => {
      let calls = 0
      responder = (type) => {
        if (type !== 'quota_failover.switch') return {}
        calls += 1
        return calls === 1 ? { transaction: drift('live-drift-unverified') } : { transaction: transaction({ id: 'tx-ok', state: 'preparing' }) }
      }
      await click()
      const sent2 = sentOf('quota_failover.switch')
      expect(sent2).toHaveLength(2)
      expect(hooks.confirmLiveIsCurrent).toHaveBeenCalledWith('claude', 'slot-a', 'slot-b')
      // Same target / incident / expected state; only the assumption is added,
      // automatic stays false, and the key is fresh.
      expect(sent2[0].assume_live_is_current).toBeUndefined()
      expect(sent2[1]).toMatchObject({ agent_key: 'claude', to_slot_id: 'slot-b', incident_id: 'inc-1', expected_current_slot_id: 'slot-a', expected_epoch: 7, automatic: false, assume_live_is_current: true, live_fingerprint: 'fp-1' })
      expect(sent2[1].idempotency_key).not.toBe(sent2[0].idempotency_key)
      expect(hooks.onSwitchRefused).not.toHaveBeenCalled()
    })

    it('a decline sends nothing more', async () => {
      responder = (type) => (type === 'quota_failover.switch' ? { transaction: drift('live-drift-unverified') } : {})
      hooks.confirmLiveIsCurrent.mockResolvedValueOnce(false)
      await click()
      expect(sentOf('quota_failover.switch')).toHaveLength(1)
      // The cancelled transaction is on record for the row to explain itself.
      expect(useAnnouncements().items.value.find((i) => i.id === 'quota:inc-1')?.quota?.reason).toBe('live-drift-unverified')
    })

    it('a cancelled drift without a fingerprint is not resent — no proof to hand back, the user is not asked', async () => {
      responder = (type) => (type === 'quota_failover.switch' ? { transaction: drift('live-drift-unverified', null) } : {})
      await click()
      expect(hooks.confirmLiveIsCurrent).not.toHaveBeenCalled()
      expect(sentOf('quota_failover.switch')).toHaveLength(1)
    })

    it('the fingerprint sent back is the one the refusal reported, not one read after the dialog', async () => {
      let calls = 0
      responder = (type) => {
        if (type !== 'quota_failover.switch') return {}
        calls += 1
        return calls === 1 ? { transaction: drift('live-drift-unverified', 'fp-first') } : { transaction: transaction({ id: 'tx-ok', state: 'preparing' }) }
      }
      // A newer state arrives while the dialog is open; it must not change
      // what the resend vouches for.
      hooks.confirmLiveIsCurrent.mockImplementationOnce(async () => {
        emit('quota_failover.changed', state({ epochs: { claude: 7 }, incidents: [incident()], recentTransactions: [drift('live-drift-unverified', 'fp-later')] }))
        return true
      })
      await click()
      expect(sentOf('quota_failover.switch')[1]).toMatchObject({ live_fingerprint: 'fp-first', expected_current_slot_id: 'slot-a', expected_epoch: 7 })
    })

    it('a verified drift (the live credential IS another account) is never assumed away', async () => {
      responder = (type) => (type === 'quota_failover.switch' ? { transaction: drift('live-drift') } : {})
      await click()
      expect(hooks.confirmLiveIsCurrent).not.toHaveBeenCalled()
      expect(sentOf('quota_failover.switch')).toHaveLength(1)
    })

    it('a stale state after the confirmation is refused by the backend and reported, not forced', async () => {
      let calls = 0
      responder = (type) => {
        if (type !== 'quota_failover.switch') return {}
        calls += 1
        return calls === 1
          ? { transaction: drift('live-drift-unverified') }
          : { error: { code: 'STALE_EPOCH', message: 'epoch moved', details: { epoch: 8 } } }
      }
      await click()
      expect(sentOf('quota_failover.switch')).toHaveLength(2)
      expect(hooks.onSwitchRefused).toHaveBeenCalledWith('STALE_EPOCH', 'epoch moved', { epoch: 8 })
      expect(useAnnouncements().items.value.find((i) => i.id === 'quota:inc-1')?.actions).toBeUndefined()
      expect(sent.some((s) => 'force' in s.payload)).toBe(false)
    })
  })

  it('a ready incident the backend closed stays in the feed with a valid switch-back', async () => {
    const closed = incident({ state: 'ready', reason: 'quota-confirmed', closedAt: T1, updatedAt: T1 })
    const done = transaction({ state: 'committed', swapped: true, epochAfter: 8, committedAt: T1, closedAt: T1 })
    emit('quota_failover.changed', state({ incidents: [incident()], transactions: [transaction()] }))
    await flush()
    emit('quota_failover.changed', state({ recentIncidents: [closed], recentTransactions: [done] }))
    await flush()
    const row = useAnnouncements().items.value.find((i) => i.id === 'quota:inc-1')
    expect(row?.quota?.status).toBe('ready')
    expect(row?.actions).toEqual([
      { kind: 'quota-switch-back', incidentId: 'inc-1', agentKey: 'claude', epoch: 8, slotId: 'slot-a', label: 'slot-a@example.com' },
    ])
    expect(hooks.onIncidentReady).toHaveBeenCalledTimes(1)
    // A later state that no longer lists it does not remove the row.
    emit('quota_failover.changed', state())
    await flush()
    expect(useAnnouncements().items.value.some((i) => i.id === 'quota:inc-1')).toBe(true)
    expect(hooks.onIncidentReady).toHaveBeenCalledTimes(1)

    sent.length = 0
    await api.actOn(row!.actions![0] as never)
    expect(sentOf('quota_failover.switch')[0]).toMatchObject({ to_slot_id: 'slot-a', expected_current_slot_id: 'slot-b', expected_epoch: 8, incident_id: 'inc-1', automatic: false })
  })

  it('a run that found no account and then switched keeps one row, which says it switched', async () => {
    const row = () => {
      const rows = useAnnouncements().items.value.filter((i) => i.kind === 'quota')
      expect(rows).toHaveLength(1)
      return rows[0]!
    }
    emit('quota_failover.changed', state({ incidents: [incident({ state: 'notify-stopped', reason: 'no-candidate' })] }))
    await flush()
    const noAccount = row().note
    expect(noAccount).toBeTruthy()

    const swapped = transaction({ automatic: true, state: 'committed', swapped: true, epochAfter: 8, committedAt: T1 })
    emit('quota_failover.changed', state({ incidents: [incident({ state: 'settling', reason: null, updatedAt: T1 })], transactions: [swapped] }))
    await flush()
    expect(row().quota?.status).toBe('settling')
    expect(row().note ?? '').not.toContain(noAccount)

    emit('quota_failover.changed', state({
      recentIncidents: [incident({ state: 'ready', reason: 'quota-confirmed', closedAt: T1, updatedAt: T1 })],
      recentTransactions: [{ ...swapped, closedAt: T1 }],
    }))
    await flush()
    expect(row().quota?.status).toBe('ready')
    expect(row().note ?? '').not.toContain(noAccount)
  })

  it('an old retry button restarts nothing once the epoch moved on (manual switch since)', async () => {
    const partial = transaction({ state: 'partial', swapped: true, epochAfter: 8, committedAt: T1, panes: [
      { paneId: 'p2', termId: 't2', agentKey: 'claude', workspacePath: '/ws/a', ack: 'ready', ackReason: null, settle: 'failed', settleReason: 'missing-session' },
    ] })
    emit('quota_failover.changed', state({ epochs: { claude: 9 }, incidents: [incident({ state: 'notify-stopped', reason: 'resume-failed' })], transactions: [partial] }))
    await flush()
    await api.actOn({ kind: 'quota-retry-resume', incidentId: 'inc-1', agentKey: 'claude', epoch: 8 })
    expect(hooks.restartPane).not.toHaveBeenCalled()
    expect(sentOf('quota_failover.settle')).toEqual([])
    expect(hooks.onSwitchRefused).toHaveBeenCalledWith('STALE_EPOCH', expect.any(String), { epoch: 9 })
    expect(useAnnouncements().items.value.find((i) => i.id === 'quota:inc-1')?.actions).toBeUndefined()
    // A transaction the backend has closed is not retried either.
    emit('quota_failover.changed', state({ epochs: { claude: 8 }, recentIncidents: [incident({ state: 'notify-stopped', reason: 'resume-failed', closedAt: T1 })], recentTransactions: [{ ...partial, closedAt: T1 }] }))
    await flush()
    await api.actOn({ kind: 'quota-retry-resume', incidentId: 'inc-1', agentKey: 'claude', epoch: 8 })
    expect(hooks.restartPane).not.toHaveBeenCalled()
  })

  it('retry-resume re-runs the restart only for the panes that failed', async () => {
    const partial = transaction({ state: 'partial', swapped: true, epochAfter: 8, committedAt: T1, panes: [
      { paneId: 'p1', termId: 't1', agentKey: 'claude', workspacePath: '/ws/a', ack: 'ready', ackReason: null, settle: 'resumed', settleReason: null },
      { paneId: 'p2', termId: 't2', agentKey: 'claude', workspacePath: '/ws/a', ack: 'ready', ackReason: null, settle: 'failed', settleReason: 'missing-session' },
    ] })
    emit('quota_failover.changed', state({ epochs: { claude: 8 }, incidents: [incident({ state: 'notify-stopped', reason: 'resume-failed' })], transactions: [partial] }))
    await flush()
    await api.actOn({ kind: 'quota-retry-resume', incidentId: 'inc-1', agentKey: 'claude', epoch: 8 })
    expect(hooks.restartPane).toHaveBeenCalledTimes(1)
    expect(hooks.restartPane.mock.calls[0][0]).toMatchObject({ paneId: 'p2' })
    expect(sentOf('quota_failover.settle')).toEqual([{ transaction_id: 'tx-1', pane_id: 'p2', outcome: 'resumed', new_pane_id: 'p2-new', term_id: 't2-new', session_id: 's-p2' }])
    expect(hooks.onSwitchCommitted).toHaveBeenCalledTimes(1)
  })

  it('partial failure after replacement waits for explicit retry, then for backend proof before ready', async () => {
    owned.delete('p1'); owned.add('failed-replacement')
    termIds.set('failed-replacement', 'failed-term')
    sessionIds.set('failed-replacement', 's-p1')
    let tx = transaction({ state: 'partial', reason: 'resume-failed', swapped: true, epochAfter: 8, panes: [{
      ...transaction().panes[0], settle: 'failed', settleReason: 'timeout', sessionId: 's-p1',
      newPaneId: 'failed-replacement', newTermId: 'failed-term', newSessionId: '',
    }, { ...transaction().panes[1], settle: 'resumed', newPaneId: 'p2', newTermId: 't2', newSessionId: 's-p2' }] })
    let inc = incident({ state: 'notify-stopped', reason: 'resume-failed', transactionIds: [tx.id] })
    responder = (type) => type === 'quota_failover.get_state' ? state({ epochs: { claude: 8 }, transactions: [tx], incidents: [inc] }) : { transaction: tx }
    await reconnect()
    emit('quota_failover.changed', state({ epochs: { claude: 8 }, transactions: [tx], incidents: [inc] }))
    emit('quota_failover.commit', { ...hooks.onSwitchCommitted.mock.calls[0][0], panes: tx.panes })
    await flush()
    expect(hooks.restartPane).not.toHaveBeenCalled()
    expect(hooks.onIncidentReady).not.toHaveBeenCalled()
    hooks.restartPane.mockImplementationOnce(async (pane, ev) => {
      expect(pane).toMatchObject({ paneId: 'failed-replacement', originalPaneId: 'p1', termId: 'failed-term' })
      expect(ev.transactionId).toBe('tx-1')
      owned.delete('failed-replacement'); owned.add('retry-pane'); termIds.set('retry-pane', 'retry-term')
      return { outcome: 'resumed', paneId: 'retry-pane', termId: 'retry-term', sessionId: 's-p1' }
    })
    await api.actOn({ kind: 'quota-retry-resume', incidentId: inc.id, agentKey: 'claude', epoch: 8 })
    expect(hooks.restartPane).toHaveBeenCalledTimes(1)
    expect(sentOf('quota_failover.settle')).toContainEqual({ transaction_id: tx.id, pane_id: 'p1', outcome: 'resumed', new_pane_id: 'retry-pane', term_id: 'retry-term', session_id: 's-p1' })
    expect(hooks.onIncidentReady).not.toHaveBeenCalled()
    tx = { ...tx, state: 'committed', reason: null, panes: [{ ...tx.panes[0], settle: 'resumed', newPaneId: 'retry-pane', newTermId: 'retry-term', newSessionId: 's-p1' }, tx.panes[1]] }
    inc = { ...inc, state: 'settling', reason: null }
    emit('quota_failover.changed', state({ epochs: { claude: 8 }, transactions: [tx], incidents: [inc] }))
    await api.noteTurnComplete('retry-pane', 'retry-term', Date.parse(T1) + 1000)
    expect(sentOf('quota_failover.settle')).toContainEqual(expect.objectContaining({ pane_id: 'p1', outcome: 'turn-complete', term_id: 'retry-term' }))
    expect(hooks.onIncidentReady).not.toHaveBeenCalled()
    emit('quota_failover.changed', state({ epochs: { claude: 8 }, recentTransactions: [{ ...tx, closedAt: T1 }], recentIncidents: [{ ...inc, state: 'ready', closedAt: T1 }] }))
    expect(hooks.onIncidentReady).toHaveBeenCalledTimes(1)
  })

  it('server spawn lineage can recover a lost settle claim without treating it as validated resume', async () => {
    owned.delete('p1'); owned.add('replacement'); termIds.set('replacement', 'new-term'); sessionIds.set('replacement', 's-p1')
    const tx = transaction({ state: 'committed', swapped: true, epochAfter: 8, panes: [{ ...transaction().panes[0], sessionId: 's-p1', newPaneId: 'replacement', newTermId: 'new-term', newSessionId: '' }] })
    responder = (type) => type === 'quota_failover.get_state' ? state({ transactions: [tx] }) : { error: { code: 'BAD_RESTART_PROOF', message: 'pending session' } }
    await reconnect()
    expect(hooks.restartPane).not.toHaveBeenCalled()
    expect(sentOf('quota_failover.settle')).toEqual([expect.objectContaining({ pane_id: 'p1', new_pane_id: 'replacement', outcome: 'resumed', session_id: 's-p1' })])
    expect(hooks.onIncidentReady).not.toHaveBeenCalled()
  })

  it('report sends the contract payload and applies the incident it comes back with', async () => {
    responder = () => ({ incident: incident({ trusted: false, reason: 'text-did-not-match' }), created: true })
    const res = await api.report({
      agentKey: 'claude', paneId: 'p1', workspacePath: '/ws/a', at: Date.parse(T0), resetsAt: Date.parse('2026-09-21T15:00:00.000Z'),
      windowKind: 'session', source: 'cli-text', text: "You've hit your limit · resets 3pm", idempotencyKey: 'idem-1',
    })
    expect(sentOf('quota_failover.report')).toEqual([{
      agent_key: 'claude', pane_id: 'p1', workspace_path: '/ws/a', at: T0, resets_at: '2026-09-21T15:00:00.000Z', window_kind: 'session',
      signal: 'quota-exhausted', source: 'cli-text', text: "You've hit your limit · resets 3pm", idempotency_key: 'idem-1',
    }])
    expect(res?.incident.trusted).toBe(false)
    const row = useAnnouncements().items.value.find((i) => i.id === 'quota:inc-1')
    expect(row?.quota?.untrusted).toBe(true)
    expect(row?.actions).toBeUndefined()

    responder = () => ({ error: { code: 'BAD_SIGNAL', message: 'no' } })
    expect(await api.report({ agentKey: 'claude', paneId: 'p1', workspacePath: '/ws/a', at: 0, resetsAt: null, windowKind: null, source: 'cli-text', idempotencyKey: 'idem-2' })).toBeNull()
  })

  it.each([[Date.parse(T0), { errored_at: T0 }], [null, {}]])('report says when the limit ended a turn, if it did (%s)', async (erroredAt, sent) => {
    responder = () => ({ incident: incident(), created: true })
    await api.report({ agentKey: 'claude', paneId: 'p1', workspacePath: '/ws/a', at: Date.parse(T0), resetsAt: null, windowKind: null, source: 'cli-text', erroredAt, idempotencyKey: 'idem-3' })
    const payload = sentOf('quota_failover.report')[0] as Record<string, unknown>
    expect('errored_at' in payload ? { errored_at: payload.errored_at } : {}).toEqual(sent)
  })

  it('setPolicy applies the state the backend answers with', async () => {
    expect(await api.setPolicy('auto')).toBe(true)
    expect(sentOf('quota_failover.set_policy')).toEqual([{ mode: 'auto' }])
    expect(api.state.value?.policy.mode).toBe('auto')
    expect(api.agentHasActiveTransaction('claude')).toBe(false)
    emit('quota_failover.changed', state({ transactions: [transaction({ state: 'waiting-safe' })] }))
    expect(api.agentHasActiveTransaction('claude')).toBe(true)
    expect(api.agentHasActiveTransaction('codex')).toBe(false)
  })
})
