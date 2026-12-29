import { describe, it, expect, beforeEach } from 'vitest'
import { renderSpawnKickoff } from '../../lib/agentMessaging'
import {
  useAgentMessaging,
  _resetMessagingForTest,
  NOTICE_SENDER,
  encodeReason,
  type MessageReason,
  type MessagingDeps,
  type PersistedMessageRow,
  type PersistedMessageUpdate,
} from '../useAgentMessaging'

function flush(): Promise<void> {
  return new Promise((r) => setTimeout(r, 0))
}

describe('useAgentMessaging — cancel', () => {
  let clock: number
  let idlePanes: Set<string>
  let delivered: Array<{ paneId: string; text: string }>
  /** Set to hold the next injection open, so a message can be caught in flight. */
  let deliverGate: { promise: Promise<boolean>; resolve: (ok: boolean) => void } | null
  let updates: PersistedMessageUpdate[]
  let reports: Array<{ msgKey: string; ok: boolean; reason: MessageReason | null }>
  let cancelRequests: string[]
  let cancelRequestFails: boolean
  let m: ReturnType<typeof useAgentMessaging>

  const deps: MessagingDeps = {
    now: () => clock,
    deliver: async (paneId, text) => {
      delivered.push({ paneId, text })
      return deliverGate ? deliverGate.promise : true
    },
    isPaneIdle: (paneId) => idlePanes.has(paneId),
    reportDelivery: (msgKey, ok, reason) => {
      reports.push({ msgKey, ok, reason })
    },
    requestRemoteCancel: (msgKey) => {
      cancelRequests.push(msgKey)
      return cancelRequestFails ? Promise.reject(new Error('socket down')) : Promise.resolve()
    },
    routeRemote: async () => ({ ok: true, targetWorkspacePath: '/ws/beta' }),
    persistUpdate: (rows) => {
      updates.push(...rows)
    },
  }

  function openGate(): { resolve: (ok: boolean) => void } {
    let resolve!: (ok: boolean) => void
    const promise = new Promise<boolean>((r) => {
      resolve = r
    })
    deliverGate = { promise, resolve }
    return { resolve }
  }

  beforeEach(() => {
    _resetMessagingForTest()
    clock = 1_000_000
    idlePanes = new Set(['p1', 'p2'])
    delivered = []
    deliverGate = null
    updates = []
    reports = []
    cancelRequests = []
    cancelRequestFails = false
    m = useAgentMessaging()
    m.configureMessaging(deps)
  })

  // ── Local queue ──────────────────────────────────────────────────────────
  it('withdraws a queued message so it is never injected', () => {
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'codex', 'target')
    idlePanes.delete('p2') // busy, so the message sits in the queue
    const msg = m.sendMessage('sender', 'target', 'never mind')

    expect(m.cancelMessage(msg.id)).toBe(true)
    expect(msg.status).toBe('cancelled')

    idlePanes.add('p2')
    m.pump()
    expect(delivered).toEqual([])
  })

  it('lets the message behind it through', async () => {
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'codex', 'target')
    idlePanes.delete('p2')
    const first = m.sendMessage('sender', 'target', 'first')
    m.sendMessage('sender', 'target', 'second')

    expect(m.cancelMessage(first.id)).toBe(true)
    idlePanes.add('p2')
    m.pump()
    await flush()

    expect(delivered).toHaveLength(1)
    expect(delivered[0].text).toContain('second')
  })

  it('is too late once the injection has started', async () => {
    const gate = openGate()
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'codex', 'target')
    const msg = m.sendMessage('sender', 'target', 'going in')
    m.pump()
    await flush()

    expect(msg.status).toBe('delivering')
    expect(m.cancelMessage(msg.id)).toBe(false)

    gate.resolve(true)
    await flush()
    expect(msg.status).toBe('delivered')
  })

  it('withdraws a waiting message while the one ahead of it is going in', async () => {
    const gate = openGate()
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'codex', 'target')
    const head = m.sendMessage('sender', 'target', 'in flight')
    const behind = m.sendMessage('sender', 'target', 'never mind')
    m.pump()
    await flush()
    expect(head.status).toBe('delivering')

    expect(m.cancelMessage(behind.id)).toBe(true)

    gate.resolve(true)
    await flush()
    expect(head.status).toBe('delivered')
    m.pump()
    await flush()
    expect(delivered.map((d) => d.text.includes('never mind'))).toEqual([false])
  })

  it('is too late once the message has been delivered', async () => {
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'codex', 'target')
    const msg = m.sendMessage('sender', 'target', 'gone')
    m.pump()
    await flush()

    expect(msg.status).toBe('delivered')
    expect(m.cancelMessage(msg.id)).toBe(false)
    expect(msg.status).toBe('delivered')
  })

  it('tells nobody: a withdrawal is not a delivery failure', () => {
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'codex', 'target')
    idlePanes.delete('p2')
    const msg = m.sendMessage('sender', 'target', 'never mind')

    m.cancelMessage(msg.id)

    // No failure notice was queued back to the sending pane, and the row
    // carries no failure reason to display.
    expect(m.messages.value).toHaveLength(1)
    expect(msg.reason).toBeUndefined()
    expect(updates).toContainEqual({ uid: msg.uid, status: 'cancelled' })
  })

  it('re-sends a withdrawn message as a brand-new one', () => {
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'codex', 'target')
    idlePanes.delete('p2')
    const msg = m.sendMessage('sender', 'target', 'on second thought')
    m.cancelMessage(msg.id)

    const again = m.retryMessage(msg.id)
    expect(again?.status).toBe('queued')
    expect(again?.content).toBe('on second thought')
  })

  // ── Cross-workspace ──────────────────────────────────────────────────────
  it('asks the window that owns the queue, and lands on its answer', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'never mind')
    await flush()
    expect(msg.hold?.key).toBe('remote-ack')

    expect(m.cancelMessage(msg.id)).toBe(true)
    expect(cancelRequests).toHaveLength(1)
    expect(msg.hold).toEqual({ key: 'cancelling' })
    // Still queued: the other window decides.
    expect(msg.status).toBe('queued')

    m.resolveRemoteDelivery(cancelRequests[0], false, encodeReason({ key: 'cancelled' }))
    expect(msg.status).toBe('cancelled')
    expect(msg.reason).toBeUndefined()
    expect(msg.hold).toBeUndefined()
  })

  it('keeps a message that was delivered while the withdrawal was in flight', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'too late')
    await flush()
    m.cancelMessage(msg.id)

    m.resolveRemoteDelivery(cancelRequests[0], true, '')
    expect(msg.status).toBe('delivered')
  })

  it('puts the row back when the request never leaves this machine', async () => {
    cancelRequestFails = true
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'never mind')
    await flush()

    expect(m.cancelMessage(msg.id)).toBe(true)
    await flush()
    expect(msg.hold).toEqual({ key: 'remote-ack' })
    expect(msg.status).toBe('queued')
  })

  it('settles both rows when sender and target are panes of the same window', async () => {
    // A workspace-qualified address can resolve back into this window, and then
    // one message has two rows here: the outbound one dispatchRemote logged and
    // the inbound one the deliver broadcast produced. Both must end withdrawn,
    // and the loop must not double-report.
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'codex', 'target')
    idlePanes.delete('p2')
    const outbound = m.sendMessage('sender', 'alpha/target', 'never mind')
    await flush()
    const msgKey = 'p1:1'
    // What App.vue does with the backend's agent_msg.deliver broadcast.
    expect(
      m.noteOutboundMessage({
        msgKey,
        fromPaneId: 'p1',
        targetPaneId: 'p2',
        toDisplay: 'alpha/target',
        content: 'never mind',
        crossWorkspace: false,
      })
    ).toBe(false) // already logged by dispatchRemote — no duplicate row
    m.acceptRemoteMessage({
      msgKey,
      targetPaneId: 'p2',
      fromDisplay: 'sender',
      content: 'never mind',
    })
    const inbound = m.messages.value[1]
    expect(m.messages.value).toHaveLength(2)

    expect(m.cancelMessage(outbound.id)).toBe(true)
    // The cancel broadcast comes back to this same window.
    expect(m.cancelRemoteInbound(cancelRequests[0])).toBe(true)
    expect(inbound.status).toBe('cancelled')
    // …and the report it produced resolves the outbound row.
    expect(reports).toHaveLength(1)
    m.resolveRemoteDelivery(reports[0].msgKey, false, encodeReason(reports[0].reason!))
    expect(outbound.status).toBe('cancelled')

    idlePanes.add('p2')
    m.pump()
    await flush()
    expect(delivered).toEqual([])
  })

  // ── Receiving side ───────────────────────────────────────────────────────
  it('drops an inbound message on request and reports it back', () => {
    m.registerPane('p2', 'codex', 'target')
    idlePanes.delete('p2')
    m.acceptRemoteMessage({
      msgKey: 'k1',
      targetPaneId: 'p2',
      fromDisplay: 'alpha/sender',
      content: 'never mind',
    })
    const inbound = m.messages.value[0]

    expect(m.cancelRemoteInbound('k1')).toBe(true)
    expect(inbound.status).toBe('cancelled')
    expect(reports).toEqual([{ msgKey: 'k1', ok: false, reason: { key: 'cancelled' } }])

    idlePanes.add('p2')
    m.pump()
    expect(delivered).toEqual([])
  })

  it('refuses once the inbound message is going in, and reports nothing', async () => {
    const gate = openGate()
    m.registerPane('p2', 'codex', 'target')
    m.acceptRemoteMessage({
      msgKey: 'k1',
      targetPaneId: 'p2',
      fromDisplay: 'alpha/sender',
      content: 'too late',
    })
    await flush()
    const inbound = m.messages.value[0]
    expect(inbound.status).toBe('delivering')

    expect(m.cancelRemoteInbound('k1')).toBe(false)
    expect(reports).toEqual([])

    gate.resolve(true)
    await flush()
    expect(reports).toEqual([{ msgKey: 'k1', ok: true, reason: null }])
  })

  it('ignores a key it does not hold', () => {
    m.registerPane('p2', 'codex', 'target')
    expect(m.cancelRemoteInbound('nobody')).toBe(false)
    expect(reports).toEqual([])
  })

  // ── Interaction with the rest of the machinery ───────────────────────────
  it('takes a withdrawn row out of the waiting count', () => {
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'codex', 'target')
    idlePanes.delete('p2')
    const sent = Array.from({ length: 12 }, (_, i) => m.sendMessage('sender', 'target', `task ${i}`))
    expect(m.queuedCountFor('p2')).toBe(12)

    m.cancelMessage(sent[3].id)
    expect(m.queuedCountFor('p2')).toBe(11)
  })

  it('leaves a withdrawn row withdrawn after a reload, and clears it with the log', () => {
    m.hydrateLog([
      {
        uid: 'oldboot:1',
        created_at: 10,
        status: 'cancelled',
        sender: 'sender',
        recipient: 'target',
        content: 'withdrawn last session',
      },
    ])
    // Not coerced the way an in-flight row is: nothing was lost with the window.
    expect(m.messages.value[0].status).toBe('cancelled')

    m.clearMessageLog()
    expect(m.messages.value).toEqual([])
  })

  it('can be withdrawn again after a Stop-hook reservation was released', () => {
    m.registerPane('p2', 'codex', 'target')
    idlePanes.delete('p2')
    m.acceptRemoteMessage({
      msgKey: 'k1',
      targetPaneId: 'p2',
      fromDisplay: 'alpha/sender',
      content: 'never mind',
    })
    const inbound = m.messages.value[0]

    // Reserved for a Stop hook: held in flight, so it cannot be taken.
    expect(m.drainForHook('p2')).not.toBeNull()
    expect(m.cancelMessage(inbound.id)).toBe(false)

    // The hook gave up before its answer arrived — nothing was written.
    m.settleHookDrain('p2', false)
    expect(inbound.status).toBe('queued')
    expect(m.cancelMessage(inbound.id)).toBe(true)
    expect(inbound.status).toBe('cancelled')
    expect(reports).toEqual([{ msgKey: 'k1', ok: false, reason: { key: 'cancelled' } }])
  })

  it('a first task that can no longer go in is told to whoever opened the pane from another workspace', async () => {
    const routed: Array<{ fromName: string; to: string; content: string }> = []
    m.configureMessaging({ ...deps, routeRemote: async (args) => { routed.push(args); return { ok: true, targetWorkspacePath: '/ws/beta' } } })
    m.registerPane('p1', 'antigravity', 'helper')
    idlePanes = new Set()
    m.sendMessage('beta/lead', 'helper', 'check the build', { openingTask: 'check the build' })
    m.sendMessage('beta/lead', 'helper', 'something else')
    m.unregisterPane('p1')
    await flush()
    expect(routed).toHaveLength(1)
    expect(routed[0]).toMatchObject({ fromName: 'helper', to: 'beta/lead' })
    expect(routed[0].content).toContain('check the build')
  })

  // ── A pane's first task, waiting in its queue ─────────────────────────────
  describe('a first task that waits', () => {
    const TASK = 'check the build'
    const wait = (from = 'lead'): ReturnType<typeof m.sendMessage> => {
      m.registerPane('p1', 'claude', 'lead')
      m.registerPane('p3', 'claude', 'other')
      m.registerPane('p2', 'antigravity', 'helper')
      idlePanes = new Set(['p1', 'p3'])
      return m.sendMessage(from, 'helper', TASK, { openingTask: `${TASK}\n\n(report back)` })
    }
    const open = async (): Promise<string[]> => {
      idlePanes.add('p2')
      for (let i = 0; i < 6; i++) { m.pump(); await flush(); clock += 10_000 }
      return delivered.filter((d) => d.paneId === 'p2').map((d) => d.text)
    }
    const inbound = (from: string, content: string, more: Record<string, unknown> = {}) =>
      m.acceptRemoteMessage({ msgKey: `k-${from}-${content}`, targetPaneId: 'p2', fromDisplay: from, content, external: false, ...more } as Parameters<typeof m.acceptRemoteMessage>[0])

    it('is typed word for word as it would have been without the wait', async () => {
      wait()
      expect(await open()).toEqual([`${TASK}\n\n(report back)`])
    })

    it('says who opened the pane once it is in, and only then', async () => {
      const told: string[][] = []
      m.configureMessaging({ ...deps, openingDelivered: (...args) => told.push(args) })
      wait()
      m.sendMessage('other', 'helper', 'something else')
      expect(told).toEqual([])
      await open()
      expect(told).toEqual([['p2', 'lead']])
    })

    describe('and is lost', () => {
      let lost: unknown[][]
      let exited: Set<string>
      let notified: boolean
      beforeEach(() => {
        lost = []
        exited = new Set()
        notified = true
        m.configureMessaging(losing())
      })
      const losing = (): MessagingDeps => ({ ...deps, openingLost: (...args) => { lost.push(args); return notified }, paneExited: (id) => exited.has(id) })

      it('is said once when its pane closes, or its CLI exits', () => {
        wait(NOTICE_SENDER)
        m.unregisterPane('p2')
        expect(lost).toEqual([['p2', 'helper', false]])
        wait(NOTICE_SENDER)
        exited.add('p2')
        m.pump()
        m.pump()
        m.unregisterPane('p2')
        expect(lost).toEqual([['p2', 'helper', false], ['p2', 'helper', false]])
      })

      it('is not said for a task a pane gave, nor for any other message', () => {
        wait()
        inbound('telegram:neil', 'something else', { external: true })
        m.unregisterPane('p2')
        expect(lost).toEqual([])
      })

      it('is not said while it may still go in: another pane has it, or its CLI comes back', async () => {
        wait(NOTICE_SENDER)
        m.handOverQueue('p2', 'p3')
        m.unregisterPane('p2')
        expect(m.openingWaits('p3')).toBe(true)
        wait(NOTICE_SENDER)
        await m.parkWhileEnding('p2', 'held', async () => { m.unregisterPane('p2') })
        expect(m.openingWaits('held')).toBe(true)
        expect(lost).toEqual([])
      })

      /** The window the pane moved to, reading the log the first one left. */
      const otherWindow = async (rows: PersistedMessageRow[]): Promise<void> => {
        _resetMessagingForTest()
        m = useAgentMessaging()
        m.configureMessaging(losing())
        m.registerPane('p2', 'antigravity', 'helper', '/ws/alpha')
        m.hydrateLog(rows)
        await open()
      }

      it('is said once when its pane moves to another window, which does not send it', async () => {
        const log = new Map<string, PersistedMessageRow>()
        m.configureMessaging({
          ...losing(),
          persistAppend: (rows) => { for (const r of rows) log.set(r.uid, { ...r, recipient_workspace: '/ws/alpha' }) },
          persistUpdate: (rows) => { for (const r of rows) Object.assign(log.get(r.uid)!, r) },
        })
        wait(NOTICE_SENDER)
        m.unregisterPane('p2', undefined, true)
        expect(lost).toEqual([['p2', 'helper', true]])
        await otherWindow([...log.values()])
        expect(delivered).toEqual([])
        m.unregisterPane('p2', undefined, true)
        expect(lost).toHaveLength(1)
      })

      it('is not said when the other window takes it up', async () => {
        const row = wait(NOTICE_SENDER)
        await otherWindow([{
          uid: row.uid, status: 'queued', sender: NOTICE_SENDER, recipient: 'helper', content: TASK, created_at: row.createdAt, recipient_workspace: '/ws/alpha', envelope_flags: 'opening',
        } as PersistedMessageRow])
        expect(delivered.filter((d) => d.text.includes(TASK))).toHaveLength(1)
        m.unregisterPane('p2')
        expect(lost).toEqual([])
      })

      it('is not said for one that is just going in', async () => {
        wait(NOTICE_SENDER)
        const gate = openGate()
        idlePanes.add('p2')
        m.pump()
        await flush()
        m.unregisterPane('p2')
        gate.resolve(true)
        await flush()
        expect(lost).toEqual([])
      })

      it('is not sent to a later pane as well, once the user was asked to give it again', () => {
        wait(NOTICE_SENDER)
        exited.add('p2')
        m.pump()
        expect(lost).toHaveLength(1)
        expect(m.handOverFailed('helper', 'p3')).toBe(0)
        expect(m.openingWaits('p3')).toBe(false)
      })

      it('goes to the pane that takes over when the user was not told of it', async () => {
        wait(NOTICE_SENDER)
        notified = false // Navide in front, the pane muted, or notifications off
        exited.add('p2')
        m.pump()
        expect(m.handOverFailed('helper', 'p3')).toBe(1)
        for (let i = 0; i < 3; i++) { m.pump(); await flush(); clock += 10_000 }
        expect(delivered.filter((d) => d.paneId === 'p3' && d.text.includes(TASK))).toHaveLength(1)
      })
    })

    it('is not doubled by whoever opened the pane, who hears that it waits', async () => {
      const first = wait()
      const again = m.sendMessage('lead', 'helper', ` ${TASK}\n`)
      expect([first.status, again.status]).toEqual(['queued', 'cancelled'])
      expect(await open()).toHaveLength(1)
      const told = delivered.filter((d) => d.paneId === 'p1').map((d) => d.text)
      expect(told).toHaveLength(1)
      expect(told[0]).toMatch(/already waits.*do not send it again/)
    })

    it('is not doubled while it is going in', async () => {
      wait()
      const gate = openGate()
      idlePanes.add('p2')
      m.pump()
      await flush()
      expect(m.sendMessage('lead', 'helper', TASK).status).toBe('cancelled')
      deliverGate = null
      gate.resolve(true)
      await flush()
      expect(await open()).toHaveLength(1)
    })

    it('leaves the same words from anyone else alone, and the order as it was', async () => {
      const first = wait()
      const theirs = m.sendMessage('other', 'helper', TASK)
      inbound('beta/lead', TASK)
      inbound('telegram:neil', TASK, { external: true })
      expect([first.status, theirs.status]).toEqual(['queued', 'queued'])
      const got = await open()
      expect(got).toHaveLength(4)
      expect(got[0]).toBe(`${TASK}\n\n(report back)`)
      expect(got.filter((text) => text.includes('from: other'))).toHaveLength(1)
    })

    it('keeps its own place when anyone else sent the same words first', async () => {
      m.registerPane('p3', 'claude', 'other')
      m.registerPane('p2', 'antigravity', 'helper')
      idlePanes = new Set()
      m.sendMessage('other', 'helper', TASK)
      expect(wait().status).toBe('queued')
      const got = await open()
      expect(got).toHaveLength(2)
      expect(got[0]).toBe(`${TASK}\n\n(report back)`)
    })

    it('opened from outside, is not doubled by what outside sends', async () => {
      wait(NOTICE_SENDER)
      inbound('mcp-client', TASK, { external: true })
      expect(reports).toEqual([{ msgKey: `k-mcp-client-${TASK}`, ok: false, reason: expect.objectContaining({ params: expect.anything() }) }])
      expect(JSON.stringify(reports[0].reason)).toContain('do not send it again')
      expect(await open()).toHaveLength(1)
    })

    it('goes along to another window: first there too, and word for word', async () => {
      wait()
      m.sendMessage('other', 'helper', 'something else')
      const rows = m.messages.value.filter((x) => x.to === 'helper').reverse().map((x) => ({
        uid: x.uid, status: 'queued', sender: x.from, recipient: x.to, content: x.content, created_at: x.createdAt, recipient_workspace: '/ws/alpha', envelope_flags: x.envelopeFlags,
      }))
      _resetMessagingForTest()
      m = useAgentMessaging()
      m.configureMessaging(deps)
      m.registerPane('p2', 'antigravity', 'helper', '/ws/alpha')
      m.hydrateLog(rows as unknown as Parameters<typeof m.hydrateLog>[0])
      expect(m.openingWaits('p2')).toBe(true)
      const got = await open()
      expect(got).toHaveLength(2)
      expect(got[0]).toBe(renderSpawnKickoff(TASK, 'lead'))
      expect(got[1]).toContain('something else')
    })

    it.each(['going in', 'reserved for a reader'])('read back from the log behind a message that is just %s: neither is lost', async (how) => {
      m.registerPane('p2', 'antigravity', 'helper', '/ws/alpha')
      idlePanes = new Set(['p2'])
      const gate = openGate()
      if (how === 'going in') {
        inbound('beta/other', 'something new')
        m.pump()
        await flush()
      } else {
        idlePanes.clear()
        inbound('beta/other', 'something new')
        expect(m.reserveIncoming('p2', [m.messages.value[0].uid])).toHaveLength(1)
      }
      m.hydrateLog([{
        uid: 'old-1', status: 'queued', sender: 'lead', recipient: 'helper', content: TASK, created_at: clock - 1_000, recipient_workspace: '/ws/alpha', envelope_flags: 'opening',
      }] as unknown as Parameters<typeof m.hydrateLog>[0])
      expect(m.openingWaits('p2')).toBe(true)
      deliverGate = null
      gate.resolve(true)
      // The reader never got it: it goes in by typing, in its own place.
      if (how !== 'going in') m.settleIncomingRead('p2', [m.messages.value.find((x) => x.content === 'something new')!.uid], false)
      await flush()
      const got = await open()
      expect(got).toHaveLength(2)
      expect(got[0]).toContain('something new')
      expect(got[1]).toBe(renderSpawnKickoff(TASK, 'lead'))
      expect(m.openingWaits('p2')).toBe(false)
    })

    it('goes along to the pane that takes its queue, and is gone with a close, a cancel or once in', async () => {
      const first = wait()
      expect([m.openingWaits('p2'), m.openingWaits('p1')]).toEqual([true, false])
      m.registerPane('p4', 'antigravity', 'again')
      m.handOverQueue('p2', 'p4')
      expect([m.openingWaits('p2'), m.openingWaits('p4')]).toEqual([false, true])
      m.cancelMessage(first.id)
      expect(m.openingWaits('p4')).toBe(false)
      m.unregisterPane('p2')
      wait()
      m.unregisterPane('p2')
      expect(m.openingWaits('p2')).toBe(false)
      wait()
      await open()
      expect(m.openingWaits('p2')).toBe(false)
    })
  })
})
