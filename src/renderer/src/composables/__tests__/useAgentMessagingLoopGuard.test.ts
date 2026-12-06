import { describe, it, expect, beforeEach } from 'vitest'
import {
  useAgentMessaging,
  _resetMessagingForTest,
  BACKLOG_NOTICE_AT,
  LOOP_ECHO_THRESHOLD,
  LOOP_PAUSE_MS,
  NOTICE_SENDER,
  type MessagingDeps,
} from '../useAgentMessaging'
import { MSG_NOTICE_PREFIX, MSG_STALE_PREFIX } from '../../lib/agentMessaging'

/**
 * Volume never fails a message (no per-pair rate, no queue cap); the only thing
 * that does is two panes answering each other with the same text — and only
 * that pair.
 */
function flush(): Promise<void> {
  return new Promise((r) => setTimeout(r, 0))
}

describe('useAgentMessaging — loop guard instead of limits', () => {
  let clock: number
  let idlePanes: Set<string>
  let delivered: Array<{ paneId: string; text: string }>
  let loopNotices: Array<{ a: string; b: string; minutes: number }>
  let m: ReturnType<typeof useAgentMessaging>

  const deps: MessagingDeps = {
    now: () => clock,
    deliver: async (paneId, text) => {
      delivered.push({ paneId, text })
      return true
    },
    isPaneIdle: (paneId) => idlePanes.has(paneId),
    notifyLoopPaused: (a, b, minutes) => loopNotices.push({ a, b, minutes }),
  }

  beforeEach(() => {
    _resetMessagingForTest()
    clock = 1_000_000
    idlePanes = new Set()
    delivered = []
    loopNotices = []
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('p1', 'claude', 'commander')
    m.registerPane('p2', 'claude', 'worker')
    m.registerPane('p3', 'claude', 'other')
  })

  async function drain(paneId: string, times: number): Promise<void> {
    idlePanes.add(paneId)
    for (let i = 0; i < times; i++) {
      m.pump()
      await flush()
    }
  }

  const deliveredTo = (paneId: string) => delivered.filter((d) => d.paneId === paneId)
  const notices = () => m.messages.value.filter((x) => x.from === NOTICE_SENDER)

  /** commander and worker trade the same two lines until the guard trips. */
  function pingPong(): ReturnType<typeof m.sendMessage> {
    let last = m.sendMessage('commander', 'worker', 'Thanks, that is all for now!')
    for (let i = 0; i <= LOOP_ECHO_THRESHOLD; i++) {
      last =
        i % 2 === 0
          ? m.sendMessage('worker', 'commander', 'You are welcome — let me know if you need anything else.')
          : m.sendMessage('commander', 'worker', 'Thanks again, that is all for now!')
    }
    return last
  }

  it('delivers 20 messages from one pair within a minute, all of them, in order', async () => {
    for (let i = 0; i < 20; i++) {
      clock += 2_000
      expect(m.sendMessage('commander', 'worker', `Task ${i}: do part ${i} of the job`).status).toBe('queued')
    }
    await drain('p2', 20)

    expect(deliveredTo('p2')).toHaveLength(20)
    deliveredTo('p2').forEach((d, i) => expect(d.text).toContain(`Task ${i}:`))
    expect(m.messages.value.some((x) => x.status === 'failed')).toBe(false)
  })

  it('delivers a 50-message backlog to one pane, in order', async () => {
    for (let i = 0; i < 50; i++) {
      const from = i % 2 === 0 ? 'commander' : 'other'
      expect(m.sendMessage(from, 'worker', `report ${i}`).status).toBe('queued')
    }
    expect(m.queuedCountFor('p2')).toBe(50)
    await drain('p2', 50)

    expect(deliveredTo('p2')).toHaveLength(50)
    deliveredTo('p2').forEach((d, i) => expect(d.text).toContain(`report ${i}`))
    expect(m.queuedCountFor('p2')).toBe(0)
  })

  it('never drops a waiting message when the backlog outgrows the log', async () => {
    for (let i = 0; i < 520; i++) m.sendMessage('commander', 'worker', `item ${i}`)
    expect(m.queuedCountFor('p2')).toBe(520)
    await drain('p2', 520)

    expect(deliveredTo('p2')).toHaveLength(520)
    expect(deliveredTo('p2').at(-1)?.text).toContain('item 519')
  }, 30_000)

  it('does not pause an ordinary exchange whose acks repeat', () => {
    for (let i = 0; i < 10; i++) {
      expect(m.sendMessage('commander', 'worker', `Please do task ${'abcdefghij'[i]} next`).status).toBe('queued')
      expect(m.sendMessage('worker', 'commander', 'Received, on it.').status).toBe('queued')
    }
    expect(loopNotices).toEqual([])
  })

  it('pauses a ping-pong loop, tells the user once and the sender, and leaves other pairs alone', () => {
    const tripped = pingPong()

    expect(tripped.status).toBe('failed')
    expect(tripped.reason?.key).toBe('loop-paused')
    expect(loopNotices).toEqual([{ a: 'worker', b: 'commander', minutes: LOOP_PAUSE_MS / 60_000 }])
    expect(notices().some((n) => n.to === 'worker' && n.content.startsWith(MSG_NOTICE_PREFIX))).toBe(true)

    // Repeats stay paused in both directions…
    expect(m.sendMessage('commander', 'worker', 'Thanks, that is all for now!').reason?.key).toBe('loop-paused')
    expect(loopNotices).toHaveLength(1)
    // …while another pair, even with the same words, is untouched.
    expect(m.sendMessage('commander', 'other', 'Thanks, that is all for now!').status).toBe('queued')
    expect(m.sendMessage('other', 'worker', 'You are welcome — let me know if you need anything else.').status).toBe('queued')
  })

  it('lets something new through a paused pair, which ends the pause', () => {
    pingPong()
    expect(m.sendMessage('commander', 'worker', 'New task: review the login page').status).toBe('queued')
    expect(m.sendMessage('worker', 'commander', 'You are welcome — let me know if you need anything else.').status).toBe('queued')
  })

  it('lifts the pause on its own after LOOP_PAUSE_MS', () => {
    pingPong()
    clock += LOOP_PAUSE_MS
    expect(m.sendMessage('worker', 'commander', 'You are welcome — let me know if you need anything else.').status).toBe('queued')
  })

  it('tells a sender once that the target is backed up, without refusing anything', () => {
    for (let i = 0; i < BACKLOG_NOTICE_AT + 5; i++) {
      expect(m.sendMessage('commander', 'worker', `job ${i}`).status).toBe('queued')
    }
    const backlog = notices().filter((n) => n.to === 'commander' && n.content.startsWith(MSG_STALE_PREFIX))
    expect(backlog).toHaveLength(1)
    expect(backlog[0].content).toContain(`${BACKLOG_NOTICE_AT - 1}`)
    // Another sender joining the same backlog is told too.
    m.sendMessage('other', 'worker', 'status?')
    expect(notices().filter((n) => n.to === 'other')).toHaveLength(1)
  })

  it('keeps a reactive per-pane waiting count for the pane header', () => {
    for (let i = 0; i < 3; i++) m.sendMessage('commander', 'worker', `n${i}`)
    m.pump()
    expect(m.queuedCounts.value).toEqual({ p2: 3 })
  })
})
