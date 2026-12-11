import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it } from 'vitest'
import { useAgentMessaging, _resetMessagingForTest, type MessagingDeps } from '../useAgentMessaging'

// 0.2.57: a message to a reclaimed pane (a restore placeholder) opens it. An MSG
// block naming one pane asks for that with `openTarget`; a broadcast never does.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

describe('openTarget on a sent message', () => {
  let m: ReturnType<typeof useAgentMessaging>
  let opened: string[]
  let routed: Array<Record<string, unknown>>

  beforeEach(() => {
    _resetMessagingForTest()
    opened = []
    routed = []
    const deps: MessagingDeps = {
      now: () => 1_000_000,
      deliver: async () => true,
      // A placeholder is never idle: its queue waits for it to be opened.
      isPaneIdle: () => false,
      openPlaceholder: (paneId) => opened.push(paneId),
      routeRemote: async (args) => {
        routed.push(args)
        return { ok: true }
      },
    }
    m = useAgentMessaging()
    m.configureMessaging(deps)
    m.registerPane('sender-id', 'claude', 'sender')
    m.registerPane('sleeper-id', 'claude', 'sleeper')
  })

  it('asks to open the target, with the message already on its queue', () => {
    const msg = m.sendMessage('sender', 'sleeper', 'report', { openTarget: true })
    expect(msg.status).toBe('queued')
    expect(opened).toEqual(['sleeper-id'])
  })

  it('opens nothing without it', () => {
    m.sendMessage('sender', 'sleeper', 'report')
    expect(opened).toEqual([])
  })

  it('opens nothing for a message that was refused', () => {
    m.sendMessage('sender', 'sender', 'to myself', { openTarget: true })
    expect(opened).toEqual([])
  })

  it('a person resending a row to one pane asks to open it', () => {
    const first = m.sendMessage('sender', 'sleeper', 'report')
    expect(m.cancelMessage(first.id)).toBe(true)
    expect(opened).toEqual([])
    const again = m.retryMessage(first.id)
    expect(again?.status).toBe('queued')
    expect(opened).toEqual(['sleeper-id'])
  })

  it('carries it to the window that holds a target in another workspace', async () => {
    m.sendMessage('sender', 'beta/sleeper', 'report', { openTarget: true })
    m.sendMessage('sender', 'beta/other', 'report')
    await new Promise((r) => setTimeout(r, 0))
    expect(routed.map((r) => r.openTarget)).toEqual([true, undefined])
    expect('openTarget' in routed[1]).toBe(false)
  })
})

describe('who asks for it in App.vue', () => {
  it('an MSG block naming one pane does, a broadcast does not', () => {
    expect(appSource).toContain(
      'messaging.sendMessage(senderName, msg.target, msg.content, { replyTo: msg.replyTo, openTarget: true })',
    )
    const broadcast = appSource.indexOf('messaging.sendBroadcast(senderName, msg.content, {')
    const end = appSource.indexOf('} else {', broadcast)
    expect(end).toBeGreaterThan(broadcast)
    expect(appSource.slice(broadcast, end)).not.toContain('openTarget')
  })

  it('the window opens a placeholder through the shared message open, and only a placeholder', () => {
    const at = appSource.indexOf('openPlaceholder: (paneId) => {')
    const body = appSource.slice(at, at + 400)
    expect(body).toContain('?.realized !== false) return')
    expect(body).toContain('openPlaceholderForMessage(paneId)')
  })

  it('a routed MSG block tells the backend to open it', () => {
    expect(appSource).toContain('...(args.openTarget ? { open_target: true } : {}),')
  })
})
