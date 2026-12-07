import { describe, it, expect, beforeEach } from 'vitest'
import { useAgentMessaging, _resetMessagingForTest, type MessagingDeps } from '../useAgentMessaging'
import { createRevivalHolds, paneQueueEnded, type RevivalHolds } from '../../lib/paneRevival'

/**
 * After a backend restart the first reattach of an interrupted pane can fail
 * (status error); the wave retries it at 5, 15 and 45 s and the rebuild hands
 * its queue to the replacement. Messages queued for it must wait through that,
 * and fail as 'pane-exited' only once the retries are over without it coming
 * back. The deps judge the pane the way App.vue does (paneQueueEnded over a
 * RevivalHolds the wave holds by messaging name).
 */
function flush(): Promise<void> {
  return new Promise((r) => setTimeout(r, 0))
}

describe('useAgentMessaging — an ended pane a wave is bringing back', () => {
  let status: Map<string, string>
  let holds: RevivalHolds
  let delivered: Array<{ paneId: string; text: string }>
  let m: ReturnType<typeof useAgentMessaging>
  const names = new Map([['p1', 'sender'], ['p2', 'target'], ['p2b', 'target']])

  const deps: MessagingDeps = {
    now: () => 1_000_000,
    deliver: async (paneId, text) => {
      delivered.push({ paneId, text })
      return true
    },
    isPaneIdle: (paneId) => status.get(paneId) === 'idle',
    idleHoldKey: (paneId) => (status.get(paneId) === 'idle' ? null : 'not-ready'),
    paneExited: (paneId) => paneQueueEnded({
      realized: true,
      acp: false,
      status: status.get(paneId),
      reviving: holds.has(names.get(paneId) ?? ''),
    }),
  }

  beforeEach(() => {
    _resetMessagingForTest()
    status = new Map([['p1', 'idle'], ['p2', 'error']])
    holds = createRevivalHolds()
    delivered = []
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'claude', 'target')
    holds.hold(['target'])
  })

  it('keeps the message queued while the retries are scheduled', () => {
    const msg = m.sendMessage('sender', 'target', 'carry on')
    for (let i = 0; i < 5; i++) m.pump()
    expect(msg.status).toBe('queued')
  })

  it('delivers it to the replacement once a retry brings the pane back', async () => {
    const msg = m.sendMessage('sender', 'target', 'carry on')
    m.pump()
    // The rebuild: queue parked, old pane released, replacement registered.
    m.handOverQueue('p2', 'rebuild-hold:p2')
    m.unregisterPane('p2')
    m.registerPane('p2b', 'claude', 'target')
    status.set('p2b', 'idle')
    m.handOverQueue('rebuild-hold:p2', 'p2b')
    holds.release(['target'])
    m.pump()
    await flush()
    expect(msg.status).toBe('delivered')
    expect(delivered.map((d) => d.paneId)).toEqual(['p2b'])
  })

  it('fails it as pane-exited once the retries ran out', () => {
    const msg = m.sendMessage('sender', 'target', 'carry on')
    m.pump()
    holds.release(['target'])
    m.pump()
    expect(msg.status).toBe('failed')
    expect(msg.reason?.key).toBe('pane-exited')
  })
})
