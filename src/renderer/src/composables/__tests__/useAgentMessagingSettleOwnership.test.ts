import { describe, it, expect, beforeEach } from 'vitest'
import { useAgentMessaging, _resetMessagingForTest, type MessagingDeps } from '../useAgentMessaging'

/**
 * settleIncomingRead() answers with the uids it actually settled. The
 * `ui.messaging.settleRead` handler used to echo back every uid it was given,
 * so cli_read_incoming marked a message consumed even when the uid was not
 * reserved by that pane — or did not exist — and nothing had been settled.
 */
describe('useAgentMessaging — settleIncomingRead reports what it settled', () => {
  let idlePanes: Set<string>
  let m: ReturnType<typeof useAgentMessaging>

  const deps: MessagingDeps = {
    now: () => 1_000_000,
    deliver: async () => true,
    isPaneIdle: (paneId) => idlePanes.has(paneId),
  }

  beforeEach(() => {
    _resetMessagingForTest()
    idlePanes = new Set()
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'claude', 'target')
    m.registerPane('p3', 'claude', 'other')
  })

  it('returns a uid this pane reserved', () => {
    const msg = m.sendMessage('sender', 'target', 'hello')
    m.reserveIncoming('p2', [msg.uid])
    expect(m.settleIncomingRead('p2', [msg.uid], true)).toEqual([msg.uid])
    expect(msg.status).toBe('delivered')
  })

  it('leaves out a uid another pane reserved, an unreserved uid and an unknown uid', () => {
    const mine = m.sendMessage('sender', 'target', 'mine')
    const theirs = m.sendMessage('sender', 'other', 'theirs')
    const unreserved = m.sendMessage('sender', 'target', 'unreserved')
    m.reserveIncoming('p2', [mine.uid])
    m.reserveIncoming('p3', [theirs.uid])

    const settled = m.settleIncomingRead('p2', [mine.uid, theirs.uid, unreserved.uid, 'nobody:1'], true)

    expect(settled).toEqual([mine.uid])
    expect(theirs.status).toBe('delivering')
    expect(unreserved.status).toBe('queued')
  })

  it('returns nothing for ok=false: the reservation goes back to the queue', () => {
    const msg = m.sendMessage('sender', 'target', 'hello')
    m.reserveIncoming('p2', [msg.uid])
    expect(m.settleIncomingRead('p2', [msg.uid], false)).toEqual([])
    expect(msg.status).toBe('queued')
  })
})
