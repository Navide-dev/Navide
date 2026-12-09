import { describe, it, expect, beforeEach } from 'vitest'
import { useAgentMessaging, _resetMessagingForTest, type MessagingDeps } from '../useAgentMessaging'

/**
 * handOverFailed() — a closed pane taken over by its "-續" successor (pane
 * succession). The 2026-12-09 rescue dug the messages that had failed to reach
 * the stuck pane out of agent_message_log by hand; now the ones that failed
 * because of the pane's own state go to the successor, once.
 */
const NOW = 10 * 3_600_000

describe('useAgentMessaging — handOverFailed', () => {
  let m: ReturnType<typeof useAgentMessaging>

  const deps: MessagingDeps = {
    now: () => NOW,
    deliver: async () => true,
    isPaneIdle: () => false,
  }

  const row = (uid: string, reason: string, extra: Record<string, unknown> = {}) => ({
    uid, created_at: NOW - 60_000, status: 'failed' as const, sender: 'boss', recipient: '漫遊指揮',
    content: `msg ${uid}`, reason: JSON.stringify({ key: reason }), ...extra,
  })

  beforeEach(() => {
    _resetMessagingForTest()
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('p-boss', 'claude', 'boss')
    m.registerPane('p-heir', 'claude', '漫遊指揮-續')
  })

  it('queues what failed because of the pane on the successor, once', () => {
    m.hydrateLog([row('a', 'inject-failed'), row('b', 'pane-closed'), row('c', 'pane-exited')])
    expect(m.handOverFailed('漫遊指揮', 'p-heir')).toBe(3)
    expect(m.queuedCountFor('p-heir')).toBe(3)
    expect(m.handOverFailed('漫遊指揮', 'p-heir')).toBe(0)
  })

  it('leaves notices, refusals, other targets and old rows where they are', () => {
    m.hydrateLog([
      row('n', 'inject-failed', { kind: 'notice' }),
      row('l', 'loop-paused'),
      row('u', 'unknown-target'),
      row('o', 'inject-failed', { recipient: 'someone-else' }),
      row('old', 'inject-failed', { created_at: NOW - 7 * 3_600_000 }),
    ])
    expect(m.handOverFailed('漫遊指揮', 'p-heir')).toBe(0)
    expect(m.queuedCountFor('p-heir')).toBe(0)
  })

  it('does nothing for a successor this window does not hold', () => {
    m.hydrateLog([row('a', 'inject-failed')])
    expect(m.handOverFailed('漫遊指揮', 'p-gone')).toBe(0)
  })
})
