import { describe, it, expect, beforeEach } from 'vitest'
import {
  useAgentMessaging,
  _resetMessagingForTest,
  NOTICE_SENDER,
  type AgentMessage,
  type MessageReason,
  type MessagingDeps,
} from '../useAgentMessaging'
import { MSG_NOTICE_PREFIX, holdToEnglish } from '../../lib/agentMessaging'
import enUS from '../../i18n/locales/en-US.json'

/**
 * A pane whose CLI has ended but which stays on screen (exited) used to keep
 * every message sent to it queued for good: the gate answered not-ready and
 * nothing ever changed that, so the sender waited on a reply that could not
 * come. Those messages now fail as 'pane-exited', and the sender is told.
 */
describe('useAgentMessaging — target pane whose CLI has exited', () => {
  let exited: Set<string>
  let reports: Array<{ msgKey: string; ok: boolean; reason: MessageReason | null }>
  let m: ReturnType<typeof useAgentMessaging>

  const deps: MessagingDeps = {
    now: () => 1_000_000,
    deliver: async () => true,
    isPaneIdle: (paneId) => paneId === 'p1',
    idleHoldKey: (paneId) => (paneId === 'p1' ? null : 'not-ready'),
    paneExited: (paneId) => exited.has(paneId),
    reportDelivery: (msgKey, ok, reason) => {
      reports.push({ msgKey, ok, reason })
    },
  }

  const notices = (): readonly AgentMessage[] =>
    m.messages.value.filter((entry) => entry.from === NOTICE_SENDER)

  beforeEach(() => {
    _resetMessagingForTest()
    exited = new Set()
    reports = []
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'claude', 'target')
  })

  it('fails a queued message as pane-exited and tells the sender', () => {
    const msg = m.sendMessage('sender', 'target', 'please review')
    m.pump()
    expect(msg.status).toBe('queued')

    exited.add('p2')
    m.pump()

    expect(msg.status).toBe('failed')
    expect(msg.reason).toEqual({ key: 'pane-exited' })
    expect(m.queuedCountFor('p2')).toBe(0)
    expect(notices()).toHaveLength(1)
    expect(notices()[0].to).toBe('sender')
    expect(notices()[0].content).toContain(MSG_NOTICE_PREFIX)
  })

  it('says the user refused the folder, in words of its own for the agent, and not to try again', () => {
    m.configureMessaging({ ...deps, startDeclined: (id: string) => id === 'p2' })
    exited.add('p2')
    const msg = m.sendMessage('sender', 'target', 'please review')
    m.pump()
    expect(msg.reason).toEqual({ key: 'folder-start-declined' })
    const said = notices()[0].content
    expect(said).toContain('folder-start-declined:')
    expect(said).toContain('Do not open a pane there')
    expect(said).not.toContain(enUS.msg['reason-folder-start-declined'])
    expect(holdToEnglish('folder-ask')).toBe('Waiting for the user to allow its folder')
  })

  it('fails a message sent after the CLI exited on the next tick', () => {
    exited.add('p2')
    const msg = m.sendMessage('sender', 'target', 'late')
    m.pump()
    expect(msg.status).toBe('failed')
    expect(msg.reason?.key).toBe('pane-exited')
  })

  it('reports the failure to the sending window for a cross-window message', () => {
    exited.add('p2')
    const accepted = m.acceptRemoteMessage({ msgKey: 'k1', targetPaneId: 'p2', fromDisplay: 'far/sender', content: 'from afar' })
    expect(accepted).toBe(true)
    m.pump()
    expect(reports).toEqual([{ msgKey: 'k1', ok: false, reason: { key: 'pane-exited' } }])
  })

  it('leaves the queue alone while the pane is merely not ready', () => {
    const msg = m.sendMessage('sender', 'target', 'wait')
    m.pump()
    m.pump()
    expect(msg.status).toBe('queued')
    expect(notices()).toHaveLength(0)
  })
})
