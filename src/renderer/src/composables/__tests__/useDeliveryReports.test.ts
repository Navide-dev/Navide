import { beforeEach, describe, expect, it } from 'vitest'
import { createDeliveryReports, REPORT_MAX_AGE_MS, REPORT_RETRY_BATCH } from '../useDeliveryReports'
import { _resetMessagingForTest, encodeReason, useAgentMessaging } from '../useAgentMessaging'

const MIN = 60_000
const flush = (): Promise<void> => new Promise((r) => setTimeout(r, 0))

interface Sent {
  payload: { msg_key: string; ok: boolean; reason: string }
  answer: (errorCode?: string) => Promise<void>
  fail: () => Promise<void>
}

describe('delivery verdicts nobody answered', () => {
  let clock: number
  let connected: boolean
  let sent: Sent[]
  let reports: ReturnType<typeof createDeliveryReports>

  beforeEach(() => {
    clock = 1_000_000
    connected = true
    sent = []
    reports = createDeliveryReports({
      now: () => clock,
      isConnected: () => connected,
      send: (payload) => new Promise((resolve, reject) => {
        sent.push({
          payload,
          answer: (code) => { resolve(code ? { ok: false, error: { code } } : { ok: true }); return flush() },
          fail: () => { reject(new Error('no answer')); return flush() },
        })
      }),
    })
  })

  const after = (ms: number): void => { clock += ms; reports.retry() }

  it('sends a verdict once when it is answered', async () => {
    reports.report('k1', true, '')
    after(5 * MIN)
    expect(sent).toHaveLength(1)
    await sent[0].answer()
    after(5 * MIN)
    expect(sent).toHaveLength(1)
    expect(reports.pendingCount()).toBe(0)
  })

  it('sends it again a minute after no answer came', async () => {
    reports.report('k1', true, 'delivered-while-busy')
    await sent[0].fail()
    after(MIN - 1)
    expect(sent).toHaveLength(1)
    after(1)
    expect(sent).toHaveLength(2)
    expect(sent[1].payload).toEqual({ msg_key: 'k1', ok: true, reason: 'delivered-while-busy' })
  })

  it('sends nothing while disconnected, and at once when the connection is back', async () => {
    connected = false
    reports.report('k1', true, '')
    await sent[0].fail()
    for (let i = 0; i < 30; i++) after(MIN)
    expect(sent).toHaveLength(1)
    connected = true
    reports.onConnected()
    reports.retry()
    expect(sent).toHaveLength(2)
  })

  it('does not wait out the minute after a reconnect', async () => {
    reports.report('k1', true, '')
    await sent[0].fail()
    reports.onConnected()
    after(1_000)
    expect(sent).toHaveLength(2)
  })

  it('keeps one entry however often it is repeated, and none once answered', async () => {
    reports.report('k1', true, '')
    for (let i = 0; i < 5; i++) {
      await sent[i].fail()
      expect(reports.pendingCount()).toBe(1)
      after(MIN)
    }
    expect(sent).toHaveLength(6)
    await sent[5].answer()
    expect(reports.pendingCount()).toBe(0)
    after(MIN)
    expect(sent).toHaveLength(6)
  })

  it('repeats only the newest verdict, whatever becomes of the older one', async () => {
    reports.report('k1', false, 'unconfirmed')
    reports.report('k1', true, '')
    await sent[1].fail()
    await sent[0].answer()
    expect(reports.pendingCount()).toBe(1)
    after(MIN)
    expect(sent[2].payload.ok).toBe(true)
    await sent[2].answer()

    reports.report('k2', false, 'unconfirmed')
    reports.report('k2', true, '')
    await sent[4].answer()
    await sent[3].fail()
    after(MIN)
    expect(sent).toHaveLength(5)
    expect(reports.pendingCount()).toBe(0)
  })

  it('keeps an unanswered delivery when a failure is reported after it', async () => {
    reports.report('k1', true, '')
    await sent[0].fail()
    reports.report('k1', false, 'no-report')
    expect(sent).toHaveLength(1)
    after(MIN)
    expect(sent[1].payload.ok).toBe(true)
  })

  it('repeats one the backend could not record, but not one it calls malformed', async () => {
    reports.report('k1', true, '')
    await sent[0].answer('STORAGE_UNAVAILABLE')
    after(MIN)
    expect(sent).toHaveLength(2)
    await sent[1].answer('BAD_REQUEST')
    expect(reports.pendingCount()).toBe(0)
  })

  it('slows down to every ten minutes after 35, and gives up after six hours', async () => {
    reports.report('k1', true, '')
    const start = clock
    const times: number[] = []
    let seen = 1
    await sent[0].fail()
    while (clock - start < REPORT_MAX_AGE_MS + 30 * MIN) {
      after(MIN)
      if (sent.length > seen) {
        seen = sent.length
        times.push((clock - start) / MIN)
        await sent[seen - 1].fail()
      }
    }
    expect(times.slice(0, 35)).toEqual(Array.from({ length: 35 }, (_, i) => i + 1))
    expect(times.slice(35, 38)).toEqual([45, 55, 65])
    expect(times[times.length - 1]).toBe(355)
    expect(reports.pendingCount()).toBe(0)
  })

  it('gives up on an old one while disconnected too', async () => {
    connected = false
    reports.report('k1', true, '')
    await sent[0].fail()
    after(REPORT_MAX_AGE_MS)
    expect(reports.pendingCount()).toBe(0)
  })

  it('repeats a pile of them in batches', async () => {
    const count = REPORT_RETRY_BATCH * 2 + 3
    for (let i = 0; i < count; i++) reports.report(`k${i}`, true, '')
    for (const s of [...sent]) await s.fail()
    reports.onConnected()
    const batches: number[] = []
    for (let i = 0; i < 4; i++) {
      const before = sent.length
      after(1_000)
      batches.push(sent.length - before)
    }
    expect(batches).toEqual([REPORT_RETRY_BATCH, REPORT_RETRY_BATCH, 3, 0])
    expect(new Set(sent.slice(count).map((s) => s.payload.msg_key)).size).toBe(count)
  })

  it('still takes the confirmation after an unconfirmed verdict arrived twice', async () => {
    _resetMessagingForTest()
    const m = useAgentMessaging()
    let msgKey = ''
    m.configureMessaging({
      now: () => clock,
      deliver: async () => true,
      isPaneIdle: () => false,
      routeRemote: async (args) => {
        msgKey = args.msgKey
        return { ok: true, targetDisplay: 'beta/reviewer', targetWorkspacePath: '/ws/beta' }
      },
      reportDelivery: () => {},
    })
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    const unconfirmed = encodeReason({ key: 'delivery-unconfirmed' })
    m.resolveRemoteDelivery(msgKey, false, unconfirmed)
    m.resolveRemoteDelivery(msgKey, false, unconfirmed)
    expect(msg.reason?.key).toBe('delivery-unconfirmed')
    m.resolveRemoteDelivery(msgKey, true, '')
    expect([msg.status, msg.reason]).toEqual(['delivered', undefined])
  })

  it('turns a message already failed for want of a report into a delivered one', async () => {
    _resetMessagingForTest()
    const m = useAgentMessaging()
    let msgKey = ''
    m.configureMessaging({
      now: () => clock,
      deliver: async () => true,
      isPaneIdle: () => false,
      routeRemote: async (args) => {
        msgKey = args.msgKey
        return { ok: true, targetDisplay: 'beta/reviewer', targetWorkspacePath: '/ws/beta' }
      },
      reportDelivery: () => {},
    })
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()

    // Typed in over there, but the report went nowhere for longer than the sender waits.
    connected = false
    reports.report(msgKey, true, '')
    await sent[0].fail()
    after(31 * MIN)
    // The backend's verdict: it is the one that stops expecting a report.
    m.resolveRemoteDelivery(msgKey, false, encodeReason({ key: 'no-report' }))
    expect(msg.reason?.key).toBe('no-report')
    const notices = m.messages.value.length

    connected = true
    reports.onConnected()
    reports.retry()
    // What the backend broadcasts on every report it takes; twice changes nothing more.
    for (const s of sent.slice(1)) {
      m.resolveRemoteDelivery(s.payload.msg_key, s.payload.ok, s.payload.reason)
      m.resolveRemoteDelivery(s.payload.msg_key, s.payload.ok, s.payload.reason)
    }
    expect(msg.status).toBe('delivered')
    expect(msg.reason).toBeUndefined()
    expect(m.messages.value).toHaveLength(notices)
  })
})
