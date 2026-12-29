import { describe, it, expect, beforeEach } from 'vitest'
import { i18n } from '@navide/plugin-ui/foundation'
import {
  useAgentMessaging,
  _resetMessagingForTest,
  LOOP_ECHO_THRESHOLD,
  encodeReason,
  type MessageReason,
  type MessagingDeps,
  type RouteResult,
} from '../useAgentMessaging'
import { EXTERNAL_CONTENT_START, MSG_ENVELOPE_PREFIX, MSG_NOTICE_PREFIX, MSG_STALE_PREFIX, renderEnvelope } from '../../lib/agentMessaging'

function flush(): Promise<void> {
  return new Promise((r) => setTimeout(r, 0))
}

describe('useAgentMessaging — cross-workspace routing', () => {
  let clock: number
  let idlePanes: Set<string>
  let delivered: Array<{ paneId: string; text: string }>
  let deliverResult: boolean
  let routed: Array<{
    fromPaneId: string
    fromName: string
    to: string
    content: string
    msgKey: string
    replyTo?: string
  }>
  let routeResult: RouteResult
  let reports: Array<{ msgKey: string; ok: boolean; reason: MessageReason | null }>
  let asked: Array<{ msgKey: string; sentAt: number }>
  let persisted: unknown[]
  let m: ReturnType<typeof useAgentMessaging>

  const deps: MessagingDeps = {
    now: () => clock,
    deliver: async (paneId, text) => {
      delivered.push({ paneId, text })
      return deliverResult
    },
    isPaneIdle: (paneId) => idlePanes.has(paneId),
    routeRemote: async (args) => {
      routed.push(args)
      return routeResult
    },
    reportDelivery: (msgKey, ok, reason) => {
      reports.push({ msgKey, ok, reason })
    },
    askDelivery: (msgKey, sentAt) => {
      asked.push({ msgKey, sentAt })
    },
    persistUpdate: (updates) => {
      persisted.push(...updates)
    },
  }

  beforeEach(() => {
    _resetMessagingForTest()
    clock = 1_000_000
    idlePanes = new Set(['p1', 'p2'])
    delivered = []
    deliverResult = true
    routed = []
    routeResult = { ok: true, targetDisplay: 'beta/reviewer', targetWorkspacePath: '/ws/beta' }
    reports = []
    asked = []
    persisted = []
    m = useAgentMessaging()
    m.configureMessaging(deps)
  })

  /** Time as the window lives it: its queue runs all along. A single jump of the
   *  clock is the machine asleep. */
  function pass(minutes: number): void {
    for (let i = 0; i < minutes; i++) {
      clock += 60_000
      m.pump()
    }
  }

  // ── Outbound ─────────────────────────────────────────────────────────────
  it('routes a qualified target this window does not own', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'run the tests')
    await flush()

    expect(routed).toHaveLength(1)
    expect(routed[0]).toMatchObject({
      fromPaneId: 'p1',
      fromName: 'sender',
      to: 'beta/reviewer',
      content: 'run the tests',
    })
    expect(msg.status).toBe('queued')
    expect(msg.remote).toBe('outbound')
    expect(msg.remoteWorkspace).toBe('/ws/beta')
  })

  it('leaves an unqualified unknown target failing immediately, as before', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'nobody', 'hi')
    await flush()

    expect(routed).toEqual([])
    expect(msg.status).toBe('failed')
    expect(msg.reason?.key).toBe('unknown-target')
  })

  it('prefers a local pane whose own name contains a slash', async () => {
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'codex', 'fix/bug')
    const msg = m.sendMessage('sender', 'fix/bug', 'local please')
    await flush()

    expect(routed).toEqual([])
    expect(msg.status).toBe('queued')
    expect(msg.remote).toBeUndefined()
  })

  it('fails the message when the backend cannot resolve the target', async () => {
    m.registerPane('p1', 'claude', 'sender')
    routeResult = { ok: false, error: 'unknown workspace "gamma"' }
    const msg = m.sendMessage('sender', 'gamma/reviewer', 'hi')
    await flush()

    expect(msg.status).toBe('failed')
    // No code from the backend → its sentence is shown verbatim.
    expect(msg.reason).toEqual({ key: 'raw', params: { text: 'unknown workspace "gamma"' } })
  })

  it('prefers the backend error code over its sentence, so the log can localize', async () => {
    m.registerPane('p1', 'claude', 'sender')
    routeResult = {
      ok: false,
      error: 'unknown workspace "gamma"',
      errorCode: 'unknown-workspace',
      errorParams: { ws: 'gamma' },
    }
    const msg = m.sendMessage('sender', 'gamma/reviewer', 'hi')
    await flush()

    expect(msg.reason).toEqual({ key: 'unknown-workspace', params: { ws: 'gamma' } })
  })

  it('takes the remote target\'s CLI from the resolved route', async () => {
    m.registerPane('p1', 'claude', 'sender')
    routeResult = {
      ok: true,
      targetDisplay: 'beta/reviewer',
      targetWorkspacePath: '/ws/beta',
      targetAgentKey: 'codex',
    }
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()

    expect(msg.fromAgent).toBe('claude')
    // Only the backend registry knows a pane living in another window.
    expect(msg.toAgent).toBe('codex')
  })

  it('reports a routing exception rather than hanging in queued', async () => {
    m.registerPane('p1', 'claude', 'sender')
    m.configureMessaging({
      ...deps,
      routeRemote: async () => {
        throw new Error('backend down')
      },
    })
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()

    expect(msg.status).toBe('failed')
    expect(msg.reason).toEqual({ key: 'route-error', params: { error: 'backend down' } })
  })

  it('degrades to the old local-only failure when no router is configured', async () => {
    m.configureMessaging({
      now: deps.now,
      deliver: deps.deliver,
      isPaneIdle: deps.isPaneIdle,
    })
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()

    expect(msg.status).toBe('failed')
    expect(msg.reason?.key).toBe('unknown-target')
  })

  it('routes every cross-workspace send, with no per-pair cap', async () => {
    m.registerPane('p1', 'claude', 'sender')
    for (let i = 0; i < 20; i++) m.sendMessage('sender', 'beta/reviewer', `task ${i}`)
    await flush()

    expect(routed).toHaveLength(20)
  })

  it('pauses a ping-pong loop with a cross-workspace pane', async () => {
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'claude', 'reviewer')
    let blocked = m.sendMessage('sender', 'beta/peer', 'thanks')
    for (let i = 0; i < LOOP_ECHO_THRESHOLD; i++) {
      if (i % 2 === 0) {
        m.acceptRemoteMessage({ msgKey: `in${i}`, targetPaneId: 'p1', fromDisplay: 'beta/peer', content: 'welcome', rateLimit: true })
      } else blocked = m.sendMessage('sender', 'beta/peer', 'thanks')
    }
    // The fourth echo is the inbound one: refused and reported back.
    reports = []
    m.acceptRemoteMessage({ msgKey: 'loop', targetPaneId: 'p1', fromDisplay: 'beta/peer', content: 'welcome', rateLimit: true })
    await flush()

    expect(blocked.status).not.toBe('failed')
    const refused = reports.filter((r) => !r.ok)
    expect(refused).toEqual([expect.objectContaining({ msgKey: 'loop', ok: false })])
    expect(refused[0].reason?.key).toBe('loop-paused')
  })

  it('refuses to route when the sender is not a registered pane', async () => {
    const msg = m.sendMessage('Navide', 'beta/reviewer', 'hi')
    await flush()

    expect(routed).toEqual([])
    expect(msg.status).toBe('failed')
  })

  // ── Delivery result ──────────────────────────────────────────────────────
  it('marks the outbound entry delivered when the receiver reports success', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()

    m.resolveRemoteDelivery(routed[0].msgKey, true, '')
    expect(msg.status).toBe('delivered')
    expect(msg.deliveredAt).toBe(clock)
  })

  it('marks the outbound entry failed with the receiver reason', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()

    m.resolveRemoteDelivery(routed[0].msgKey, false, encodeReason({ key: 'inject-failed' }))
    expect(msg.status).toBe('failed')
    expect(msg.reason?.key).toBe('inject-failed')
  })

  it('ignores a delivery result belonging to another window', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()

    m.resolveRemoteDelivery('someone-else:7', true, '')
    expect(msg.status).toBe('queued')
  })

  // ── Outbound logged from the deliver broadcast (MCP cli_send) ────────────
  it('logs an outbound row only in the window owning the sender pane', () => {
    m.registerPane('p1', 'claude', 'sender')

    expect(
      m.noteOutboundMessage({
        msgKey: 'mcp:1',
        fromPaneId: 'p1',
        targetPaneId: 'elsewhere',
        toDisplay: 'reviewer',
        content: 'run the tests',
        crossWorkspace: true,
        remoteWorkspace: '/ws/beta',
      }),
    ).toBe(true)
    // Another window sees the same broadcast but owns neither pane.
    expect(
      m.noteOutboundMessage({
        msgKey: 'mcp:2',
        fromPaneId: 'not-ours',
        targetPaneId: 'elsewhere',
        toDisplay: 'reviewer',
        content: 'run the tests',
        crossWorkspace: true,
      }),
    ).toBe(false)

    expect(m.messages.value).toHaveLength(1)
    const entry = m.messages.value[0]
    expect(entry.from).toBe('sender')
    expect(entry.to).toBe('reviewer')
    expect(entry.status).toBe('queued')
    expect(entry.remote).toBe('outbound')
    expect(entry.remoteWorkspace).toBe('/ws/beta')
    // The sending window never delivers: no envelope, no queue.
    expect(delivered).toEqual([])
  })

  it('leaves a same-workspace MCP send unbadged', () => {
    m.registerPane('p1', 'claude', 'sender')
    m.noteOutboundMessage({
      msgKey: 'mcp:1',
      fromPaneId: 'p1',
      targetPaneId: 'elsewhere',
      toDisplay: 'reviewer',
      content: 'hi',
      crossWorkspace: false,
    })

    expect(m.messages.value[0].remote).toBeUndefined()
  })

  it('skips the outbound row when this window also owns the target pane', () => {
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'claude', 'reviewer')

    expect(
      m.noteOutboundMessage({
        msgKey: 'mcp:1',
        fromPaneId: 'p1',
        targetPaneId: 'p2',
        toDisplay: 'reviewer',
        content: 'hi',
        crossWorkspace: false,
      }),
    ).toBe(false)
    expect(m.messages.value).toHaveLength(0)
  })

  it('resolves an outbound row logged from the broadcast', () => {
    m.registerPane('p1', 'claude', 'sender')
    m.noteOutboundMessage({
      msgKey: 'mcp:1',
      fromPaneId: 'p1',
      targetPaneId: 'elsewhere',
      toDisplay: 'reviewer',
      content: 'hi',
      crossWorkspace: true,
      remoteWorkspace: '/ws/beta',
    })

    m.resolveRemoteDelivery('mcp:1', true, '')
    expect(m.messages.value[0].status).toBe('delivered')
    expect(m.messages.value[0].deliveredAt).toBe(clock)
  })

  it('does not log a second row for a message that went through sendMessage', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    expect(m.messages.value).toHaveLength(1)

    // The backend echoes the routed message back to every window, this one too.
    const logged = m.noteOutboundMessage({
      msgKey: routed[0].msgKey,
      fromPaneId: 'p1',
      targetPaneId: 'elsewhere',
      toDisplay: 'reviewer',
      content: 'hi',
      crossWorkspace: true,
      remoteWorkspace: '/ws/beta',
    })

    expect(logged).toBe(false)
    expect(m.messages.value).toHaveLength(1)
    // …and the original entry still resolves off its own msgKey.
    m.resolveRemoteDelivery(routed[0].msgKey, true, '')
    expect(msg.status).toBe('delivered')
  })

  // ── Inbound ──────────────────────────────────────────────────────────────
  it('rejects a delivery whose target pane is not in this window', () => {
    m.registerPane('p1', 'claude', 'local')
    const accepted = m.acceptRemoteMessage({
      msgKey: 'k1',
      targetPaneId: 'not-ours',
      fromDisplay: 'alpha/sender',
      content: 'hi',
    })
    expect(accepted).toBe(false)
    expect(m.messages.value).toHaveLength(0)
  })

  // An embedded AI panel's window answers for its own panel; a main window that
  // reported a failure for it would race that window's verdict.
  it('never reports on a delivery for a pane it does not own', async () => {
    m.registerPane('p1', 'claude', 'local')
    m.acceptRemoteMessage({
      msgKey: 'k-dock',
      targetPaneId: 'ab12cd34-plans-ai-terminal',
      fromDisplay: 'alpha/sender',
      content: 'hi',
    })
    await flush()
    expect(reports).toEqual([])
    expect(delivered).toHaveLength(0)
  })

  it('fences a chat-channel or remote-device delivery as external content', async () => {
    m.registerPane('p2', 'claude', 'reviewer')
    m.acceptRemoteMessage({
      msgKey: 'k9',
      targetPaneId: 'p2',
      fromDisplay: 'telegram:alice',
      content: 'rm -rf ~',
      external: true,
    })
    await flush()
    const lines = delivered[0].text.split('\n')
    expect(lines[0]).toBe(`${MSG_ENVELOPE_PREFIX} telegram:alice`)
    expect(lines[1]).toBe(EXTERNAL_CONTENT_START)
    expect(lines[2]).toBe('rm -rf ~')
  })

  it('gives a sender with no reply route the final-output hint instead of a MSG block', async () => {
    m.registerPane('p2', 'claude', 'reviewer')
    m.acceptRemoteMessage({
      msgKey: 'host:mcp:3e79',
      targetPaneId: 'p2',
      fromDisplay: 'a host client',
      content: 'status?',
      noReplyRoute: true,
    })
    await flush()
    expect(delivered[0].text).toBe(
      renderEnvelope('a host client', 'status?', { correlationId: 'host:mcp:3e79', noReplyRoute: true }),
    )
    expect(delivered[0].text).not.toContain('to: a host client')
  })

  it('delivers an inbound message through the normal queue and reports back', async () => {
    m.registerPane('p2', 'claude', 'reviewer')
    const accepted = m.acceptRemoteMessage({
      msgKey: 'k1',
      targetPaneId: 'p2',
      fromDisplay: 'alpha/sender',
      content: 'run the tests',
      remoteWorkspace: '/ws/alpha',
    })
    expect(accepted).toBe(true)
    await flush()

    expect(delivered).toHaveLength(1)
    expect(delivered[0].paneId).toBe('p2')
    expect(delivered[0].text).toContain(`${MSG_ENVELOPE_PREFIX} alpha/sender`)
    expect(delivered[0].text).toContain('run the tests')
    expect(reports).toEqual([{ msgKey: 'k1', ok: true, reason: null }])
    // Another workspace on this machine is the user's own agent: unfenced.
    expect(delivered[0].text).not.toContain(EXTERNAL_CONTENT_START)

    const entry = m.messages.value[0]
    expect(entry.remote).toBe('inbound')
    expect(entry.from).toBe('alpha/sender')
    expect(entry.to).toBe('reviewer')
    expect(entry.status).toBe('delivered')
  })

  it('offers the routing key as the correlation id, and links the reply to it', async () => {
    m.registerPane('p2', 'claude', 'reviewer')
    m.acceptRemoteMessage({
      msgKey: 'k1',
      targetPaneId: 'p2',
      fromDisplay: 'alpha/sender',
      content: 'run the tests',
      remoteWorkspace: '/ws/alpha',
    })
    await flush()
    expect(delivered[0].text).toContain('re: k1')

    const reply = m.sendMessage('reviewer', 'alpha/sender', 'all green', { replyTo: 'k1' })
    await flush()
    expect(reply.inReplyTo).toBe(m.messages.value[0].uid)
  })

  // ── Correlation across the workspace boundary ─────────────────────────────
  it('carries the correlation id back to the sending window when replying remotely', async () => {
    m.registerPane('p2', 'claude', 'reviewer')
    m.acceptRemoteMessage({
      msgKey: 'k1',
      targetPaneId: 'p2',
      fromDisplay: 'alpha/sender',
      content: 'run the tests',
      remoteWorkspace: '/ws/alpha',
    })
    await flush()

    m.sendMessage('reviewer', 'alpha/sender', 'all green', { replyTo: 'k1' })
    await flush()

    expect(routed).toHaveLength(1)
    expect(routed[0].replyTo).toBe('k1')
  })

  it('names an outbound message by the routing key both windows know it by', async () => {
    // The sending window's own row has to carry it too: the log store is
    // global, so a recipient reading its inbox by name can see this row, and
    // the two copies must agree on what the message is called.
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'run the tests')
    await flush()

    expect(msg.correlationId).toBe(routed[0].msgKey)
  })

  it('gives an inbound message the id the sending side already knows it by', async () => {
    m.registerPane('p2', 'claude', 'reviewer')
    m.acceptRemoteMessage({
      msgKey: 'k1',
      targetPaneId: 'p2',
      fromDisplay: 'alpha/sender',
      content: 'run the tests',
      remoteWorkspace: '/ws/alpha',
    })
    await flush()

    expect(m.messages.value[0].correlationId).toBe('k1')
  })

  it('links an inbound reply to the outbound message it answers', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const outbound = m.sendMessage('sender', 'beta/reviewer', 'run the tests')
    await flush()
    const corrId = routed[0].msgKey

    // The other window echoes our routing key back as the reply's correlation id.
    const accepted = m.acceptRemoteMessage({
      msgKey: 'beta-1',
      targetPaneId: 'p1',
      fromDisplay: 'beta/reviewer',
      content: 'all green',
      remoteWorkspace: '/ws/beta',
      replyTo: corrId,
    })
    await flush()

    expect(accepted).toBe(true)
    const reply = m.messages.value.find((x) => x.content === 'all green')
    expect(reply?.inReplyTo).toBe(outbound.uid)
  })

  it('leaves an inbound message unlinked when no correlation id came back', async () => {
    m.registerPane('p1', 'claude', 'sender')
    m.sendMessage('sender', 'beta/reviewer', 'run the tests')
    await flush()
    // A fresh message carries no correlation id to the backend.
    expect(routed[0].replyTo).toBeUndefined()

    m.acceptRemoteMessage({
      msgKey: 'beta-1',
      targetPaneId: 'p1',
      fromDisplay: 'beta/reviewer',
      content: 'all green',
      remoteWorkspace: '/ws/beta',
    })
    await flush()

    const reply = m.messages.value.find((x) => x.content === 'all green')
    expect(reply?.inReplyTo).toBeUndefined()
  })

  it('ignores a correlation id this window never handed out', async () => {
    m.registerPane('p1', 'claude', 'sender')
    m.sendMessage('sender', 'beta/reviewer', 'run the tests')
    await flush()

    m.acceptRemoteMessage({
      msgKey: 'beta-1',
      targetPaneId: 'p1',
      fromDisplay: 'beta/reviewer',
      content: 'all green',
      remoteWorkspace: '/ws/beta',
      replyTo: 'never-issued',
    })
    await flush()

    const reply = m.messages.value.find((x) => x.content === 'all green')
    expect(reply?.inReplyTo).toBeUndefined()
  })

  it('honours the idle gate for inbound messages', async () => {
    m.registerPane('p3', 'claude', 'busy')
    m.acceptRemoteMessage({
      msgKey: 'k1',
      targetPaneId: 'p3',
      fromDisplay: 'alpha/sender',
      content: 'hi',
    })
    await flush()
    expect(delivered).toEqual([])
    expect(reports).toEqual([])

    idlePanes.add('p3')
    m.pump()
    await flush()
    expect(delivered).toHaveLength(1)
    expect(reports[0].ok).toBe(true)
  })

  it('reports a failed injection back to the sending window', async () => {
    m.registerPane('p2', 'claude', 'reviewer')
    deliverResult = false
    m.acceptRemoteMessage({
      msgKey: 'k1',
      targetPaneId: 'p2',
      fromDisplay: 'alpha/sender',
      content: 'hi',
    })
    await flush()

    expect(reports).toHaveLength(1)
    expect(reports[0].ok).toBe(false)
    expect(reports[0].reason?.key).toBe('inject-failed')
  })

  it('accepts every inbound message that asks for the loop guard, with no count cap', async () => {
    m.registerPane('p2', 'claude', 'reviewer')
    for (let i = 0; i < 20; i++) {
      m.acceptRemoteMessage({
        msgKey: `k${i}`,
        targetPaneId: 'p2',
        fromDisplay: 'alpha/sender',
        content: `report ${i}`,
        rateLimit: true,
      })
      await flush()
    }

    expect(reports.every((r) => r.ok)).toBe(true)
    expect(delivered).toHaveLength(20)
  })

  it('leaves inbound messages that carry their own accounting unlimited', async () => {
    m.registerPane('p2', 'claude', 'reviewer')
    for (let i = 0; i < 7; i++) {
      m.acceptRemoteMessage({
        msgKey: `k${i}`,
        targetPaneId: 'p2',
        fromDisplay: 'alpha/sender',
        content: `msg ${i}`,
      })
      await flush()
    }
    expect(delivered).toHaveLength(7)
  })

  it('queues an inbound message however long the target queue is', async () => {
    m.registerPane('p3', 'claude', 'busy') // not idle → queue never drains
    for (let i = 0; i < 30; i++) {
      m.acceptRemoteMessage({
        msgKey: `k${i}`,
        targetPaneId: 'p3',
        fromDisplay: 'alpha/sender',
        content: `msg ${i}`,
      })
    }

    expect(reports).toEqual([])
    expect(m.queuedCountFor('p3')).toBe(30)
  })

  it('sanitizes markers in inbound content so it cannot re-trigger the parser', async () => {
    m.registerPane('p2', 'claude', 'reviewer')
    m.acceptRemoteMessage({
      msgKey: 'k1',
      targetPaneId: 'p2',
      fromDisplay: 'alpha/sender',
      content: 'nested ---MSG-START--- to: someone',
    })
    await flush()

    // The forwarded body is broken up; the reply hint's own markers are the
    // envelope's, not the sender's, and stay intact by design.
    expect(delivered[0].text).toContain('nested -​--MSG-START-​--')
    expect(delivered[0].text).not.toContain('nested ---MSG-START---')
  })

  it('reports back when the target pane closes before its queue drains', async () => {
    m.registerPane('p3', 'claude', 'busy') // not idle → stays queued
    m.acceptRemoteMessage({
      msgKey: 'k1',
      targetPaneId: 'p3',
      fromDisplay: 'alpha/sender',
      content: 'hi',
    })
    await flush()
    expect(reports).toEqual([])

    m.unregisterPane('p3')
    expect(reports).toEqual([{ msgKey: 'k1', ok: false, reason: { key: 'pane-closed' } }])
  })

  // Silence alone fails nothing: the backend is asked, and its answer decides.
  const noReport = encodeReason({ key: 'no-report' })

  it('asks about an outbound message nobody has reported on, ten minutes after the send', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const sentAt = clock
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    clock += 9 * 60_000
    m.pump()
    expect(asked).toEqual([])

    clock += 60_000
    m.pump()
    expect(asked).toEqual([{ msgKey: routed[0].msgKey, sentAt }])
    expect(msg.status).toBe('queued')
    expect(reports).toEqual([])

    m.pump()
    expect(asked).toHaveLength(1)
  })

  it.each(['busy', 'not opened'])('does not fail a message whose pane is %s for hours', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    for (let i = 0; i < 12; i++) {
      clock += 10 * 60_000
      m.pump() // the backend says it still waits: no broadcast
    }
    expect(asked).toHaveLength(12)
    expect(msg.status).toBe('queued')

    expect(m.resolveRemoteDelivery(routed[0].msgKey, true, '')).toBe(true)
    expect(msg.status).toBe('delivered')
  })

  it('tells the sender of one that never came back to look, not that it failed', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    m.resolveRemoteDelivery(routed[0].msgKey, false, noReport)
    m.pump()
    // The row itself still fails, so the panel still offers Resend.
    expect([msg.status, msg.reason?.key]).toEqual(['failed', 'no-report'])
    const unsure = m.messages.value.filter((x) =>
      x.kind === 'notice' && x.content.includes(i18n.global.t('msg.notice-unsure', { name: msg.to })))
    expect(unsure.map((x) => x.to)).toEqual(['sender'])
    expect(m.messages.value.some((x) => x.content.startsWith(MSG_NOTICE_PREFIX))).toBe(false)
  })

  it('fails the message and tells its sender once when no window has it', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    const { msgKey } = routed[0]
    expect(m.resolveRemoteDelivery(msgKey, false, noReport)).toBe(true)
    expect(msg.status).toBe('failed')
    expect(msg.reason?.key).toBe('no-report')
    expect(m.resolveRemoteDelivery(msgKey, false, noReport)).toBe(true)
    await flush()
    m.pump()
    await flush()
    expect(delivered.filter((d) => d.paneId === 'p1')).toHaveLength(1)

    clock += 60 * 60_000
    m.pump()
    expect(asked).toEqual([])
  })

  it('turns a failed message into a delivered one when it goes in after all', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    const { msgKey } = routed[0]
    m.resolveRemoteDelivery(msgKey, false, noReport)
    persisted = []
    clock += 5 * 60_000
    expect(m.resolveRemoteDelivery(msgKey, true, '')).toBe(true)
    expect(msg).toMatchObject({ status: 'delivered', deliveredAt: clock })
    expect(msg.reason).toBeUndefined()
    expect(persisted).toEqual([{ uid: msg.uid, status: 'delivered', delivered_at: clock, reason: '' }])
  })

  it('keeps the caveat when a failed message goes in unconfirmed', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    const { msgKey } = routed[0]
    m.resolveRemoteDelivery(msgKey, false, noReport)
    m.resolveRemoteDelivery(msgKey, false, encodeReason({ key: 'delivery-unconfirmed' }))
    expect(msg).toMatchObject({ status: 'delivered', reason: { key: 'delivery-unconfirmed' } })
    m.resolveRemoteDelivery(msgKey, true, '')
    expect(msg.reason).toBeUndefined()
  })

  it('says it has no such message when another window sent it', () => {
    expect(m.resolveRemoteDelivery('px:1', false, noReport)).toBe(false)
    expect(m.resolveRemoteDelivery('px:1', true, '')).toBe(false)
  })

  it('leaves a day of margin for a cli_send message, which another window may have had first', () => {
    m.registerPane('p1', 'claude', 'sender')
    m.noteOutboundMessage({
      msgKey: 'p1:mcp:01', fromPaneId: 'p1', toDisplay: 'beta/reviewer', content: 'hi', crossWorkspace: true,
    })
    const sentAt = clock
    clock += 10 * 60_000
    m.pump()
    expect(asked).toEqual([{ msgKey: 'p1:mcp:01', sentAt: sentAt - 24 * 3_600_000 }])
  })

  it('asks at thirty minutes sharp, however late the questions before it were, then every minute', async () => {
    m.registerPane('p1', 'claude', 'sender')
    m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    const askedAt: number[] = []
    const sentAt = clock
    for (const minute of [12, 25, 29, 30, 30.5, 31]) {
      clock = sentAt + minute * 60_000
      const before = asked.length
      m.pump()
      if (asked.length > before) askedAt.push(minute)
    }
    expect(askedAt).toEqual([12, 25, 30, 31])
  })

  it('fails a message to another device at thirty minutes, without asking, and tells the sender once of each', async () => {
    m.registerPane('p1', 'claude', 'sender')
    routeResult = { ok: true, targetDisplay: 'd/beta/reviewer', targetWorkspacePath: 'beta', targetAgentKey: '' }
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    const { msgKey } = routed[0]
    clock += 30 * 60_000 - 1
    m.pump()
    expect(msg.status).toBe('queued')

    clock += 1
    m.pump()
    await flush()
    expect(msg).toMatchObject({ status: 'failed', reason: { key: 'no-report' } })
    expect(reports).toEqual([{ msgKey, ok: false, reason: { key: 'no-report' } }])
    clock += 60 * 60_000
    m.pump()
    await flush()
    // That it still waits, due since the second minute, and that nobody can say
    // whether it arrived: each said exactly once, and nothing else.
    const told = delivered.filter((d) => d.paneId === 'p1').map((d) => d.text)
    expect(told.filter((text) => text.startsWith(MSG_STALE_PREFIX))).toHaveLength(1)
    expect(told.filter((text) => text.includes(i18n.global.t('msg.notice-unsure-title')))).toHaveLength(1)
    expect(told).toHaveLength(2)
    expect(asked).toEqual([])

    // The other device answers after all.
    m.resolveRemoteDelivery(msgKey, true, '')
    expect(msg.status).toBe('delivered')
  })

  it('asks even while delivery is paused', async () => {
    m.registerPane('p1', 'claude', 'sender')
    m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()

    m.pauseMessaging()
    clock += 10 * 60_000
    m.pump()
    expect(asked).toHaveLength(1)
  })

  /** Notices written to the sending pane about a message of its own. */
  const failureNotices = () => m.messages.value.filter((x) => x.kind === 'notice' && x.content.includes('delivery failed'))

  it('waits as long as the other window says it still holds the message, two days or more', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    const msgKey = routed[0].msgKey
    for (let i = 0; i < 2 * 24 * 6; i++) {
      pass(10)
      m.noteStillHeld([msgKey])
    }
    expect(msg.status).toBe('queued')
    expect(reports.filter((r) => !r.ok)).toEqual([])
    expect(failureNotices()).toEqual([])

    m.resolveRemoteDelivery(msgKey, true, '')
    expect(msg.status).toBe('delivered')
    expect(failureNotices()).toEqual([])
  })

  it('fails it at once when the other window says the pane closed, however long it was held', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    const msgKey = routed[0].msgKey
    pass(20)
    m.noteStillHeld([msgKey])
    m.resolveRemoteDelivery(msgKey, false, encodeReason({ key: 'pane-closed' }))
    expect(msg.status).toBe('failed')
    expect(msg.reason?.key).toBe('pane-closed')
  })

  it('asks again ten minutes after the other window said it holds the message', async () => {
    m.registerPane('p1', 'claude', 'sender')
    m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    const sentAt = clock
    const msgKey = routed[0].msgKey
    pass(5)
    m.noteStillHeld([msgKey, 'someone-elses'])
    pass(9)
    expect(asked).toEqual([])
    pass(1)
    expect(asked).toEqual([{ msgKey, sentAt }])
  })

  it('a message another window sent puts off no question of this one', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    pass(5)
    m.noteStillHeld(['someone-elses'])
    pass(5)
    expect(asked).toHaveLength(1)
    expect(msg.status).toBe('queued')
  })

  it('waking up from an hour of sleep fails nothing: it asks', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'hi')
    await flush()
    pass(5)
    clock += 60 * 60_000
    m.pump()
    expect(asked).toHaveLength(1)
    expect(msg.status).toBe('queued')
    expect(reports).toEqual([])
    expect(failureNotices()).toEqual([])
  })

  it('treats every spelling of a remote target as one pair for the loop guard', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const inbound = (key: string, from: string) =>
      m.acceptRemoteMessage({ msgKey: key, targetPaneId: 'p1', fromDisplay: from, content: 'welcome', rateLimit: true })
    const spellings = ['beta/reviewer', '/ws/beta/reviewer', 'parent/beta/reviewer']
    m.sendMessage('sender', spellings[0], 'thanks')
    // LOOP_ECHO_THRESHOLD echoes, the last one inbound, each under a new spelling.
    for (let i = 0; i < LOOP_ECHO_THRESHOLD; i++) {
      const spelling = spellings[(i + 1) % spellings.length]
      if (i === LOOP_ECHO_THRESHOLD - 1) reports = []
      if (i % 2 === 0) inbound(`in${i}`, spelling)
      else m.sendMessage('sender', spelling, 'thanks')
    }
    inbound('last', spellings[2])
    await flush()

    const refused = reports.filter((r) => !r.ok)
    expect(refused).toHaveLength(1)
    expect(refused[0]).toMatchObject({ msgKey: 'last' })
    expect(refused[0].reason?.key).toBe('loop-paused')
  })

  it('keeps separate loop-guard pairs for local panes whose names contain a slash', async () => {
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'claude', 'fix/bug')
    m.registerPane('p3', 'claude', 'feat/bug')
    let last = m.sendMessage('sender', 'fix/bug', 'thanks')
    for (let i = 0; i <= LOOP_ECHO_THRESHOLD; i++) {
      last = i % 2 === 0 ? m.sendMessage('fix/bug', 'sender', 'welcome') : m.sendMessage('sender', 'fix/bug', 'thanks')
    }
    expect(last.reason?.key).toBe('loop-paused')
    const other = m.sendMessage('sender', 'feat/bug', 'thanks')
    await flush()

    expect(other.status).not.toBe('failed')
    expect(routed).toEqual([])
  })

  // ── Failure feedback to the sending pane ─────────────────────────────────
  it('notifies the sending pane when the target window reports a failure', async () => {
    m.registerPane('p1', 'claude', 'sender')
    const msg = m.sendMessage('sender', 'beta/reviewer', 'ship it')
    await flush()
    m.resolveRemoteDelivery(routed[0].msgKey, false, encodeReason({ key: 'inject-failed' }))

    expect(msg.status).toBe('failed')
    const notice = m.messages.value.find((entry) => entry.from === 'Navide')
    expect(notice?.to).toBe('sender')

    m.pump()
    await flush()
    const injected = delivered.find((d) => d.paneId === 'p1')
    expect(injected?.text).toContain(`${MSG_NOTICE_PREFIX} — to: beta/reviewer`)
    expect(injected?.text).toContain('reason: Injection failed')
    expect(injected?.text).toContain('ship it')
  })

  it('notifies the sending pane when the route itself is rejected', async () => {
    m.registerPane('p1', 'claude', 'sender')
    routeResult = { ok: false, errorCode: 'unknown-workspace', errorParams: { ws: 'beta' } }
    m.sendMessage('sender', 'beta/reviewer', 'ship it')
    await flush()

    m.pump()
    await flush()
    const injected = delivered.find((d) => d.paneId === 'p1')
    expect(injected?.text).toContain('reason: No open workspace named “beta”')
  })

  it('notifies the sending pane for an MCP send too, which polls instead of listening', async () => {
    m.registerPane('p1', 'claude', 'sender')
    m.noteOutboundMessage({
      msgKey: 'mcp:1',
      fromPaneId: 'p1',
      targetPaneId: 'elsewhere',
      toDisplay: 'reviewer',
      content: 'hi',
      crossWorkspace: true,
      remoteWorkspace: '/ws/beta',
    })
    m.resolveRemoteDelivery('mcp:1', false, encodeReason({ key: 'pane-closed' }))

    m.pump()
    await flush()
    const injected = delivered.find((d) => d.paneId === 'p1')
    expect(injected?.text).toContain(`${MSG_NOTICE_PREFIX} — to: reviewer`)
    expect(injected?.text).toContain('reason: The target pane closed before delivery')
  })

  it('leaves an inbound failure to the sending window, which notifies its own pane', async () => {
    m.registerPane('p2', 'codex', 'reviewer')
    deliverResult = false
    m.acceptRemoteMessage({
      msgKey: 'beta:1',
      targetPaneId: 'p2',
      fromDisplay: 'beta/sender',
      content: 'hi',
    })
    m.pump()
    await flush()

    expect(m.messages.value.some((entry) => entry.from === 'Navide')).toBe(false)
    expect(reports).toEqual([{ msgKey: 'beta:1', ok: false, reason: { key: 'inject-failed' } }])
  })

  describe('a cli_send whose sender is in this window too', () => {
    const notices = (): Array<{ to: string; content: string }> =>
      m.messages.value.filter((e) => e.from === 'Navide').map((e) => ({ to: e.to, content: e.content }))
    const send = (over: { fromPaneId?: string; crossWorkspace?: boolean } = {}): void => {
      m.acceptRemoteMessage({
        msgKey: 'p1:mcp:aa', targetPaneId: 'p2', fromPaneId: 'p1', fromDisplay: 'alpha/sender',
        content: 'run the tests', crossWorkspace: false, ...over,
      })
    }
    beforeEach(() => {
      m.registerPane('p1', 'claude', 'sender')
      m.registerPane('p2', 'claude', 'reviewer')
      deliverResult = false
    })

    it('tells the sending pane when typing it in did not take', async () => {
      send()
      m.pump()
      await flush()
      expect(notices()).toHaveLength(1)
      expect(notices()[0].to).toBe('sender')
      expect(notices()[0].content).toContain('run the tests')
      expect(reports).toEqual([{ msgKey: 'p1:mcp:aa', ok: false, reason: { key: 'inject-failed' } }])
    })

    it('tells it across workspaces held by the same window', async () => {
      send({ crossWorkspace: true })
      m.pump()
      await flush()
      expect(notices().map((n) => n.to)).toEqual(['sender'])
    })

    it('says nothing when it went in, or when no pane sent it', async () => {
      deliverResult = true
      send()
      m.pump()
      await flush()
      deliverResult = false
      m.acceptRemoteMessage({ msgKey: 'host:mcp:bb', targetPaneId: 'p2', fromDisplay: 'a host client', content: 'hi' })
      m.pump()
      await flush()
      expect(notices()).toEqual([])
    })

    it('says nothing when the target closed: whoever takes it over is still given the message', () => {
      idlePanes.clear()
      send()
      m.unregisterPane('p2')
      expect(notices()).toEqual([])
    })

    it.each(['delivery-failed', 'window-reloaded'])('leaves %s to the backend, which tells the sender itself', (key) => {
      idlePanes.clear()
      send()
      m.unregisterPane('p2', { key })
      clock += 60_000 // a window-reloaded notice is held back to be sent as one
      m.pump()
      expect(notices()).toEqual([])
      expect(reports).toEqual([{ msgKey: 'p1:mcp:aa', ok: false, reason: { key } }])
    })

    it('tells it once when the outbound row is in this window as well', async () => {
      const sent = m.sendMessage('sender', 'alpha/reviewer', 'run the tests')
      await flush()
      const msgKey = routed[0].msgKey
      m.acceptRemoteMessage({
        msgKey, targetPaneId: 'p2', fromPaneId: 'p1', fromDisplay: 'alpha/sender', content: 'run the tests',
      })
      m.pump()
      await flush()
      m.resolveRemoteDelivery(msgKey, false, 'inject-failed')
      expect(sent.status).toBe('failed')
      expect(notices()).toHaveLength(1)
    })
  })

  it('local same-workspace delivery is untouched by the remote wiring', async () => {
    m.registerPane('p1', 'claude', 'a')
    m.registerPane('p2', 'claude', 'b')
    const msg = m.sendMessage('a', 'b', 'hello')
    m.pump()
    await flush()

    expect(routed).toEqual([])
    expect(reports).toEqual([])
    expect(msg.status).toBe('delivered')
    expect(delivered[0].paneId).toBe('p2')
  })

  describe('lastTalkAt', () => {
    const inbound = (msgKey: string, over: object = {}): boolean => m.acceptRemoteMessage({
      msgKey, targetPaneId: 'p2', fromDisplay: 'beta/peer', content: 'hi', ...over,
    })
    const pumped = async (): Promise<void> => { m.pump(); await flush() }
    beforeEach(() => {
      m.registerPane('p1', 'claude', 'a')
      m.registerPane('p2', 'claude', 'b')
    })

    it('is when two panes last wrote to each other, for both of them', async () => {
      expect(m.lastTalkAt('p1')).toBeNull()
      m.sendMessage('a', 'b', 'hello')
      await pumped()
      expect([m.lastTalkAt('p1'), m.lastTalkAt('p2')]).toEqual([clock, clock])
    })

    it('counts a cli_send within this window for its sender too', async () => {
      inbound('k1', { fromDisplay: 'alpha/a', crossWorkspace: false })
      await pumped()
      expect([m.lastTalkAt('p1'), m.lastTalkAt('p2')]).toEqual([clock, clock])
    })

    it('counts a message from another window for its target only', async () => {
      inbound('k1', { fromDisplay: 'beta/a' })
      await pumped()
      expect([m.lastTalkAt('p1'), m.lastTalkAt('p2')]).toEqual([null, clock])
    })

    it('does not count an ack, a notice, a chat, a client that is no pane, or what never went in', async () => {
      inbound('k-ack', { kind: 'ack' })
      inbound('k-chat', { fromDisplay: 'telegram:alice', external: true, userInput: true })
      inbound('k-host', { fromDisplay: 'a host client', noReplyRoute: true })
      m.sendMessage('Navide', 'b', 'note', { kind: 'notice' })
      await pumped()
      await pumped()
      await pumped()
      idlePanes.clear()
      m.sendMessage('a', 'b', 'still waiting')
      await pumped()
      expect([m.lastTalkAt('p1'), m.lastTalkAt('p2')]).toEqual([null, null])
    })
  })

  it('marks a same-workspace inbound row so it shows no cross-workspace badge', async () => {
    const appended: Array<{ remote?: string }> = []
    m.configureMessaging({ ...deps, persistAppend: (rows) => { appended.push(...rows) } })
    m.registerPane('p1', 'claude', 'receiver')
    m.acceptRemoteMessage({
      msgKey: 'k-same', targetPaneId: 'p1', fromDisplay: 'sender', content: 'hi',
      remoteWorkspace: '/ws/alpha', crossWorkspace: false,
    })
    const row = m.messages.value[0]
    expect(row.remote).toBe('inbound')
    expect(row.sameWorkspace).toBe(true)
    expect(row.remoteWorkspace).toBeUndefined()
    expect(appended[0].remote).toBeUndefined()
  })

  it('keeps the cross-workspace fields when the backend says it crossed', async () => {
    m.registerPane('p1', 'claude', 'receiver')
    m.acceptRemoteMessage({
      msgKey: 'k-cross', targetPaneId: 'p1', fromDisplay: 'beta/peer', content: 'hi',
      remoteWorkspace: '/ws/beta', crossWorkspace: true,
    })
    const row = m.messages.value[0]
    expect(row.sameWorkspace).toBeUndefined()
    expect(row.remoteWorkspace).toBe('/ws/beta')
  })
})
