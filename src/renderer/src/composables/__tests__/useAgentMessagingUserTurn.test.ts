import { describe, it, expect, beforeEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import {
  useAgentMessaging,
  _resetMessagingForTest,
  UNTAKEN_MS,
  USER_TURN_MAX_MS,
  type MessageHold,
  type MessagingDeps,
} from '../useAgentMessaging'

/**
 * A pane carrying out what a person said over a chat takes no other agent's
 * message until that turn ends: words from elsewhere end the person's
 * instruction, and the agent would have to ask again halfway through it.
 */
function flush(): Promise<void> {
  return new Promise((r) => setTimeout(r, 0))
}

describe('useAgentMessaging — a person\'s turn', () => {
  let now: number
  let ends: { seen: number; logged: number; stopped: number } | null
  let delivered: string[]
  let holds: Array<{ msgKey: string; hold: MessageHold | null }>
  let m: ReturnType<typeof useAgentMessaging>

  const deps: MessagingDeps = {
    now: () => now,
    deliver: async (_paneId, text) => {
      delivered.push(/(agent|user)-\d+/.exec(text)?.[0] ?? text)
      return true
    },
    // A claude pane: it takes text in the middle of a turn.
    isPaneIdle: () => true,
    turnEnds: () => ends,
    reportDelivery: () => {},
    reportHold: (msgKey, hold) => {
      holds.push({ msgKey, hold })
    },
  }

  function agent(n: number): void {
    m.acceptRemoteMessage({
      msgKey: `agent:${n}`, targetPaneId: 'p2', fromDisplay: 'HelperCTO', content: `agent-${n}`,
    })
  }

  function user(n: number, receipt?: string): void {
    m.acceptRemoteMessage({
      msgKey: `chat:${n}`, targetPaneId: 'p2', fromDisplay: 'telegram:me', content: `user-${n}`,
      external: true, userInput: true, ...(receipt === '' ? {} : { receipt: receipt ?? `r-${n}` }),
    })
  }

  async function settle(): Promise<void> {
    for (let i = 0; i < 10; i++) {
      m.pump()
      await flush()
    }
  }

  /** The CLI's log shows the person's message: the agent has started on it. */
  function taken(n: number): void {
    m.noteUserTurnTaken('p2', `[Navide MSG] from: telegram:me\nuser-${n}`, now)
  }

  function endTurn(): void {
    now += 1_000
    ends = { seen: now, logged: now, stopped: 0 }
    now += 1_000
  }

  beforeEach(async () => {
    _resetMessagingForTest()
    now = 1_000_000
    ends = { seen: 0, logged: 0, stopped: 0 }
    delivered = []
    holds = []
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('p2', 'claude', 'target')
  })

  it('holds an agent message through the turn, however many steps it takes', async () => {
    user(1)
    await settle()
    taken(1)
    agent(1)
    for (let step = 0; step < 3; step++) {
      now += 60_000
      await settle()
      expect(delivered).toEqual(['user-1'])
    }
    expect(holds.filter((h) => h.msgKey === 'agent:1').at(-1)?.hold?.key).toBe('mid-turn')

    endTurn()
    await settle()
    expect(delivered).toEqual(['user-1', 'agent-1'])
  })

  it('sends it after five minutes even if the turn goes on', async () => {
    user(1)
    await settle()
    taken(1)
    agent(1)
    now += USER_TURN_MAX_MS - 1
    await settle()
    expect(delivered).toEqual(['user-1'])
    now += 1
    await settle()
    expect(delivered).toEqual(['user-1', 'agent-1'])
  })

  it('sends the person\'s next message at once, and counts the five minutes from it', async () => {
    user(1)
    await settle()
    taken(1)
    agent(1)
    now += USER_TURN_MAX_MS - 1
    user(2)
    await settle()
    expect(delivered).toEqual(['user-1', 'user-2'])
    now += USER_TURN_MAX_MS - 1
    await settle()
    expect(delivered).toEqual(['user-1', 'user-2'])
    now += 1
    await settle()
    expect(delivered).toEqual(['user-1', 'user-2', 'agent-1'])
  })

  it('does not count a turn the person did not start from a chat', async () => {
    agent(1)
    agent(2)
    await settle()
    expect(delivered).toEqual(['agent-1', 'agent-2'])

    // The chat turn is over; whatever runs next (typed in the pane) holds nothing.
    user(1)
    await settle()
    taken(1)
    endTurn()
    agent(3)
    await settle()
    expect(delivered).toEqual(['agent-1', 'agent-2', 'user-1', 'agent-3'])
  })

  it('holds nothing for someone else in the chat, who still goes ahead of agents', async () => {
    m.configureMessaging({ ...deps, isPaneIdle: () => false })
    agent(1)
    agent(2)
    user(1, '')
    m.configureMessaging(deps)
    await settle()
    expect(delivered).toEqual(['user-1', 'agent-1', 'agent-2'])
  })

  it.each(['cli_send', 'cli_send in the same window', 'a message block'])('lets in the answer to what the pane asked during the turn: %s', async (by) => {
    m.registerPane('p1', 'claude', 'helper')
    const ask = (key: string): string => {
      if (by === 'a message block') return m.sendMessage('target', 'helper', key).uid
      if (by === 'cli_send in the same window') {
        // This window logs the one row, under the name the backend gives the sender.
        const sent = { msgKey: key, fromPaneId: 'p2', targetPaneId: 'p1', content: key, crossWorkspace: false }
        expect(m.noteOutboundMessage({ ...sent, toDisplay: 'helper' })).toBe(false)
        m.acceptRemoteMessage({ ...sent, fromDisplay: 'project/target' })
        return key
      }
      m.noteOutboundMessage({
        msgKey: key, fromPaneId: 'p2', toDisplay: 'elsewhere', content: key, crossWorkspace: false,
      })
      return key
    }
    const answer = (n: number, replyTo: string): void => {
      m.acceptRemoteMessage({
        msgKey: `agent:${n}`, targetPaneId: 'p2', fromPaneId: 'p1', fromDisplay: 'project/helper', content: `agent-${n}`,
        replyTo,
      })
    }
    const before = ask('asked before')
    now += 1_000
    user(1)
    await settle()
    taken(1)
    now += 1_000
    const during = ask('asked during')
    agent(1)
    answer(2, before)
    answer(4, 'agent:1') // its sender's own message, not one the pane sent
    await settle()
    const reached = (): string[] => delivered.filter((d) => /^(agent|user)-/.test(d))
    expect(reached()).toEqual(['user-1'])
    answer(3, during)
    await settle()
    expect(reached().slice(0, 2)).toEqual(['user-1', 'agent-3'])
  })

  it('is told by App.vue which pane a message is from', () => {
    const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
    const call = source.slice(source.indexOf('messaging.acceptRemoteMessage({'))
    expect(call.slice(0, call.indexOf('})'))).toContain('fromPaneId: ev.from_pane_id,')
    expect(source).toContain("backend.send('agent_msg.queued', { pane_id: paneId, from_pane_id: fromPaneId })")
  })

  it('tells the backend of a message that waits in this window, and of no other', () => {
    const queued: string[][] = []
    m.configureMessaging({
      ...deps, isPaneIdle: () => false, reportQueued: (...panes) => { queued.push(panes) },
      routeRemote: async () => ({ ok: true }),
    })
    m.registerPane('p1', 'claude', 'helper')
    m.sendMessage('helper', 'target', 'done')
    m.sendMessage('Navide', 'target', 'a notice', { kind: 'notice' })
    expect(queued).toEqual([['p2', 'p1'], ['p2', '']])
    m.sendMessage('helper', 'target', 'got it', { kind: 'ack' })
    m.sendMessage('helper', 'nobody', 'hello')
    m.sendMessage('helper', 'project/elsewhere', 'hello')
    agent(1) // came from the backend, which knows of it
    // The one for nobody failed, which its sender is told: that notice waits for p1.
    expect(queued.filter(([to]) => to === 'p2')).toHaveLength(2)
  })

  it('holds nothing while Guard is off', async () => {
    ends = null
    user(1)
    await settle()
    taken(1)
    agent(1)
    await settle()
    expect(delivered).toEqual(['user-1', 'agent-1'])
  })

  it('hands an agent message to the turn\'s end only once the log shows the end', async () => {
    m.configureMessaging({ ...deps, isPaneIdle: () => false })
    user(1)
    expect(m.drainForHook('p2')).toContain('user-1')
    m.settleHookDrain('p2', true)
    taken(1)
    agent(1)
    now += 1_000
    ends = { seen: now, logged: now - 60_000, stopped: 0 }
    expect(m.drainForHook('p2')).toBeNull()
    ends.logged = now
    expect(m.drainForHook('p2')).toContain('agent-1')
  })

  it('ends with an interrupt, not with an end only heard while the log has shown none', async () => {
    user(1)
    await settle()
    taken(1)
    agent(1)
    now += 1_000
    ends = { seen: now, logged: 0, stopped: 0 }
    await settle()
    expect(delivered).toEqual(['user-1'])
    ends.stopped = now
    await settle()
    expect(delivered).toEqual(['user-1', 'agent-1'])
  })

  it('starts when the turn\'s end takes the person\'s message', async () => {
    m.configureMessaging({ ...deps, isPaneIdle: () => false })
    user(1)
    expect(m.drainForHook('p2')).toContain('user-1')
    m.settleHookDrain('p2', true)
    taken(1)
    m.configureMessaging(deps)
    agent(1)
    await settle()
    expect(delivered).toEqual([])
    endTurn()
    await settle()
    expect(delivered).toEqual(['agent-1'])
  })

  describe('typed in while the agent is on something else', () => {
    beforeEach(async () => {
      user(1)
      await settle()
      agent(1)
    })

    it('waits through the end of that turn and the whole of the next', async () => {
      endTurn()
      await settle()
      expect(delivered).toEqual(['user-1'])
      taken(1)
      now += 60_000
      await settle()
      expect(delivered).toEqual(['user-1'])
      endTurn()
      await settle()
      expect(delivered).toEqual(['user-1', 'agent-1'])
    })

    // The times of the 2026-12-20 drill (lib/__tests__/consumedTurn.test.ts): claude ends the turn,
    // then starts on the message; the window hears of the two in either order.
    it.each(['the end first', 'the message first'])('holds an agent message that comes right then: %s', async (order) => {
      const ms = (time: string): number => Date.parse(`2026-12-20T${time}Z`)
      _resetMessagingForTest()
      m = useAgentMessaging()
      m.configureMessaging(deps)
      m.registerPane('p2', 'claude', 'target')
      delivered = []
      ends = { seen: 0, logged: ms('03:00:12.500'), stopped: 0 }
      now = ms('03:00:40.000')
      user(1)
      await settle()
      const end = (at: string): void => {
        now = ms(at)
        ends = { seen: now, logged: ms('03:00:12.500'), stopped: 0 }
      }
      const shown = (at: string): void => {
        now = ms(at)
        m.noteUserTurnTaken('p2', '[Navide MSG] from: telegram:me\nuser-1', ms('03:01:03.078'))
      }
      const agentComes = async (): Promise<void> => {
        expect(m.drainForHook('p2')).toBeNull()
        await settle()
        expect(delivered).toEqual(['user-1'])
      }
      if (order === 'the end first') {
        end('03:01:03.129')
        agent(1)
        await agentComes()
        shown('03:01:03.150')
      } else {
        shown('03:01:03.150')
        agent(1)
        await agentComes()
        end('03:01:03.350')
      }
      await agentComes()
      now += 60_000
      await agentComes()

      ends = { seen: now, logged: ms('03:02:03.000'), stopped: 0 }
      await settle()
      expect(delivered).toEqual(['user-1', 'agent-1'])
    })

    it('is not handed an agent message by the end of that turn', () => {
      expect(m.drainForHook('p2')).toBeNull()
    })

    it('lets go soon after that turn when the message was dealt with in it', async () => {
      endTurn()
      now = (ends?.seen ?? 0) + UNTAKEN_MS - 1
      await settle()
      expect(delivered).toEqual(['user-1'])
      now += 1
      await settle()
      expect(delivered).toEqual(['user-1', 'agent-1'])
    })

    it('takes neither another message nor a replayed one for it', () => {
      m.noteUserTurnTaken('p2', '[Navide MSG] from: peer\nagent-9', now)
      m.noteUserTurnTaken('p2', '[Navide MSG] from: telegram:me\nuser-1', null)
      expect(m.drainForHook('p2')).toBeNull()
    })

    it('still counts the five minutes from what the person said', async () => {
      const said = now
      now += 60_000
      endTurn()
      taken(1)
      now = said + USER_TURN_MAX_MS - 1
      await settle()
      expect(delivered).toEqual(['user-1'])
      now += 1
      await settle()
      expect(delivered).toEqual(['user-1', 'agent-1'])
    })
  })
})
