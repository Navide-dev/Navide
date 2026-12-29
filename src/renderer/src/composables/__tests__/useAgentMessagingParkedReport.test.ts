import { describe, it, expect, beforeEach } from 'vitest'
import {
  useAgentMessaging,
  _resetMessagingForTest,
  encodeReason,
  NOTICE_SENDER,
  type MessagingDeps,
  type PersistedMessageRow,
  type PersistedMessageUpdate,
} from '../useAgentMessaging'
import { MSG_NOTICE_PREFIX } from '../../lib/agentMessaging'

/**
 * A message parked on a pane when the App restarts used to end in silence when
 * the restarted window could not put it back: the window showed it failed, the
 * sender read `queued` for good. Each such row now fails once, in the store and
 * to its sender, and is never typed in.
 */
const flush = (): Promise<void> => new Promise((r) => setTimeout(r, 0))
const MIN = 60_000
const HOUR = 60 * MIN
const START = 100 * HOUR

describe('useAgentMessaging — a parked message the restarted window cannot put back', () => {
  let clock: number
  let owned: Set<string>
  let closed: Set<string>
  let typed: Array<{ paneId: string; text: string }>
  let reports: Array<{ msgKey: string; ok: boolean; reason?: string }>
  let updates: PersistedMessageUpdate[]
  let m: ReturnType<typeof useAgentMessaging>

  const deps: MessagingDeps = {
    now: () => clock,
    deliver: async (paneId, text) => { typed.push({ paneId, text }); return true },
    isPaneIdle: () => true,
    reportDelivery: (msgKey, ok, reason) => { reports.push({ msgKey, ok, reason: reason?.key }) },
    persistUpdate: (u) => { updates.push(...u) },
    ownsWorkspace: (path) => owned.has(path),
    isPaneOpen: (paneId) => !closed.has(paneId),
  }

  const parked = (over: Partial<PersistedMessageRow> = {}): PersistedMessageRow => ({
    uid: 'old:1',
    created_at: START - HOUR,
    status: 'queued',
    sender: 'commander',
    recipient: 'worker',
    content: 'do the thing',
    recipient_workspace: '/w/a',
    correlation_id: 'pc:mcp:01',
    envelope_flags: 'routed',
    ...over,
  })

  async function settle(): Promise<void> {
    for (let i = 0; i < 6; i++) { m.pump(); await flush(); clock += 1_000 }
  }

  const lostOnce = [{ msgKey: 'pc:mcp:01', ok: false, reason: 'window-reloaded' }]
  const failedPatches = (): PersistedMessageUpdate[] => updates.filter((u) => u.status === 'failed')

  beforeEach(() => {
    _resetMessagingForTest()
    clock = START
    owned = new Set(['/w/a'])
    closed = new Set()
    typed = []
    reports = []
    updates = []
    m = useAgentMessaging()
    m.configureMessaging(deps)
  })

  it('over six hours old at the restart: reported once, never typed in', async () => {
    m.hydrateLog([parked({ created_at: START - 7 * HOUR })])
    m.registerPane('p1', 'claude', 'worker', '/w/a')
    await settle()
    expect(reports).toEqual([])

    clock += 11 * MIN
    await settle()
    await settle()
    expect(reports).toEqual(lostOnce)
    expect(failedPatches()).toEqual([{ uid: 'old:1', status: 'failed', reason: encodeReason({ key: 'window-reloaded' }) }])
    expect(typed).toEqual([])
  })

  it('the pane came back under another name: reported once, never typed in', async () => {
    m.hydrateLog([parked()])
    m.registerPane('p1', 'claude', 'worker-renamed', '/w/a')
    clock += 11 * MIN
    await settle()
    await settle()
    expect(reports).toEqual(lostOnce)
    expect(typed).toEqual([])
  })

  it('more than 500 newer rows: still put back and delivered once', async () => {
    const newer = Array.from({ length: 501 }, (_, i): PersistedMessageRow => ({
      uid: `new:${i}`, created_at: START - i, status: 'delivered', sender: 'x', recipient: 'y', content: 'filler',
    }))
    m.hydrateLog([parked(), ...newer])
    m.registerPane('p1', 'claude', 'worker', '/w/a')
    await settle()
    clock += 11 * MIN
    await settle()
    expect(typed.map((t) => t.paneId)).toEqual(['p1'])
    expect(reports).toEqual([{ msgKey: 'pc:mcp:01', ok: true, reason: undefined }])
  })

  it('more than 500 newer rows and over six hours old: reported once, never typed in', async () => {
    const newer = Array.from({ length: 501 }, (_, i): PersistedMessageRow => ({
      uid: `new:${i}`, created_at: START - i, status: 'delivered', sender: 'x', recipient: 'y', content: 'filler',
    }))
    m.hydrateLog([parked({ created_at: START - 7 * HOUR }), ...newer])
    m.registerPane('p1', 'claude', 'worker', '/w/a')
    clock += 11 * MIN
    await settle()
    expect(reports).toEqual(lostOnce)
    expect(typed).toEqual([])
  })

  describe('a full log keeps growing before its pane is back', () => {
    const fillAndGrow = async (over: Partial<PersistedMessageRow> = {}): Promise<void> => {
      const newer = Array.from({ length: 501 }, (_, i): PersistedMessageRow => ({
        uid: `new:${i}`, created_at: START - i, status: 'delivered', sender: 'x', recipient: 'y', content: 'filler',
      }))
      m.hydrateLog([parked(over), ...newer])
      m.registerPane('p8', 'claude', 'busy', '/w/a')
      for (let i = 0; i < 3; i++) {
        m.acceptRemoteMessage({ msgKey: `other:${i}`, targetPaneId: 'p8', fromDisplay: 'x', content: `job ${i}`, crossWorkspace: false })
      }
      await settle()
    }
    const own = (): typeof reports => reports.filter((r) => r.msgKey === 'pc:mcp:01')

    it('still put back and delivered once', async () => {
      await fillAndGrow()
      m.registerPane('p1', 'claude', 'worker', '/w/a')
      await settle()
      expect(typed.filter((t) => t.paneId === 'p1')).toHaveLength(1)
      expect(own()).toEqual([{ msgKey: 'pc:mcp:01', ok: true, reason: undefined }])
    })

    it('still reported when nobody claims it', async () => {
      await fillAndGrow({ created_at: START - 7 * HOUR })
      expect(own()).toEqual([])
      clock += 11 * MIN
      await settle()
      expect(own()).toEqual(lostOnce)
    })
  })

  it('the pane comes back after the window closed: already reported, not delivered as well', async () => {
    m.hydrateLog([parked()])
    clock += 11 * MIN
    await settle()
    m.registerPane('p1', 'claude', 'worker', '/w/a')
    await settle()
    expect(reports).toEqual(lostOnce)
    expect(typed).toEqual([])
  })

  it('a plain terminal is never typed into again; the message is reported', async () => {
    m.hydrateLog([parked({ recipient: 'shell' })])
    m.registerPane('p1', 'terminal', 'shell', '/w/a')
    clock += 11 * MIN
    await settle()
    expect(reports).toEqual(lostOnce)
    expect(typed).toEqual([])
  })

  it('a pane that came back unopened keeps its message until it is opened hours later', async () => {
    m.hydrateLog([parked()])
    m.registerPane('p1', 'claude', 'worker', '/w/a')
    m.configureMessaging({ ...deps, isPaneIdle: (id) => id !== 'p1' })
    clock += 10 * HOUR
    await settle()
    expect(m.queuedCountFor('p1')).toBe(1)
    expect(reports).toEqual([])

    m.handOverQueue('p1', 'p1-open')
    m.unregisterPane('p1')
    m.registerPane('p1-open', 'claude', 'worker', '/w/a')
    await settle()
    expect(typed.map((t) => t.paneId)).toEqual(['p1-open'])
    expect(reports).toEqual([{ msgKey: 'pc:mcp:01', ok: true, reason: undefined }])
  })

  it('is not failed while none of its workspace is back', async () => {
    m.hydrateLog([parked()])
    m.registerPane('p8', 'claude', 'elsewhere', '/w/b')
    clock += 11 * MIN
    await settle()
    expect(reports).toEqual([])
    m.registerPane('p9', 'claude', 'someone', '/w/a')
    await settle()
    expect(reports).toEqual(lostOnce)
  })

  it.each([
    ['failed', false, 'window-reloaded'],
    ['cancelled', false, 'cancelled'],
    ['delivered', true, ''],
  ])('settled as %s by another window: never put back here', async (_label, ok, key) => {
    m.hydrateLog([parked()])
    m.resolveRemoteDelivery('pc:mcp:01', ok, key && encodeReason({ key }))
    m.registerPane('p1', 'claude', 'worker', '/w/a')
    clock += 11 * MIN
    await settle()
    expect(typed).toEqual([])
    expect(reports).toEqual([])
  })

  it('the sender stopped waiting for a report: still put back and delivered once', async () => {
    m.hydrateLog([parked()])
    m.resolveRemoteDelivery('pc:mcp:01', false, encodeReason({ key: 'no-report' }))
    m.registerPane('p1', 'claude', 'worker', '/w/a')
    await settle()
    clock += 11 * MIN
    await settle()
    expect(typed.map((t) => t.paneId)).toEqual(['p1'])
    expect(reports).toEqual([{ msgKey: 'pc:mcp:01', ok: true, reason: undefined }])
  })

  it('leaves a row alone when another window may hold it', async () => {
    owned.clear()
    m.hydrateLog([parked()])
    clock += 11 * MIN
    await settle()
    expect(reports).toEqual([])
    expect(updates).toEqual([])
  })

  it('a message between two panes of this window tells the sender with the usual notice', async () => {
    m.hydrateLog([parked({ correlation_id: undefined, envelope_flags: undefined, created_at: START - 7 * HOUR })])
    m.registerPane('pc', 'claude', 'commander', '/w/a')
    clock += 11 * MIN
    await settle()
    expect(typed).toHaveLength(1)
    expect(typed[0].paneId).toBe('pc')
    expect(typed[0].text).toContain(`${MSG_NOTICE_PREFIX} — to: worker`)
  })

  describe('telling the pane that used cli_send', () => {
    const lost = { senderPaneId: 'pc', target: 'a/worker', excerpt: 'do the thing' }
    const reason = encodeReason({ key: 'window-reloaded' })

    it('gets the usual failure notice, once', async () => {
      m.registerPane('pc', 'claude', 'commander', '/w/a')
      m.resolveRemoteDelivery('pc:mcp:01', false, reason, lost)
      await settle()
      expect(typed).toHaveLength(1)
      expect(typed[0].text).toContain(`${MSG_NOTICE_PREFIX} — to: a/worker`)
      expect(typed[0].text).toContain('do the thing')
    })

    it('gets one notice for everything lost together', async () => {
      m.registerPane('pc', 'claude', 'commander', '/w/a')
      for (let i = 0; i < 25; i++) {
        m.resolveRemoteDelivery(`pc:mcp:${i}`, false, reason, { ...lost, excerpt: `job ${i}.` })
      }
      await settle()
      expect(typed).toHaveLength(1)
      expect(typed[0].text).toContain('job 0.')
      expect(typed[0].text).toContain('job 19.')
      expect(typed[0].text).not.toContain('job 20.')
      expect(typed[0].text).toContain('(5 more not delivered either.)')
    })

    it('gets nothing, and is not opened, while it is only a placeholder', async () => {
      closed.add('pc')
      m.registerPane('pc', 'claude', 'commander', '/w/a')
      m.resolveRemoteDelivery('pc:mcp:01', false, reason, lost)
      await settle()
      closed.delete('pc')
      await settle()
      expect(typed).toEqual([])
      expect(m.queuedCountFor('pc')).toBe(0)
    })

    it('is not told twice when this window still tracks the send', async () => {
      m.registerPane('pc', 'claude', 'commander', '/w/a')
      m.noteOutboundMessage({
        msgKey: 'pc:mcp:01', fromPaneId: 'pc', toDisplay: 'a/worker', content: 'do the thing', crossWorkspace: false,
      })
      m.resolveRemoteDelivery('pc:mcp:01', false, reason, lost)
      await settle()
      expect(typed).toHaveLength(1)
    })

    it('is told by its own window only', () => {
      m.registerPane('p9', 'claude', 'someone', '/w/a')
      m.resolveRemoteDelivery('pc:mcp:01', false, reason, lost)
      expect(m.messages.value.filter((x) => x.from === NOTICE_SENDER)).toEqual([])
    })
  })

  describe('the target pane goes away with the message still queued', () => {
    const accept = (): void => {
      m.registerPane('pc', 'claude', 'commander', '/w/a')
      m.registerPane('p1', 'claude', 'worker', '/w/a')
      m.configureMessaging({ ...deps, isPaneIdle: (id) => id !== 'p1' })
      m.acceptRemoteMessage({ msgKey: 'pc:mcp:01', targetPaneId: 'p1', fromDisplay: 'commander', content: 'do the thing', crossWorkspace: false })
    }

    it('closed and taken over within the hour: the successor gets it once, the sender no failure notice', async () => {
      accept()
      m.unregisterPane('p1')
      clock += 59 * MIN
      m.registerPane('p2', 'claude', 'worker-2', '/w/a')
      expect(m.handOverFailed('worker', 'p2')).toBe(1)
      await settle()
      expect(typed.map((t) => t.paneId)).toEqual(['p2'])
      expect(reports.map((r) => [r.ok, r.reason])).toEqual([[false, 'pane-closed'], [true, undefined]])
    })

    it('closed and nobody takes it over: failed at once, no notice, never sent later', async () => {
      accept()
      m.unregisterPane('p1')
      expect(reports).toEqual([{ msgKey: 'pc:mcp:01', ok: false, reason: 'pane-closed' }])
      clock += 61 * MIN
      m.registerPane('p2', 'claude', 'worker', '/w/a')
      expect(m.handOverFailed('worker', 'p2')).toBe(0)
      await settle()
      expect(typed).toEqual([])
      expect(reports).toHaveLength(1)
    })

    it('its CLI did not start: reported, and a successor does not get it as well', async () => {
      accept()
      m.unregisterPane('p1', { key: 'delivery-failed' })
      expect(reports).toEqual([{ msgKey: 'pc:mcp:01', ok: false, reason: 'delivery-failed' }])
      m.registerPane('p2', 'claude', 'worker', '/w/a')
      expect(m.handOverFailed('worker', 'p2')).toBe(0)
      await settle()
      expect(typed).toEqual([])
    })
  })

  describe('withdrawing one that waits to be put back', () => {
    it('is cancelled, and a pane that comes back does not get it', async () => {
      m.hydrateLog([parked()])
      expect(m.cancelRemoteInbound('pc:mcp:01')).toBe(true)
      m.registerPane('p1', 'claude', 'worker', '/w/a')
      clock += 11 * MIN
      await settle()
      expect(reports).toEqual([{ msgKey: 'pc:mcp:01', ok: false, reason: 'cancelled' }])
      expect(updates).toEqual([{ uid: 'old:1', status: 'cancelled' }])
      expect(typed).toEqual([])
    })

    it('a window that does not own it says nothing, but will not deliver it either', async () => {
      owned.clear()
      m.hydrateLog([parked()])
      expect(m.cancelRemoteInbound('pc:mcp:01')).toBe(false)
      m.registerPane('p1', 'claude', 'worker', '/w/a')
      await settle()
      expect(reports).toEqual([])
      expect(typed).toEqual([])
    })
  })
})
