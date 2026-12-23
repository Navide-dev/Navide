import { describe, it, expect, beforeEach } from 'vitest'
import { useAgentMessaging, _resetMessagingForTest } from '../useAgentMessaging'
import { createRevivalHolds, paneExitedFor, spawnOrHandBack, type RevivalHold, type RevivalHolds } from '../../lib/paneRevival'

/**
 * A rebuild parks the pane's queue under rebuild-hold:<id> across the kill. A
 * spawn that returned null used to unregister that key, failing the parked
 * messages as pane-closed — although the old pane stays in the list and the
 * wave's next retry rebuilds it. They now go back to the old id and keep
 * waiting; a later rebuild that succeeds delivers them, and only once nothing
 * is bringing the pane back do they fail (as pane-exited). Wired the way
 * App.vue wires it: onQueueHandOver moves the revival hold with the queue.
 */
function flush(): Promise<void> {
  return new Promise((r) => setTimeout(r, 0))
}

describe('useAgentMessaging — a rebuild whose spawn fails', () => {
  let status: Map<string, string>
  let holds: RevivalHolds
  let hold: RevivalHold
  let delivered: string[]
  let m: ReturnType<typeof useAgentMessaging>
  const handBack = (from: string, to: string): void => m.handOverQueue(from, to)

  beforeEach(() => {
    _resetMessagingForTest()
    status = new Map([['p1', 'idle'], ['p2', 'error']])
    holds = createRevivalHolds()
    delivered = []
    m = useAgentMessaging()
    m.configureMessaging({
      now: () => 1_000_000,
      deliver: async (paneId) => { delivered.push(paneId); return true },
      isPaneIdle: (id) => status.get(id) === 'idle',
      idleHoldKey: (id) => (status.get(id) === 'idle' ? null : 'not-ready'),
      onQueueHandOver: (from, to) => holds.transfer(from, to),
      paneExited: (paneId) => paneExitedFor({
        pane: status.has(paneId) ? { id: paneId, realized: true } : undefined,
        acp: false,
        status: status.get(paneId),
        revivingIds: [],
        holds,
      }),
    })
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'claude', 'target')
    hold = holds.hold(['p2'])
  })

  it('puts the parked messages back on the old pane when the spawn returns null, and they wait', async () => {
    const msg = m.sendMessage('sender', 'target', 'carry on')
    m.handOverQueue('p2', 'rebuild-hold:p2')
    expect(await spawnOrHandBack(handBack, 'rebuild-hold:p2', 'p2', async () => null)).toBeNull()
    expect(m.queuedCountFor('p2')).toBe(1)
    expect(holds.has('p2')).toBe(true)
    m.pump()
    expect(msg.status).toBe('queued')
  })

  it('does the same when the spawn throws', async () => {
    const msg = m.sendMessage('sender', 'target', 'carry on')
    m.handOverQueue('p2', 'rebuild-hold:p2')
    await expect(spawnOrHandBack(handBack, 'rebuild-hold:p2', 'p2', async () => { throw new Error('boom') })).rejects.toThrow('boom')
    expect(m.queuedCountFor('p2')).toBe(1)
    m.pump()
    expect(msg.status).toBe('queued')
  })

  it('delivers them once a later rebuild succeeds', async () => {
    const msg = m.sendMessage('sender', 'target', 'carry on')
    m.handOverQueue('p2', 'rebuild-hold:p2')
    await spawnOrHandBack(handBack, 'rebuild-hold:p2', 'p2', async () => null)
    // The next retry: parked again, and this time the replacement comes up.
    m.handOverQueue('p2', 'rebuild-hold:p2')
    const id = await spawnOrHandBack(handBack, 'rebuild-hold:p2', 'p2', async () => {
      m.registerPane('p2b', 'claude', 'target-2')
      status.set('p2b', 'idle')
      return 'p2b'
    })
    m.handOverQueue('rebuild-hold:p2', id!)
    hold.release()
    m.pump()
    await flush()
    expect(msg.status).toBe('delivered')
    expect(delivered).toEqual(['p2b'])
  })

  it('fails them as pane-exited once nothing is bringing the pane back', async () => {
    const msg = m.sendMessage('sender', 'target', 'carry on')
    m.handOverQueue('p2', 'rebuild-hold:p2')
    await spawnOrHandBack(handBack, 'rebuild-hold:p2', 'p2', async () => null)
    hold.release()
    m.pump()
    expect(msg.reason?.key).toBe('pane-exited')
  })
})
