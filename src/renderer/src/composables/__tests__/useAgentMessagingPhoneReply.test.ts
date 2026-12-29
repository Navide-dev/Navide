import { beforeEach, describe, expect, it } from 'vitest'
import { MSG_NOTICE_PREFIX } from '../../lib/agentMessaging'
import { useAgentMessaging, _resetMessagingForTest } from '../useAgentMessaging'

const flush = (): Promise<void> => new Promise((r) => setTimeout(r, 0))

describe('useAgentMessaging — a reply to a phone', () => {
  let delivered: string[]
  let m: ReturnType<typeof useAgentMessaging>

  beforeEach(() => {
    _resetMessagingForTest()
    delivered = []
    m = useAgentMessaging()
    m.configureMessaging({
      now: () => 1_000_000,
      deliver: async (_paneId, text) => {
        delivered.push(text)
        return true
      },
      isPaneIdle: () => true,
    })
    m.registerPane('p1', 'claude')
  })

  it('brings nothing back to a pane that answers a phone', async () => {
    const answer = m.sendMessage(m.nameOf('p1')!, 'mobile:Pixel', 'noted')
    await m.pump()
    await flush()
    expect(answer.status).toBe('delivered') // left to the backend, which reads the turn itself
    expect(m.messages.value).toHaveLength(1)
    expect(delivered).toEqual([])
  })

  it('tells a pane that answers the host client once for each block, as the notice stands', async () => {
    const answer = m.sendMessage(m.nameOf('p1')!, 'a host client', 'noted')
    for (let i = 0; i < 3; i++) {
      await m.pump()
      await flush()
    }
    expect(answer.reason?.key).toBe('unknown-target')
    const notices = m.messages.value.filter((x) => x.kind === 'notice')
    expect(notices).toHaveLength(1)
    expect(m.messages.value).toHaveLength(2)
    expect(notices[0].content.split('\n')[0]).toBe(`${MSG_NOTICE_PREFIX} — to: a host client`)
    expect(delivered).toEqual([notices[0].content])
  })
})
