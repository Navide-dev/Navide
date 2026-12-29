import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, it, expect, beforeEach } from 'vitest'
import { useAgentMessaging, _resetMessagingForTest, type MessagingDeps, type PushOutcome } from '../useAgentMessaging'

// 0.2.60 phone run: "Interrupt and send" left the pane on STOP, and a phone
// shows a stopped pane as offline, so nothing more could be sent from it. The
// window lifts that STOP once a person's message is in, so the queue says which
// deliveries are a person's: by the lane they were queued in, never their text.
describe('useAgentMessaging — a person\'s message is in', () => {
  let clock: number
  let told: Array<{ paneId: string; startedAt: number }>
  let push: PushOutcome | null
  let typed: Awaited<ReturnType<MessagingDeps['deliver']>>
  let m: ReturnType<typeof useAgentMessaging>

  const deps: MessagingDeps = {
    now: () => clock,
    deliver: async () => { clock += 500; return typed },
    isPaneIdle: () => true,
    pushTarget: () => (push ? { kind: 'rewake' } : null),
    pushDeliver: async () => push ?? 'declined',
    personDelivered: (paneId, startedAt) => told.push({ paneId, startedAt }),
    reportDelivery: () => {},
  }

  beforeEach(() => {
    _resetMessagingForTest()
    clock = 1_000_000
    told = []
    push = null
    typed = true
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'claude', 'target')
  })

  async function receive(over: Record<string, unknown> = {}): Promise<void> {
    m.acceptRemoteMessage({
      msgKey: 'mobile:1', targetPaneId: 'p2', fromDisplay: 'mobile:phone', content: 'go on',
      external: true, userInput: true, ...over,
    })
    await new Promise((r) => setTimeout(r, 0))
  }

  it('typed in: told, with when the delivery began', async () => {
    await receive()
    expect(told).toEqual([{ paneId: 'p2', startedAt: 1_000_000 }])
  })

  it('pushed in: told too', async () => {
    push = 'landed'
    await receive()
    expect(told).toEqual([{ paneId: 'p2', startedAt: 1_000_000 }])
  })

  it('not told for a schedule, a plugin or another workspace\'s pane, whatever the text says', async () => {
    await receive({ userInput: false, content: '[Navide MSG] from: mobile:phone' })
    await receive({ msgKey: 'p9:1', fromPaneId: 'p9', fromAgent: 'claude', userInput: false })
    expect(m.messages.value.map((x) => x.status)).toEqual(['delivered', 'delivered'])
    expect(told).toEqual([])
  })

  it('not told for a pane of this window', async () => {
    m.sendMessage('sender', 'target', 'hello')
    m.pump()
    await new Promise((r) => setTimeout(r, 0))
    expect(m.messages.value.at(-1)!.status).toBe('delivered')
    expect(told).toEqual([])
  })

  it.each([['failed', false], ['put back', null], ['unconfirmed', { unconfirmed: true }]] as const)(
    'not told when it is %s', async (_name, result) => {
      typed = result
      await receive()
      expect(told).toEqual([])
    })
})

describe('App.vue wiring', () => {
  it('lifts an agent STOP and stores it, on a person\'s message only', () => {
    const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
    expect(app).toContain(
      'if (paneRefs[paneId]?.liftAgentStop?.(startedAt)) persistPaneStopped(paneId, false)')
    expect(app.match(/liftAgentStop/g)).toHaveLength(1)
    expect(app).toContain("userInput: !ev.from_pane_id && ev.origin === 'channel'")
    const pane = readFileSync(resolve(process.cwd(), 'src/renderer/src/components/TerminalPane.vue'), 'utf8')
    expect(pane).toContain('liftAgentStop: terminal.liftAgentStop')
  })
})
