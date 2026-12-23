import { describe, it, expect, beforeEach } from 'vitest'
import { useAgentMessaging, _resetMessagingForTest, type MessagingDeps } from '../useAgentMessaging'

/**
 * handOverQueue() is where a pane's identity moves to the id that replaces it
 * (a rebuild, a restore). onQueueHandOver tells the window, which moves what it
 * keys on the pane id with it — the revival holds (lib/paneRevival) — whether
 * or not anything was queued.
 */
describe('useAgentMessaging — onQueueHandOver', () => {
  let moves: Array<[string, string]>
  let m: ReturnType<typeof useAgentMessaging>

  const deps: MessagingDeps = {
    now: () => 1_000_000,
    deliver: async () => true,
    isPaneIdle: () => false,
    onQueueHandOver: (from, to) => { moves.push([from, to]) },
  }

  beforeEach(() => {
    _resetMessagingForTest()
    moves = []
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'claude', 'target')
  })

  it('reports a hand-over with nothing queued', () => {
    m.handOverQueue('p2', 'p2b')
    expect(moves).toEqual([['p2', 'p2b']])
  })

  it('reports a hand-over that moves queued messages', () => {
    m.sendMessage('sender', 'target', 'hi')
    m.handOverQueue('p2', 'rebuild-hold:p2')
    m.handOverQueue('rebuild-hold:p2', 'p2b')
    expect(moves).toEqual([['p2', 'rebuild-hold:p2'], ['rebuild-hold:p2', 'p2b']])
    expect(m.queuedCountFor('p2b')).toBe(1)
  })

  it('reports nothing for a hand-over onto the same id', () => {
    m.handOverQueue('p2', 'p2')
    expect(moves).toEqual([])
  })
})
