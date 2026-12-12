import { describe, it, expect, beforeEach } from 'vitest'
import {
  useAgentMessaging,
  _resetMessagingForTest,
  isMidTurnReply,
  LOOP_ECHO_THRESHOLD,
  NOTICE_SENDER,
  type AgentMessage,
  type MessageReason,
  type MessagingDeps,
} from '../useAgentMessaging'

/**
 * drainForHook() is the delivery path that never types: a claude pane's Stop
 * hook asks what is queued for it, and the answer becomes the agent's next
 * instruction. What it must get right is which guards still apply (the ones
 * about whether a message may go out) versus which no longer do (the ones
 * about the input box), and that a message taken this way can never also be
 * injected.
 */
function flush(): Promise<void> {
  return new Promise((r) => setTimeout(r, 0))
}

describe('useAgentMessaging — Stop-hook drain', () => {
  let clock: number
  let idlePanes: Set<string>
  let delivered: Array<{ paneId: string; text: string }>
  let deliverGate: ((ok: boolean) => void) | null
  let reports: Array<{ msgKey: string; ok: boolean; reason: MessageReason | null }>
  let updates: Array<{ uid: string; status?: string }>
  let m: ReturnType<typeof useAgentMessaging>

  const deps: MessagingDeps = {
    now: () => clock,
    deliver: async (paneId, text) => {
      delivered.push({ paneId, text })
      if (deliverGate) return new Promise<boolean>((res) => { deliverGate = res })
      return true
    },
    isPaneIdle: (paneId) => idlePanes.has(paneId),
    reportDelivery: (msgKey, ok, reason) => {
      reports.push({ msgKey, ok, reason })
    },
    persistUpdate: (rows) => {
      updates.push(...rows)
    },
  }

  beforeEach(() => {
    _resetMessagingForTest()
    clock = 1_000_000
    idlePanes = new Set(['p1', 'p2'])
    delivered = []
    deliverGate = null
    reports = []
    updates = []
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'claude', 'target')
  })

  it('reserves the queued envelope, and settles it as delivered', () => {
    const msg = m.sendMessage('sender', 'target', 'run the suite')

    const envelope = m.drainForHook('p2')
    expect(envelope).toContain('run the suite')
    expect(envelope).toContain('from: sender')
    expect(msg.status).toBe('delivering')
    expect(msg.route).toBe('hook')

    m.settleHookDrain('p2', true)
    expect(msg.status).toBe('delivered')
    expect(msg.route).toBe('hook')
    expect(msg.deliveredAt).toBe(clock)
  })

  it('never types the message it handed over', async () => {
    // The whole point: the pane's input box is untouched, so the row must be
    // out of pump()'s reach both while reserved and once settled.
    m.sendMessage('sender', 'target', 'run the suite')

    m.drainForHook('p2')
    m.pump()
    await flush()
    expect(delivered).toEqual([])

    m.settleHookDrain('p2', true)
    m.pump()
    await flush()
    expect(delivered).toEqual([])
  })

  it('serves the queue in order, one message per hook', () => {
    m.sendMessage('sender', 'target', 'first')
    m.sendMessage('sender', 'target', 'second')

    expect(m.drainForHook('p2')).toContain('first')
    // Reserved: the next hook gets nothing until this one is settled.
    expect(m.drainForHook('p2')).toBeNull()
    m.settleHookDrain('p2', true)

    expect(m.drainForHook('p2')).toContain('second')
    m.settleHookDrain('p2', true)
    expect(m.drainForHook('p2')).toBeNull()
  })

  // ── The hook gave up before the answer reached it ─────────────────────────
  it('puts a message the hook never received back at the head of the queue', () => {
    const first = m.sendMessage('sender', 'target', 'first')
    m.sendMessage('sender', 'target', 'second')

    expect(m.drainForHook('p2')).toContain('first')
    m.settleHookDrain('p2', false)

    expect(first.status).toBe('queued')
    expect(first.route).toBeUndefined()
    expect(first.deliveredAt).toBeUndefined()
    // Still first in line, ahead of the one queued behind it.
    expect(m.drainForHook('p2')).toContain('first')
  })

  it('delivers a returned message the ordinary way on the next pump', async () => {
    const msg = m.sendMessage('sender', 'target', 'run the suite')
    m.drainForHook('p2')
    m.settleHookDrain('p2', false)

    m.pump()
    await flush()

    expect(delivered).toHaveLength(1)
    expect(delivered[0].paneId).toBe('p2')
    expect(delivered[0].text).toContain('run the suite')
    expect(msg.status).toBe('delivered')
    expect(msg.route).toBeUndefined()
  })

  it('tells the sending window nothing until the hand-over is confirmed', () => {
    idlePanes.clear()
    m.acceptRemoteMessage({
      msgKey: 'k-1',
      targetPaneId: 'p2',
      fromDisplay: 'beta/builder',
      content: 'rebased onto main',
      remoteWorkspace: '/ws/beta',
    })

    m.drainForHook('p2')
    expect(reports).toEqual([])

    m.settleHookDrain('p2', false)
    expect(reports).toEqual([])
  })

  it('restores the persisted row too, so a reload does not find it mid-flight', () => {
    const msg = m.sendMessage('sender', 'target', 'run the suite')
    m.drainForHook('p2')
    m.settleHookDrain('p2', false)

    expect(updates).toEqual([
      { uid: msg.uid, status: 'delivering' },
      { uid: msg.uid, status: 'queued' },
    ])
  })

  it('survives the pane closing while a message is reserved', () => {
    m.sendMessage('sender', 'target', 'run the suite')
    m.drainForHook('p2')
    m.unregisterPane('p2')

    expect(() => m.settleHookDrain('p2', true)).not.toThrow()
    expect(reports).toEqual([])
  })

  it('has nothing to say for a pane with an empty queue', () => {
    expect(m.drainForHook('p2')).toBeNull()
  })

  it('stays quiet while delivery is paused for the window', () => {
    const msg = m.sendMessage('sender', 'target', 'run the suite')
    m.pauseMessaging()

    expect(m.drainForHook('p2')).toBeNull()
    expect(msg.status).toBe('queued')
  })

  it('stays quiet while an injection into the same pane is still in flight', async () => {
    // A message being typed in right now has to finish first — handing a second
    // one to the agent mid-injection would interleave the two.
    deliverGate = () => {}
    m.sendMessage('sender', 'target', 'first')
    m.sendMessage('sender', 'target', 'second')
    m.pump()
    await flush()
    expect(delivered).toHaveLength(1)

    expect(m.drainForHook('p2')).toBeNull()
  })

  it('ignores the idle gate, which is the reason it exists', () => {
    // The pane is mid-turn by every measure the injection path uses — the turn
    // is ending right now, which is what the hook is reporting.
    idlePanes.clear()
    m.sendMessage('sender', 'target', 'run the suite')

    expect(m.drainForHook('p2')).toContain('run the suite')
  })

  it('keeps a message queued while a person\'s STOP still holds the pane', () => {
    // 0.2.39 Linux VM (stopuser): after a person pressed STOP, a background job
    // ending started a turn of Claude's own. Its Stop hook handed over a queued
    // cli_send 47 s later, while the typed path was still holding it for the
    // person to type. The hold is about waking an agent someone stopped on
    // purpose, so it applies however the message would arrive.
    let held = true
    m.configureMessaging({ ...deps, stopHeld: () => held })
    const msg = m.sendMessage('sender', 'target', 'PING')

    expect(m.drainForHook('p2')).toBeNull()
    expect(msg.status).toBe('queued')

    held = false
    expect(m.drainForHook('p2')).toContain('PING')
  })

  it('cannot produce a message the loop guard already refused', () => {
    // target opens, then the two repeat themselves until the guard trips on
    // sender's message — the LOOP_ECHO_THRESHOLD-th echo.
    let refused = m.sendMessage('target', 'sender', 'you are welcome')
    let toTarget = 0
    for (let i = 0; i <= LOOP_ECHO_THRESHOLD; i += 1) {
      if (i % 2 === 0) {
        refused = m.sendMessage('sender', 'target', 'thanks')
        if (refused.status === 'queued') toTarget += 1
      } else refused = m.sendMessage('target', 'sender', 'you are welcome')
    }

    expect(refused.status).toBe('failed')
    expect(refused.reason?.key).toBe('loop-paused')
    for (let i = 0; i < toTarget; i += 1) {
      expect(m.drainForHook('p2')).not.toBeNull()
      m.settleHookDrain('p2', true)
    }
    expect(m.drainForHook('p2')).toBeNull()
  })

  it('reports a cross-workspace message as delivered to the window that sent it', () => {
    // Mid-turn, so the arriving message waits instead of being injected at once
    // — the state a Stop hook then finds it in.
    idlePanes.clear()
    m.acceptRemoteMessage({
      msgKey: 'k-1',
      targetPaneId: 'p2',
      fromDisplay: 'beta/builder',
      content: 'rebased onto main',
      remoteWorkspace: '/ws/beta',
    })

    expect(m.drainForHook('p2')).toContain('rebased onto main')
    m.settleHookDrain('p2', true)
    expect(reports).toEqual([{ msgKey: 'k-1', ok: true, reason: null }])
  })

  it('mirrors the delivered status into the log store', () => {
    const msg = m.sendMessage('sender', 'target', 'run the suite')

    m.drainForHook('p2')
    m.settleHookDrain('p2', true)

    expect(updates).toContainEqual({
      uid: msg.uid,
      status: 'delivered',
      delivered_at: clock,
    })
  })
})

/**
 * Mid-turn delivery: a claude pane's PostToolUse hook asks for a reply to work
 * this pane sent out, and only that. Everything else in its queue keeps its
 * order and waits for the turn to end.
 */
describe('isMidTurnReply', () => {
  const original: AgentMessage = {
    id: 1, uid: 'b:1', from: 'lead', to: 'worker', content: 'do X', status: 'delivered', createdAt: 0,
  }
  const reply: AgentMessage = {
    id: 2, uid: 'b:2', from: 'worker', to: 'lead', content: 'X done', status: 'queued', createdAt: 1,
    inReplyTo: 'b:1',
  }

  it('takes a reply to a message this pane sent from this window', () => {
    expect(isMidTurnReply(reply, original, 'p-lead', 'lead')).toBe(true)
  })

  it('takes a routed reply to a message this pane sent by its routing key', () => {
    const routed = { ...original, from: 'Agent-Team/lead', correlationId: 'p-lead:mcp:ab12', remote: 'inbound' as const }
    const answer = { ...reply, correlationId: 'p-worker:mcp:cd34', remote: 'inbound' as const, envelopeFlags: 'routed' }
    expect(isMidTurnReply(answer, routed, 'p-lead', 'lead')).toBe(true)
  })

  it('refuses a reply to a message another pane sent', () => {
    expect(isMidTurnReply(reply, original, 'p-other', 'other')).toBe(false)
    expect(isMidTurnReply(reply, { ...original, correlationId: 'p-other:mcp:ab12' }, 'p-lead', 'lead')).toBe(false)
  })

  it('refuses anything that is not a linked reply', () => {
    expect(isMidTurnReply({ ...reply, inReplyTo: undefined }, original, 'p-lead', 'lead')).toBe(false)
    expect(isMidTurnReply(reply, undefined, 'p-lead', 'lead')).toBe(false)
    expect(isMidTurnReply({ ...reply, inReplyTo: 'b:9' }, original, 'p-lead', 'lead')).toBe(false)
    expect(isMidTurnReply(reply, original, 'p-lead', undefined)).toBe(false)
  })

  it("refuses Navide's own notices and labelled rows", () => {
    for (const kind of ['notice', 'fallback', 'ack'] as const) {
      expect(isMidTurnReply({ ...reply, kind }, original, 'p-lead', 'lead')).toBe(false)
    }
    expect(isMidTurnReply({ ...reply, from: NOTICE_SENDER }, original, 'p-lead', 'lead')).toBe(false)
  })

  it('refuses a person, a chat channel and another device', () => {
    expect(isMidTurnReply({ ...reply, from: 'telegram:12345' }, original, 'p-lead', 'lead')).toBe(false)
    const fenced = { ...reply, remote: 'inbound' as const, correlationId: 'k-1', envelopeFlags: 'routed external' }
    expect(isMidTurnReply(fenced, original, 'p-lead', 'lead')).toBe(false)
    // Routed in with no record of how: fenced as external too.
    expect(isMidTurnReply({ ...reply, correlationId: 'k-1' }, original, 'p-lead', 'lead')).toBe(false)
  })

  it('refuses a row that is not waiting', () => {
    expect(isMidTurnReply({ ...reply, status: 'delivering' }, original, 'p-lead', 'lead')).toBe(false)
  })
})

describe('useAgentMessaging — mid-turn drain', () => {
  let clock: number
  let delivered: Array<{ paneId: string; text: string }>
  let pending: Array<[string, boolean]>
  let m: ReturnType<typeof useAgentMessaging>

  const deps: MessagingDeps = {
    now: () => clock,
    deliver: async (paneId, text) => {
      delivered.push({ paneId, text })
      return true
    },
    // Every pane is mid-turn: nothing goes in over the typed path.
    isPaneIdle: () => false,
    reportMidTurnPending: (paneId, isPending) => {
      pending.push([paneId, isPending])
    },
  }

  beforeEach(() => {
    _resetMessagingForTest()
    clock = 1_000_000
    delivered = []
    pending = []
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('p1', 'claude', 'lead')
    m.registerPane('p2', 'claude', 'worker')
    m.registerPane('p3', 'claude', 'other')
  })

  /** lead hands worker a task; worker answers it while lead is still busy. */
  function replyToLead(text = 'task done'): AgentMessage {
    const task = m.sendMessage('lead', 'worker', 'do the task')
    return m.sendMessage('worker', 'lead', text, { replyTo: task.uid })
  }

  it('hands over the first reply, skipping what must wait for the turn end', () => {
    const assignment = m.sendMessage('other', 'lead', 'a new assignment')
    const reply = replyToLead()

    const envelope = m.drainMidTurnReply('p1')
    expect(envelope).toContain('task done')
    expect(reply.status).toBe('delivering')
    expect(reply.route).toBe('hook')

    m.settleHookDrain('p1', true)
    expect(reply.status).toBe('delivered')
    expect(assignment.status).toBe('queued')
    // Nothing else is a reply: the assignment waits for the Stop hook.
    expect(m.drainMidTurnReply('p1')).toBeNull()
    expect(m.drainForHook('p1')).toContain('a new assignment')
  })

  it('puts a reply the hook never received back where it was', () => {
    const first = m.sendMessage('other', 'lead', 'first assignment')
    const reply = replyToLead()
    const last = m.sendMessage('other', 'lead', 'second assignment')

    expect(m.drainMidTurnReply('p1')).toContain('task done')
    m.settleHookDrain('p1', false)
    expect(reply.status).toBe('queued')

    // The Stop hook then takes the queue in its original order.
    for (const expected of [first, reply, last]) {
      expect(m.drainForHook('p1')).toContain(expected.content)
      m.settleHookDrain('p1', true)
    }
  })

  it('never hands over a reply to work another pane sent out', () => {
    const task = m.sendMessage('other', 'worker', 'do the task')
    // worker answers lead with other's correlation id: not lead's own work.
    m.sendMessage('worker', 'lead', 'about that task', { replyTo: task.uid })

    expect(m.drainMidTurnReply('p1')).toBeNull()
  })

  it('cannot double-deliver against the Stop drain or the typed path', async () => {
    replyToLead()
    m.sendMessage('other', 'lead', 'a new assignment')

    expect(m.drainMidTurnReply('p1')).toContain('task done')
    // Reserved: the Stop hook and a second tool end get nothing meanwhile.
    expect(m.drainForHook('p1')).toBeNull()
    expect(m.drainMidTurnReply('p1')).toBeNull()
    m.pump()
    await flush()
    expect(delivered).toEqual([])

    m.settleHookDrain('p1', true)
    expect(m.drainMidTurnReply('p1')).toBeNull()
  })

  it('hands over nothing while the Stop drain holds the pane', () => {
    m.sendMessage('other', 'lead', 'a new assignment')
    replyToLead()

    expect(m.drainForHook('p1')).toContain('a new assignment')
    expect(m.drainMidTurnReply('p1')).toBeNull()
  })

  it('stays quiet while paused or held by a STOP', () => {
    const reply = replyToLead()
    m.pauseMessaging()
    expect(m.drainMidTurnReply('p1')).toBeNull()
    m.resumeMessaging()

    m.configureMessaging({ ...deps, stopHeld: () => true })
    expect(m.drainMidTurnReply('p1')).toBeNull()
    expect(reply.status).toBe('queued')
  })

  it('takes a routed reply (cli_send) to a cli_send this pane made', () => {
    m.acceptRemoteMessage({
      msgKey: 'p1:mcp:aa', targetPaneId: 'p2', fromDisplay: 'lead', content: 'do the task', crossWorkspace: false,
    })
    m.acceptRemoteMessage({
      msgKey: 'p2:mcp:bb', targetPaneId: 'p1', fromDisplay: 'worker', content: 'task done',
      replyTo: 'p1:mcp:aa', crossWorkspace: false,
    })

    expect(m.drainMidTurnReply('p1')).toContain('task done')
  })

  it('leaves a fenced reply from another device for the turn end', () => {
    m.acceptRemoteMessage({
      msgKey: 'p1:mcp:aa', targetPaneId: 'p2', fromDisplay: 'lead', content: 'do the task', crossWorkspace: false,
    })
    m.acceptRemoteMessage({
      msgKey: 'remote:1', targetPaneId: 'p1', fromDisplay: 'laptop/worker', content: 'task done',
      replyTo: 'p1:mcp:aa', external: true,
    })

    expect(m.drainMidTurnReply('p1')).toBeNull()
  })

  it('tells the backend when a reply is waiting, and when it no longer is', () => {
    m.acceptRemoteMessage({
      msgKey: 'p1:mcp:aa', targetPaneId: 'p2', fromDisplay: 'lead', content: 'do the task', crossWorkspace: false,
    })
    expect(pending).toEqual([])

    // Enqueued: acceptRemoteMessage pumps at once.
    m.acceptRemoteMessage({
      msgKey: 'p2:mcp:bb', targetPaneId: 'p1', fromDisplay: 'worker', content: 'task done',
      replyTo: 'p1:mcp:aa', crossWorkspace: false,
    })
    expect(pending).toEqual([['p1', true]])

    m.pump()
    expect(pending).toEqual([['p1', true]])

    m.drainMidTurnReply('p1')
    m.settleHookDrain('p1', true)
    expect(pending).toEqual([['p1', true], ['p1', false]])
  })

  it('reports every waiting reply again after the backend connection comes back', () => {
    replyToLead()
    m.pump()
    expect(pending).toEqual([['p1', true]])

    // A reconnect (or a restarted backend) has no flags: the next pump alone
    // would send nothing, because nothing changed on this side.
    m.resyncMidTurnPending()
    expect(pending).toEqual([['p1', true], ['p1', true]])
    m.pump()
    expect(pending).toEqual([['p1', true], ['p1', true]])
  })

  it('flags a local reply on the next pump and clears it when the Stop drain takes it', () => {
    replyToLead()
    m.pump()
    expect(pending).toEqual([['p1', true]])

    m.drainForHook('p1')
    m.settleHookDrain('p1', true)
    expect(pending).toEqual([['p1', true], ['p1', false]])
  })
})
