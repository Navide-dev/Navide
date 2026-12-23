// @vitest-environment happy-dom
import { beforeEach, describe, expect, it } from 'vitest'
import { useAgentMessaging, _resetMessagingForTest, type MessagingDeps } from '../useAgentMessaging'
import { readAccountMismatch, resumeTypingHold } from '../../lib/accountMismatch'
import { RESUME_BOOT_MAX_MS } from '../../lib/resumeBoot'

// IDA指揮 12-09 09:31: woken with messages queued, a resumed Claude Code pane
// raised "This session belongs to another account" and the message typed in
// picked its default row, Exit Claude Code. Driven here through the real queue:
// a gate shaped like App.vue's (messagingHoldKey: pane.accountMismatch, then
// resumeTypingHold) and a deliver shaped like injectText's (the dialog read off
// the screen right before the write sends the message back to its queue).

const flush = () => new Promise((r) => setTimeout(r, 0))

const RULE = '─'.repeat(80)
const BOOTING = '/Users/me/.zshrc:source:28: no such file or directory'
const PROMPT = ['⏺ OK', RULE, '❯ ', RULE, '  ⏵⏵ auto mode on'].join('\n')
const MENU = [
  '▔'.repeat(80),
  '  This session belongs to another account',
  '  Started as    another account',
  '  Logged in as  someone@example.com',
  '  ❯ Exit Claude Code',
  '    Change login',
  '    Copy to someone@example.com and continue',
  '  Enter to confirm · Esc to exit',
].join('\n')

describe('waking a pane with a message queued, onto the account dialog', () => {
  let m: ReturnType<typeof useAgentMessaging>
  let now: number
  let screen: string
  let promptSince: number
  /** Set when the screen changes between the gate's look and the write. */
  let screenAtWrite: string | null
  let written: string[]
  let reports: Array<{ ok: boolean; reason?: string }>
  const SPAWN = 1_000_000

  const onDialog = (s: string) => readAccountMismatch('claude', s) !== null
  const deps: MessagingDeps = {
    now: () => now,
    isPaneIdle: () => {
      // pane.accountMismatch, and the prompt run it ends (syncPaneAccountMismatch).
      if (onDialog(screen)) {
        promptSince = 0
        return false
      }
      const verdict = resumeTypingHold({
        agentKey: 'claude', screen, resumeSpawnedAt: SPAWN, windowMs: RESUME_BOOT_MAX_MS,
        inputBlocked: false, promptSince, now,
      })
      promptSince = verdict.promptSince
      return !verdict.hold
    },
    deliver: async (_paneId, text) => {
      if (screenAtWrite !== null) screen = screenAtWrite
      if (onDialog(screen)) return null // back to the head of the queue, nothing written
      written.push(text)
      return true
    },
    reportDelivery: (_key, ok, reason) => {
      reports.push({ ok, reason: typeof reason === 'string' ? reason : reason?.key })
    },
  }

  beforeEach(() => {
    _resetMessagingForTest()
    now = SPAWN
    screen = BOOTING
    promptSince = 0
    screenAtWrite = null
    written = []
    reports = []
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('ida', 'claude', 'IDA指揮')
    expect(m.acceptRemoteMessage({
      msgKey: 'ida-planner:mcp:b8313f7a', targetPaneId: 'ida', fromDisplay: 'IDA/IDA統籌', content: '修正後回報', rateLimit: true,
    })).toBe(true)
  })

  async function tick(at: number, next: string): Promise<void> {
    now = SPAWN + at * 1_000
    screen = next
    m.pump()
    await flush()
    await flush()
  }

  it('holds it through the boot and the dialog, then types it once', async () => {
    await tick(3, BOOTING) // the old boot hold opened here on an early push channel
    await tick(5, PROMPT) // the conversation and its box repaint first
    await tick(6, MENU) // then the dialog, its cursor on Exit
    await tick(8, MENU)
    expect(written).toEqual([])
    await tick(9, PROMPT) // copied: the prompt is back
    await tick(10, PROMPT)
    await tick(11, PROMPT)
    expect(written).toEqual([])
    await tick(12, PROMPT)
    expect(written).toHaveLength(1)
    await tick(13, PROMPT)
    await tick(20, PROMPT)
    expect(written).toHaveLength(1)
    expect(m.queuedCountFor('ida')).toBe(0)
    expect(reports.filter((r) => !r.ok)).toEqual([])
  })

  it('puts it back when the dialog comes up between the gate and the write, and types it once after', async () => {
    await tick(5, PROMPT)
    await tick(7, PROMPT)
    screenAtWrite = MENU // the gate saw the prompt; the write sees the dialog
    await tick(8, PROMPT)
    screenAtWrite = null
    expect(written).toEqual([])
    expect(m.queuedCountFor('ida')).toBe(1)
    expect(m.messages.value.find((x) => x.correlationId === 'ida-planner:mcp:b8313f7a')?.status).toBe('queued')
    await tick(9, MENU)
    await tick(10, PROMPT)
    await tick(12, PROMPT)
    expect(written).toEqual([])
    await tick(13, PROMPT)
    expect(written).toHaveLength(1)
    await tick(20, PROMPT)
    expect(written).toHaveLength(1)
    expect(reports.filter((r) => !r.ok)).toEqual([])
  })
})
