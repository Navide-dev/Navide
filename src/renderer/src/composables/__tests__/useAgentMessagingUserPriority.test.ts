import { describe, it, expect, beforeEach } from 'vitest'
import {
  useAgentMessaging,
  _resetMessagingForTest,
  type MessageHold,
  type MessagingDeps,
  type PersistedMessageRow,
} from '../useAgentMessaging'

/**
 * A person's own message (a chat channel) takes the user lane: it goes in
 * behind the message already being sent and ahead of every agent message,
 * while agent messages keep their order among themselves. Without it a pane
 * that agents keep writing to holds the person's message indefinitely.
 */
function flush(): Promise<void> {
  return new Promise((r) => setTimeout(r, 0))
}

describe('useAgentMessaging — user lane', () => {
  let idlePanes: Set<string>
  let delivered: string[]
  let holds: Array<{ msgKey: string; hold: MessageHold | null }>
  let m: ReturnType<typeof useAgentMessaging>
  let releaseHead: (() => void) | null

  const deps: MessagingDeps = {
    now: () => 1_000_000,
    deliver: async (_paneId, text) => {
      delivered.push(text)
      if (text.includes('agent-0')) await new Promise<void>((r) => { releaseHead = r })
      return true
    },
    isPaneIdle: (paneId) => idlePanes.has(paneId),
    reportDelivery: () => {},
    reportHold: (msgKey, hold) => {
      holds.push({ msgKey, hold })
    },
  }

  function agent(n: number): void {
    m.acceptRemoteMessage({
      msgKey: `agent:${n}`,
      targetPaneId: 'p2',
      fromDisplay: 'HelperCTO',
      content: `agent-${n}`,
    })
  }

  function user(n: number): void {
    m.acceptRemoteMessage({
      msgKey: `chat:${n}`,
      targetPaneId: 'p2',
      fromDisplay: 'telegram:neil',
      content: `user-${n}`,
      external: true,
      userInput: true,
    })
  }

  /** Let the pane take every queued message, one per pump. */
  async function drain(paneId = 'p2'): Promise<string[]> {
    idlePanes.add(paneId)
    for (let i = 0; i < 20; i++) {
      m.pump()
      await flush()
    }
    return delivered.map((t) => /(agent|user)-\d+/.exec(t)?.[0] ?? t)
  }

  beforeEach(() => {
    _resetMessagingForTest()
    idlePanes = new Set()
    delivered = []
    holds = []
    releaseHead = null
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('p2', 'claude', 'target')
  })

  it('puts a user message ahead of agent messages already waiting', async () => {
    agent(1)
    agent(2)
    agent(3)
    user(1)
    agent(4)

    expect(await drain()).toEqual(['user-1', 'agent-1', 'agent-2', 'agent-3', 'agent-4'])
  })

  it('keeps user messages in their own order, all ahead of agents', async () => {
    agent(1)
    user(1)
    agent(2)
    user(2)

    expect(await drain()).toEqual(['user-1', 'user-2', 'agent-1', 'agent-2'])
  })

  it('never cuts in front of the message being typed in', async () => {
    agent(0)
    idlePanes.add('p2')
    m.pump()
    await flush()
    idlePanes.delete('p2')
    agent(1)
    agent(2)
    user(1)
    releaseHead?.()
    await flush()

    expect(await drain()).toEqual(['agent-0', 'user-1', 'agent-1', 'agent-2'])
  })

  it('sends what the user wrote into a menu that could charge, holds what another pane sent, and sends that in order after it', async () => {
    let menu = true
    const fromAgent: (boolean | undefined)[] = []
    m.configureMessaging({
      ...deps,
      deliver: async (_paneId, text, _abort, _prefill, agent) => { delivered.push(text); fromAgent.push(agent); return true },
      agentHoldKey: () => (menu ? 'paid-menu' : null),
    })
    m.registerPane('p1', 'claude', 'sender')
    const other = (n: number): void => {
      m.acceptRemoteMessage({ msgKey: `agent:${n}`, targetPaneId: 'p2', fromPaneId: 'p1', fromDisplay: 'sender', content: `agent-${n}` })
    }
    idlePanes.add('p2')
    other(1)
    other(2)
    m.acceptRemoteMessage({ msgKey: 'chat:menu', targetPaneId: 'p2', fromDisplay: 'telegram:neil', content: '2', external: true, userInput: true })
    for (let i = 0; i < 5; i++) { m.pump(); await flush() }
    expect(delivered).toHaveLength(1)
    expect(delivered[0]).toContain('telegram:neil')
    expect(fromAgent).toEqual([undefined])
    expect(holds.some(({ msgKey, hold }) => msgKey === 'agent:1' && hold?.key === 'paid-menu')).toBe(true)
    expect(holds.some(({ msgKey, hold }) => msgKey === 'chat:menu' && hold?.key === 'paid-menu')).toBe(false)

    // Six in a row, which lets an agent's message through: it still waits, and none of the user's does.
    for (let n = 1; n <= 6; n++) user(n)
    for (let i = 0; i < 12; i++) { m.pump(); await flush() }
    expect(delivered.slice(1).map((t) => /(agent|user)-\d+/.exec(t)?.[0])).toEqual(['user-1', 'user-2', 'user-3', 'user-4', 'user-5', 'user-6'])

    menu = false
    for (let i = 0; i < 5; i++) { m.pump(); await flush() }
    expect(delivered.slice(7).map((t) => /agent-\d+/.exec(t)?.[0])).toEqual(['agent-1', 'agent-2'])
    expect(fromAgent.slice(7)).toEqual([true, true])
  })

  it('lets one agent message in after five user messages in a row', async () => {
    agent(1)
    agent(2)
    for (let n = 1; n <= 7; n++) user(n)

    expect(await drain()).toEqual([
      'user-1', 'user-2', 'user-3', 'user-4', 'user-5', 'agent-1', 'user-6', 'user-7', 'agent-2',
    ])
  })

  it('keeps a chat message ahead of agent messages across an App restart', async () => {
    const row = (uid: string, sender: string, content: string, flags: string): PersistedMessageRow => ({
      uid,
      created_at: 1_000_000 - 60_000,
      status: 'queued',
      sender,
      recipient: 'restored',
      content,
      recipient_workspace: '/w',
      correlation_id: `k:${uid}`,
      envelope_flags: flags,
    })
    m.hydrateLog([
      row('o:1', 'HelperCTO', 'agent-1', 'routed'),
      row('o:2', 'HelperCTO', 'agent-2', 'routed'),
      row('o:3', 'telegram:neil', 'user-1', 'routed external'),
    ])
    m.registerPane('p3', 'claude', 'restored', '/w')

    expect(await drain('p3')).toEqual(['user-1', 'agent-1', 'agent-2'])
  })

  it('still holds what another pane sent, and not what the user wrote, after an App restart', async () => {
    let menu = true
    const fromAgent: (boolean | undefined)[] = []
    m.configureMessaging({
      ...deps,
      deliver: async (_paneId, text, _abort, _prefill, agent) => { delivered.push(text); fromAgent.push(agent); return true },
      agentHoldKey: () => (menu ? 'paid-menu' : null),
    })
    const row = (uid: string, sender: string, content: string, flags: string, sender_agent?: string): PersistedMessageRow => ({
      uid, created_at: 1_000_000 - 60_000, status: 'queued', sender, recipient: 'restored', content,
      recipient_workspace: '/w', correlation_id: `k:${uid}`, envelope_flags: flags, sender_agent,
    })
    m.hydrateLog([
      row('o:1', 'HelperCTO', 'agent-1', 'routed', 'claude'),
      row('o:2', 'HelperCTO', 'agent-2', 'routed', 'codex'),
      row('o:3', 'telegram:neil', 'user-1', 'routed external'),
    ])
    m.registerPane('p3', 'claude', 'restored', '/w')

    expect(await drain('p3')).toEqual(['user-1'])
    menu = false
    expect(await drain('p3')).toEqual(['user-1', 'agent-1', 'agent-2'])
    expect(fromAgent).toEqual([undefined, true, true])
  })

  it('reports a user message moving up the queue, so the chat can be told', () => {
    agent(1)
    user(1)
    user(2)
    m.pump()
    expect(holds.filter((h) => h.msgKey === 'chat:2').at(-1)?.hold).toEqual({ key: 'behind', n: 1, queued: 3 })

    const first = m.messages.value.find((x) => x.content === 'user-1')
    expect(first && m.cancelMessage(first.id)).toBe(true)
    m.pump()

    expect(holds.filter((h) => h.msgKey === 'chat:2').at(-1)?.hold).toEqual({ key: 'busy', queued: 2 })
  })
})
