// A message the backend gave up on (app.fail_undelivered): the sending pane is
// told once, whether or not this window has a row for that message.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ts from 'typescript'
import { _resetMessagingForTest, useAgentMessaging } from '../useAgentMessaging'

const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const start = app.indexOf("backend.on('agent_msg.delivery_result', (raw) => {")
const source = ts.transpileModule(app.slice(start, app.indexOf('\n})\n', start) + 4), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
}).outputText

const LOST = {
  msg_key: 'key-1', ok: false, reason: '{"key":"no-report"}',
  from_pane_id: 'pa', target: 'beta/reviewer', excerpt: 'please look at step 4',
}

describe('a message nobody has', () => {
  const messaging = useAgentMessaging()
  let typed: Array<[string, string]>
  let settle: (event: Record<string, unknown>) => Promise<void>

  beforeEach(() => {
    _resetMessagingForTest()
    typed = []
    messaging.configureMessaging({
      now: () => 1_000_000,
      deliver: async (paneId, text) => { typed.push([paneId, text]); return true },
      isPaneIdle: () => true,
    })
    let handle: (raw: unknown) => void = () => undefined
    const backend = { on: (_: string, cb: (raw: unknown) => void) => { handle = cb } }
    new Function('backend', 'messaging', 'settleSpawnReportSend', source)(backend, messaging, vi.fn())
    settle = async (event) => {
      handle(event)
      for (let i = 0; i < 5; i++) {
        messaging.pump()
        await new Promise((r) => setTimeout(r, 0))
      }
    }
  })

  it('tells the sender when this window has no row for it', async () => {
    messaging.registerPane('pa', 'claude', 'sender')
    await settle(LOST)
    expect(typed).toHaveLength(1)
    expect(typed[0][0]).toBe('pa')
    expect(typed[0][1]).toContain('to: beta/reviewer')
    expect(typed[0][1]).toContain('please look at step 4')
  })

  it('tells the sender once when this window has the row', async () => {
    messaging.registerPane('pa', 'claude', 'sender')
    messaging.noteOutboundMessage({
      msgKey: 'key-1', fromPaneId: 'pa', toDisplay: 'beta/reviewer', content: 'please look at step 4', crossWorkspace: true,
    })
    await settle(LOST)
    expect(typed).toHaveLength(1)
  })

  it('leaves it to the window that has the sender', async () => {
    messaging.registerPane('px', 'claude', 'other')
    await settle(LOST)
    expect(typed).toEqual([])
  })

  it('says nothing about an ordinary result without a row', async () => {
    messaging.registerPane('pa', 'claude', 'sender')
    await settle({ msg_key: 'key-1', ok: false, reason: '{"key":"no-report"}' })
    expect(typed).toEqual([])
  })
})
