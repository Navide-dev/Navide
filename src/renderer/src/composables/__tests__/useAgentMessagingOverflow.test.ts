import { describe, it, expect, beforeEach } from 'vitest'
import {
  useAgentMessaging,
  _resetMessagingForTest,
  type MessageHold,
  type MessagingDeps,
} from '../useAgentMessaging'

/**
 * There is no queue cap: a chat-channel message and an MCP message alike wait
 * their turn however many are ahead of them, and say how many in their hold.
 */
function flush(): Promise<void> {
  return new Promise((r) => setTimeout(r, 0))
}

describe('useAgentMessaging — no cap on a pane queue', () => {
  let idlePanes: Set<string>
  let delivered: string[]
  let reports: Array<{ msgKey: string; ok: boolean; reason: string | null }>
  let holds: Array<{ msgKey: string; hold: MessageHold | null }>
  let m: ReturnType<typeof useAgentMessaging>

  const deps: MessagingDeps = {
    now: () => 1_000_000,
    deliver: async (_paneId, text) => {
      delivered.push(text)
      return true
    },
    isPaneIdle: (paneId) => idlePanes.has(paneId),
    reportDelivery: (msgKey, ok, reason) => reports.push({ msgKey, ok, reason: reason?.key ?? null }),
    reportHold: (msgKey, hold) => holds.push({ msgKey, hold }),
  }

  function accept(msgKey: string, channel: boolean): boolean {
    return m.acceptRemoteMessage({
      msgKey,
      targetPaneId: 'p2',
      fromDisplay: channel ? 'telegram:alice' : 'mcp-caller',
      content: `body ${msgKey}`,
      ...(channel ? { external: true } : { rateLimit: true }),
    })
  }

  beforeEach(() => {
    _resetMessagingForTest()
    idlePanes = new Set()
    delivered = []
    reports = []
    holds = []
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('p2', 'claude', 'target')
  })

  it('queues chat and MCP messages alike past the old cap of 10, each told its place', () => {
    for (let i = 0; i < 15; i++) accept(`c${i}`, i % 2 === 0)
    m.pump()

    expect(reports).toEqual([])
    expect(m.queuedCountFor('p2')).toBe(15)
    expect(holds.filter((h) => h.msgKey === 'c14').at(-1)?.hold).toEqual({ key: 'behind', n: 14 })
  })

  it('delivers the whole backlog in order once the pane frees up', async () => {
    for (let i = 0; i < 15; i++) accept(`c${i}`, i % 2 === 0)
    idlePanes.add('p2')
    for (let i = 0; i < 15; i++) {
      m.pump()
      await flush()
    }

    expect(delivered).toHaveLength(15)
    delivered.forEach((text, i) => expect(text).toContain(`body c${i}`))
    expect(reports.every((r) => r.ok)).toBe(true)
  })
})
