// The window's half of backend/tests/test_pane_message_replay.py: what each
// connection was sent there goes through the real WebSocket client, App.vue's
// own handler and the real queue, and ends as text typed into the pane.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ts from 'typescript'
import { createWsClient } from '../../../../shared/wsClient'
import { hasReplyRoute, isExternalDelivery } from '../../lib/agentMessaging'
import { isSpawnReportSend } from '../../lib/spawnReportSend'
import { _resetMessagingForTest, useAgentMessaging } from '../useAgentMessaging'

interface Case { away_s: number; busy?: boolean; sent: string[][]; lost: string[]; typed: string[] }
const shared = JSON.parse(
  readFileSync(resolve(process.cwd(), 'tests/fixtures/pane-message-replay.json'), 'utf8'),
) as { message: Record<string, unknown>; cases: Record<string, Case> }

const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const start = app.indexOf("backend.on('agent_msg.deliver', (raw) => {")
const handler = ts.transpileModule(app.slice(start, app.indexOf('\n})\n', start) + 4), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
}).outputText

class Socket {
  static CONNECTING = 0
  static OPEN = 1
  static CLOSING = 2
  static CLOSED = 3
  static all: Socket[] = []
  readyState = Socket.CONNECTING
  private listeners = new Map<string, Array<(ev: unknown) => void>>()
  constructor(readonly url: string) { Socket.all.push(this) }
  addEventListener(type: string, cb: (ev: unknown) => void): void {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), cb])
  }
  send(): void { /* nothing here asks the backend */ }
  close(): void { this.readyState = Socket.CLOSED }
  fire(type: string, ev: unknown): void { this.listeners.get(type)?.forEach((cb) => cb(ev)) }
}

async function run(c: Case) {
  let now = 1_000_000
  let idle = !c.busy
  const typed: string[] = []
  const reports: Array<[string, boolean]> = []
  _resetMessagingForTest()
  const messaging = useAgentMessaging()
  messaging.configureMessaging({
    now: () => now,
    deliver: async (paneId, text) => { typed.push(`${paneId} ${/\bstep (m\d)\b/.exec(text)?.[1]}`); return true },
    isPaneIdle: () => idle,
    reportDelivery: (key, ok) => { reports.push([key, ok]) },
  })
  messaging.registerPane('pb', 'claude', 'reviewer')
  const drain = async () => {
    for (let i = 0; i < 10; i++) {
      messaging.pump()
      await new Promise((r) => setTimeout(r, 0))
    }
  }

  Socket.all = []
  vi.stubGlobal('WebSocket', Socket)
  const backend = createWsClient()
  const scope = {
    backend, messaging, isSpawnReportSend, isExternalDelivery, hasReplyRoute,
    panes: { value: [{ id: 'pb', messagingName: 'reviewer' }] },
    spawnReportSends: new Map(), deliveryToast: () => null, notifyRestore: {},
  }
  new Function(...Object.keys(scope), handler)(...Object.values(scope))
  backend.connect('ws://127.0.0.1:1/ws')
  for (const [i, labels] of c.sent.entries()) {
    if (i > 0) {
      now += c.away_s * 1000
      backend.reconnectNow('test')
    }
    const socket = Socket.all[i]
    socket.readyState = Socket.OPEN
    socket.fire('open', {})
    for (const label of labels) {
      if (i === 0 && c.lost.includes(label)) continue
      socket.fire('message', { data: JSON.stringify({
        id: `event-${label}`, type: 'agent_msg.deliver', timestamp: '',
        payload: { ...shared.message, msg_key: `key-${label}`, content: `step ${label}` },
      }) })
    }
    await drain()
  }
  const beforeIdle = [...typed]
  idle = true
  await drain()
  backend.dispose('test over')
  return { typed, reports, beforeIdle }
}

describe('a message to a pane, across what its window missed', () => {
  afterEach(() => { vi.unstubAllGlobals() })

  it.each(Object.entries(shared.cases))('%s: typed once each, in order', async (_name, c) => {
    const { typed, reports, beforeIdle } = await run(c)
    expect(typed).toEqual(c.typed.map((label) => `pb ${label}`))
    expect(reports).toEqual(c.typed.map((label) => [`key-${label}`, true]))
    if (c.busy) expect(beforeIdle).toEqual([])
  })
})
