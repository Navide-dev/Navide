import { beforeEach, describe, expect, it } from 'vitest'
import { i18n } from '@navide/plugin-ui/foundation'
import { isInjectedMessageText } from '../../lib/agentMessaging'
import {
  useAgentMessaging,
  _resetMessagingForTest,
  type MessageReason,
  type MessagingDeps,
} from '../useAgentMessaging'

// A reclaim and a rebuild end a pane's CLI and keep the pane. What came in while
// the CLI was ending used to fail as 'pane-closed' when the pane unregistered.
const flush = async (): Promise<void> => {
  await new Promise((r) => setTimeout(r, 0))
  await new Promise((r) => setTimeout(r, 0))
}
type Outcome = Awaited<ReturnType<MessagingDeps['deliver']>>

describe('parkWhileEnding', () => {
  let m: ReturnType<typeof useAgentMessaging>
  let delivered: string[]
  let reports: { msgKey: string; ok: boolean; reason: MessageReason | null }[]
  let exited: boolean
  /** Set: deliveries to p2 wait for answer(). */
  let gated: boolean
  let answer: (outcome: Outcome) => void
  let refuse: (err: Error) => void

  beforeEach(() => {
    _resetMessagingForTest()
    delivered = []
    reports = []
    exited = false
    gated = false
    m = useAgentMessaging()
    m.configureMessaging({
      now: () => 1_000_000,
      deliver: async (paneId, text) => {
        delivered.push(`${paneId}: ${text}`)
        if (gated && paneId === 'p2') return new Promise<Outcome>((ok, no) => { answer = ok; refuse = no })
        return true
      },
      isPaneIdle: () => true,
      paneExited: (paneId) => exited && paneId === 'p2',
      reportDelivery: (msgKey, ok, reason) => { reports.push({ msgKey, ok, reason }) },
    })
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'claude', 'target')
  })

  const sentOf = (text: string): string[] => delivered.filter((d) => d.includes(text) && !d.startsWith('p1:'))
  const accept = (msgKey: string, content: string): boolean => m.acceptRemoteMessage({
    msgKey, targetPaneId: 'p2', fromDisplay: 'beta/boss', content, rateLimit: false,
  })
  /** What a rebuild does once the old CLI is gone. */
  function replace(): void {
    m.registerPane('p3', 'claude', 'target')
    m.handOverQueue('hold', 'p3')
  }

  it('gives nothing to the CLI that is ending, by any path, and keeps the messages in order', async () => {
    m.sendMessage('sender', 'target', 'before the park')
    await m.parkWhileEnding('p2', 'hold', async () => {
      const first = m.sendMessage('sender', 'target', 'number one')
      m.sendMessage('sender', 'target', 'number two')
      exited = true
      m.pump()
      await flush()
      expect(m.drainForHook('p2')).toBeNull()
      expect(m.reserveIncoming('p2', [first.uid])).toEqual([])
      expect(delivered).toEqual([])
      expect(first.status).toBe('queued')
      m.unregisterPane('p2')
      expect(first.status).toBe('queued')
    })
    expect(m.queuedCountFor('hold')).toBe(3)
    replace()
    for (let i = 0; i < 3; i++) { m.pump(); await flush() }
    expect(delivered.map((d) => /before the park|number one|number two/.exec(d)?.[0])).toEqual([
      'before the park', 'number one', 'number two',
    ])
    expect(delivered.every((d) => d.startsWith('p3:'))).toBe(true)
  })

  it('reports nothing about a parked cli_send until it is really in', async () => {
    await m.parkWhileEnding('p2', 'hold', async () => {
      expect(accept('k1', 'do it')).toBe(true)
      m.unregisterPane('p2')
    })
    expect(reports).toEqual([])
    replace()
    m.pump()
    await flush()
    expect(reports).toEqual([{ msgKey: 'k1', ok: true, reason: null }])
    expect(sentOf('do it')).toHaveLength(1)
  })

  const LATE: [string, () => void][] = [
    ['said yes', () => answer(true)],
    ['said no', () => answer(false)],
    ['asked for another try', () => answer(null)],
    ['timed out', () => answer({ timedOut: true })],
    ['threw', () => refuse(new Error('gone'))],
  ]

  it.each(LATE)('never sends again a message that was going in when the CLI ended (it then %s)', async (_what, late) => {
    gated = true
    accept('k1', 'going in')
    m.pump()
    await flush()
    accept('k2', 'behind it')
    await m.parkWhileEnding('p2', 'hold', async () => { m.unregisterPane('p2') })
    expect(reports).toEqual([{ msgKey: 'k1', ok: false, reason: { key: 'delivery-unconfirmed', params: { cutOff: 1 } } }])
    late()
    await flush()
    replace()
    for (let i = 0; i < 3; i++) { m.pump(); await flush() }
    expect(sentOf('going in')).toHaveLength(1)
    expect(sentOf('behind it')).toHaveLength(1)
    expect(reports.map((r) => r.msgKey)).toEqual(['k1', 'k2'])
    const row = m.messages.value.find((x) => x.content === 'going in')
    expect([row?.status, row?.reason?.key]).toEqual(['delivered', 'delivery-unconfirmed'])
  })

  const DURING: [string, () => void][] = [
    ['said no', () => answer(false)],
    ['threw', () => refuse(new Error('gone'))],
  ]

  it('sends one whose typing timed out while the CLI was ending to the next CLI, once', async () => {
    gated = true
    accept('k1', 'going in')
    m.pump()
    await flush()
    await m.parkWhileEnding('p2', 'hold', async () => {
      answer({ timedOut: true })
      await flush()
      m.unregisterPane('p2')
    })
    expect(reports).toEqual([])
    replace()
    for (let i = 0; i < 3; i++) { m.pump(); await flush() }
    expect(sentOf('going in').map((d) => d.slice(0, 3))).toEqual(['p2:', 'p3:'])
    expect(reports).toEqual([{ msgKey: 'k1', ok: true, reason: null }])
  })

  it.each(DURING)('nor one whose attempt %s while the CLI was ending', async (_what, settle) => {
    gated = true
    accept('k1', 'going in')
    m.pump()
    await flush()
    await m.parkWhileEnding('p2', 'hold', async () => {
      settle()
      await flush()
      m.unregisterPane('p2')
    })
    expect(reports).toEqual([{ msgKey: 'k1', ok: false, reason: { key: 'delivery-unconfirmed', params: { cutOff: 1 } } }])
    replace()
    m.pump()
    await flush()
    expect(sentOf('going in')).toHaveLength(1)
  })

  it.each(i18n.global.availableLocales)('tells a sender in this window to look before sending it again, in %s', async (locale) => {
    const before = i18n.global.locale.value
    i18n.global.locale.value = locale
    gated = true
    m.sendMessage('sender', 'target', 'going in')
    m.pump()
    await flush()
    await m.parkWhileEnding('p2', 'hold', async () => { m.unregisterPane('p2') })
    const [title, text] = [i18n.global.t('msg.notice-unsure-title'), i18n.global.t('msg.notice-unsure', { name: 'target' })]
    i18n.global.locale.value = before
    const notices = m.messages.value.filter((x) => x.kind === 'notice')
    expect(notices).toHaveLength(1)
    expect(notices[0].to).toBe('sender')
    expect(notices[0].content).toBe(`[Navide MSG] ${title} — to: target\n${text}\n> going in`)
    expect(text).toContain('target')
    // Known for Navide's own whatever the language, and not for a message or a failure.
    expect(isInjectedMessageText(notices[0].content)).toBe(true)
    expect(notices[0].content).not.toMatch(/^\[Navide MSG\] from:|delivery failed/)
  })

  it('leaves a pane that closes for good as it was, and lets go of one whose end threw', async () => {
    const closed = m.sendMessage('sender', 'target', 'too late')
    m.unregisterPane('p2')
    expect([closed.status, closed.reason?.key]).toEqual(['failed', 'pane-closed'])

    m.registerPane('p2', 'claude', 'target')
    await expect(m.parkWhileEnding('p2', 'hold', async () => { throw new Error('boom') })).rejects.toThrow('boom')
    const after = m.sendMessage('sender', 'target', 'still here')
    m.pump()
    await flush()
    expect(after.status).toBe('delivered')
  })
})
