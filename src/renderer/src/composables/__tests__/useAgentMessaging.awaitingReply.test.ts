import { beforeEach, describe, expect, it } from 'vitest'
import { _resetMessagingForTest, AWAITING_REPLY_MS, useAgentMessaging } from '../useAgentMessaging'

// 2026-12-25: a pane that had asked another pane something and stopped there
// was idle by every measure, and the live-CLI limit reclaimed it ten minutes
// later. The automatic reclaims leave it be for half an hour.
describe('awaitingReply', () => {
  let clock: number
  let m: ReturnType<typeof useAgentMessaging>
  let n: number

  beforeEach(() => {
    _resetMessagingForTest()
    clock = 1_800_000_000_000
    n = 0
    m = useAgentMessaging()
    m.configureMessaging({ now: () => clock, deliver: async () => true, isPaneIdle: () => false })
    m.registerPane('p1', 'claude') // claude-1
    m.registerPane('p2', 'codex') // codex-1
  })

  /** What cli_send leaves in the window of its target. */
  const routed = (targetPaneId: string, fromDisplay: string, over: Record<string, unknown> = {}): void => {
    clock += 1000
    m.acceptRemoteMessage({ msgKey: `k${++n}`, targetPaneId, fromDisplay, content: `text ${n}`, crossWorkspace: false, ...over })
  }

  it('holds from the send until that pane answers', () => {
    expect(m.awaitingReply('p1')).toBe(false)
    routed('p2', 'proj/claude-1')
    expect(m.awaitingReply('p1')).toBe(true)
    expect(m.awaitingReply('p2')).toBe(false)
    routed('p1', 'proj/codex-1')
    expect(m.awaitingReply('p1')).toBe(false)
    expect(m.awaitingReply('p2')).toBe(true)
  })

  it('ends by itself after half an hour', () => {
    routed('p2', 'proj/claude-1')
    clock += AWAITING_REPLY_MS - 1
    expect(m.awaitingReply('p1')).toBe(true)
    clock += 1
    expect(m.awaitingReply('p1')).toBe(false)
  })

  it('is not ended by another pane, nor by an ack the pane never sees', () => {
    routed('p2', 'proj/claude-1')
    routed('p1', 'proj/someone-else')
    routed('p1', 'proj/codex-1', { kind: 'ack' })
    expect(m.awaitingReply('p1')).toBe(true)
  })

  it('does not count an ack of its own', () => {
    routed('p2', 'proj/claude-1', { kind: 'ack' })
    expect(m.awaitingReply('p1')).toBe(false)
  })

  it('does not count a message taken back, nor an answer taken back', () => {
    const takeBack = () => expect(m.cancelMessage(m.messages.value.at(-1)!.id)).toBe(true)
    routed('p2', 'proj/claude-1')
    takeBack()
    expect(m.awaitingReply('p1')).toBe(false)
    routed('p2', 'proj/claude-1')
    routed('p1', 'proj/codex-1')
    takeBack()
    expect(m.awaitingReply('p1')).toBe(true)
  })

  it('counts a message to another window, and its answer from there', () => {
    clock += 1000
    m.noteOutboundMessage({
      msgKey: 'out', fromPaneId: 'p1', targetPaneId: 'far', toDisplay: 'planner', content: 'q',
      crossWorkspace: true, remoteWorkspace: '/ws/other',
    })
    expect(m.awaitingReply('p1')).toBe(true)
    routed('p1', 'other/planner', { crossWorkspace: true, remoteWorkspace: '/ws/other' })
    expect(m.awaitingReply('p1')).toBe(false)
  })

  it('does not take a pane of the same name in another workspace for this one', () => {
    routed('p2', 'other/claude-1', { crossWorkspace: true, remoteWorkspace: '/ws/other' })
    expect(m.awaitingReply('p1')).toBe(false)
  })
})
