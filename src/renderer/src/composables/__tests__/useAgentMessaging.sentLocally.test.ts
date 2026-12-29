import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it } from 'vitest'
import { NOTICE_SENDER, useAgentMessaging, _resetMessagingForTest, type MessagingDeps } from '../useAgentMessaging'

// 0.2.60: a message between two panes of one window never reaches the backend,
// which kept no record that its sender waits for an answer: ten idle minutes
// after reporting to its commander the pane was reclaimed.
describe('telling the backend about a message queued in its own window', () => {
  let m: ReturnType<typeof useAgentMessaging>
  let noted: string[][]

  beforeEach(() => {
    _resetMessagingForTest()
    noted = []
    const deps: MessagingDeps = {
      now: () => 1_000_000,
      deliver: async () => true,
      isPaneIdle: () => false,
      noteSentLocally: (from, to) => noted.push([from, to]),
      routeRemote: async () => ({ ok: true }),
    }
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('worker-id', 'claude', 'worker')
    m.registerPane('commander-id', 'claude', 'commander')
  })

  it('names the two panes, for the report and for its answer', () => {
    m.sendMessage('worker', 'commander', 'done, waiting for your go')
    m.sendMessage('commander', 'worker', 'go')
    expect(noted).toEqual([['worker-id', 'commander-id'], ['commander-id', 'worker-id']])
  })

  it('leaves out an ack, a notice of Navide, a refused send and a routed one', () => {
    m.sendMessage('worker', 'commander', 'got it', { kind: 'ack' })
    m.sendMessage(NOTICE_SENDER, 'worker', 'delivery failed', { kind: 'notice' })
    m.sendMessage('worker', 'nobody', 'hello')
    m.sendMessage('worker', 'beta/other', 'report')
    expect(noted).toEqual([])
  })

  it('goes out over agent_msg.sent_locally', () => {
    const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
    const at = app.indexOf('noteSentLocally: (fromPaneId, toPaneId) => {')
    expect(at).toBeGreaterThan(-1)
    expect(app.slice(at, at + 250)).toContain(
      ".send('agent_msg.sent_locally', { from_pane_id: fromPaneId, to_pane_id: toPaneId })",
    )
  })
})
