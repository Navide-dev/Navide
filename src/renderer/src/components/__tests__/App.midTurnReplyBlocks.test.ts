// @vitest-environment happy-dom
// MSG blocks an agent writes before its turn's last words reach their panes at
// the turn's end: the two App.vue functions run here against the real gate,
// parser and message queue.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it } from 'vitest'
import { transformWithEsbuild } from 'vite'
import { createMessagingTurnGate } from '../../lib/cliCoordination'
import { createUnreadReplies } from '../../lib/unreadReplies'
import {
  collectTurnMessages, isChannelTarget, renderFallbackReport, renderFormatNotice, type TurnMsgItem,
} from '../../lib/agentMessaging'
import {
  _resetMessagingForTest, isBroadcastTarget, NOTICE_SENDER, useAgentMessaging,
} from '../../composables/useAgentMessaging'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function functionSource(name: string): string {
  const start = appSource.indexOf(`\nfunction ${name}(`)
  expect(start, `${name} should exist`).toBeGreaterThan(-1)
  return appSource.slice(start, appSource.indexOf('\n}\n', start) + 2)
}

const BOOT = Date.UTC(2026, 11, 25, 5, 0, 0)
const at = (s: number) => new Date(BOOT + s * 1000).toISOString()
const block = (to: string, body: string, re = '') =>
  `---MSG-START--- to: ${to}${re ? ` re: ${re}` : ''}\n${body}\n---MSG-END---`
const item = (s: number, text: string): TurnMsgItem => ({ text, timestamp: at(s) })

type TurnEnd = (paneId: string, text: string, timestamp: string, items?: TurnMsgItem[]) => void
interface Pane { id: string; messagingName: string; workspacePath: string; spawnedByName?: string; spawnReportPending?: boolean }

let m: ReturnType<typeof useAgentMessaging>
let panes: Pane[]
/** The `re:` of every message handed to the queue. */
let replies: (string | undefined)[]
let turnEnd: TurnEnd

async function openWindow(bootMs = BOOT): Promise<TurnEnd> {
  const { code } = await transformWithEsbuild(
    `${functionSource('settleSpawnReport')}\n${functionSource('onTurnCompleteForMessaging')}\nreturn onTurnCompleteForMessaging`,
    'AppMidTurn.ts', { loader: 'ts' },
  )
  const deps: Record<string, unknown> = {
    panes: { value: panes },
    turnTextGate: createMessagingTurnGate(bootMs),
    unreadReplies: createUnreadReplies(),
    TURN_TEXT_REPLAY_TOLERANCE_MS: 60_000,
    messaging: {
      ...m,
      sendMessage: (...args: Parameters<typeof m.sendMessage>) => {
        replies.push(args[3]?.replyTo)
        return m.sendMessage(...args)
      },
    },
    collectTurnMessages, isBroadcastTarget, isChannelTarget, renderFallbackReport, renderFormatNotice, NOTICE_SENDER,
    normWs: (path: string) => path,
    persistPaneReportDebt: () => {},
    handleSpawnRequestsForTurn: async () => {},
    recordDiagnostic: () => {},
  }
  return new Function(...Object.keys(deps), code)(...Object.values(deps)) as TurnEnd
}

/** Every message the window made, oldest first. */
const made = () => [...m.messages.value].sort((a, b) => a.id - b.id)
const sent = () => made().filter((x) => x.from !== NOTICE_SENDER).map((x) => [x.to, x.content])
const notices = () => made().filter((x) => x.from === NOTICE_SENDER).length

beforeEach(async () => {
  _resetMessagingForTest()
  m = useAgentMessaging()
  m.configureMessaging({ now: () => BOOT, deliver: async () => true, isPaneIdle: () => false })
  replies = []
  panes = ['writer', 'boss', 'peer', 'third'].map((name) => ({ id: name, messagingName: name, workspacePath: '/w' }))
  for (const pane of panes) m.registerPane(pane.id, 'claude', pane.messagingName)
  turnEnd = await openWindow()
})

describe('blocks written before the turn\'s last words', () => {
  it('sends one written before a tool call', () => {
    turnEnd('writer', 'all done', at(9), [item(1, block('boss', 'answer'))])
    expect(sent()).toEqual([['boss', 'answer']])
  })

  it('sends every block of the turn in the order written', () => {
    turnEnd('writer', block('third', 'third'), at(9), [
      item(1, block('boss', 'first')), item(2, block('peer', 'second')),
    ])
    expect(sent()).toEqual([['boss', 'first'], ['peer', 'second'], ['third', 'third']])
  })

  it('sends both of two different messages to one pane, the first one first', () => {
    turnEnd('writer', block('boss', 'final'), at(9), [item(1, block('boss', 'draft'))])
    expect(sent()).toEqual([['boss', 'draft'], ['boss', 'final']])
  })

  it('sends a repeat of an earlier message once, and a different re: as another', () => {
    turnEnd('writer', block('boss', 'same', 'k1'), at(9), [
      item(1, block('boss', 'same', 'k1')), item(2, block('boss', 'same', 'k2')),
    ])
    expect(sent()).toEqual([['boss', 'same'], ['boss', 'same']])
    expect(replies).toEqual(['k1', 'k2'])
  })

  it('leaves two equal blocks inside one message as they were', () => {
    turnEnd('writer', `${block('boss', 'x')}\n${block('boss', 'x')}`, at(9))
    expect(sent()).toHaveLength(2)
  })

  it('leaves a block for a chat to the backend, which posts it, and sends the pane its own', () => {
    // The chat's side: test_turn_msgs_e2e.py, one post for the same turn.
    turnEnd('writer', 'done', at(9), [item(1, block('telegram:alice', 'hi')), item(2, block('peer', 'yo'))])
    expect(made().map((x) => [x.to, x.status, x.route])).toEqual([
      ['telegram:alice', 'delivered', 'channel'], ['peer', 'queued', undefined],
    ])
    expect(notices()).toBe(0)
  })

  it.each([
    ['in ``` ', `\`\`\`\n${block('boss', 'x')}\n\`\`\``],
    ['in ~~~', `~~~\n${block('boss', 'x')}\n~~~`],
    ['indented', block('boss', 'x').replace(/^/gm, '  ')],
  ])('neither sends nor reports a quoted one: %s', (_name, text) => {
    turnEnd('writer', 'done', at(9), [item(1, text)])
    expect(made()).toEqual([])
  })

  it('is not hidden by a fence an earlier message left open', () => {
    turnEnd('writer', 'done', at(9), [item(1, '```\nleft open'), item(2, block('boss', 'x'))])
    expect(sent()).toEqual([['boss', 'x']])
  })

  it('a missing end marker affects its own message only', () => {
    turnEnd('writer', 'done', at(9), [
      item(1, '---MSG-START--- to: boss\nno end'), item(2, block('peer', 'x')),
    ])
    expect(sent()).toEqual([['boss', 'no end'], ['peer', 'x']])
  })

  it('reports unreadable blocks once a turn, also when it ends in two halves', () => {
    const bad = '---MSG-START--- boss\nx\n---MSG-END---'
    turnEnd('writer', '', at(8), [item(1, bad), item(2, bad)])
    turnEnd('writer', bad, at(9), [item(1, bad), item(2, bad)])
    expect(sent()).toEqual([])
    expect(notices()).toBe(1)
  })
})

describe('the same turn reported more than once', () => {
  const early = [item(1, block('boss', 'answer'))]

  it.each([['its own time', 9], ['the time of the words', 8]])(
    'a wordless half and then the words, with %s: each sent once', (_name, second) => {
      turnEnd('writer', '', at(8), early)
      expect(sent()).toEqual([['boss', 'answer']])
      turnEnd('writer', block('peer', 'last'), at(second), early)
      expect(sent()).toEqual([['boss', 'answer'], ['peer', 'last']])
    })

  it('sends once when the turn never gets words', () => {
    turnEnd('writer', '', at(8), early)
    turnEnd('writer', '', at(8), early)
    expect(sent()).toEqual([['boss', 'answer']])
  })

  it('sends once when a turn end is handled twice', () => {
    turnEnd('writer', 'done', at(9), early)
    turnEnd('writer', 'done', at(9), early)
    expect(sent()).toEqual([['boss', 'answer']])
  })

  it('sends two messages written at the same moment', () => {
    turnEnd('writer', 'done', at(9), [item(1, block('boss', 'a')), item(1, block('boss', 'b'))])
    expect(sent()).toEqual([['boss', 'a'], ['boss', 'b']])
  })

  it('judges a restart replay by the turn\'s end, not by when the block was written', async () => {
    const reloaded = await openWindow(BOOT + 600_000)
    reloaded('writer', 'done', at(9), early) // ended long before this window opened
    expect(sent()).toEqual([])
    reloaded('writer', 'done', at(660), [item(2, block('boss', 'mid-reload'))])
    expect(sent()).toEqual([['boss', 'mid-reload']])
  })

  it('is as before for a CLI that does not say', () => {
    turnEnd('writer', block('boss', 'x'), at(9))
    turnEnd('writer', '', at(10))
    expect(sent()).toEqual([['boss', 'x']])
  })
})

describe('the report a spawned pane owes', () => {
  beforeEach(() => Object.assign(panes[0], { spawnedByName: 'boss', spawnReportPending: true }))

  it('is settled by a block written before the last words: no stand-in', () => {
    turnEnd('writer', 'waiting', at(9), [item(1, block('boss', 'report'))])
    expect(sent()).toEqual([['boss', 'report']])
    expect(panes[0].spawnReportPending).toBe(false)
  })

  it('waits for the words when a wordless half carries nothing for the parent', () => {
    const early = [item(1, block('peer', 'fyi'))]
    turnEnd('writer', '', at(8), early)
    expect(panes[0].spawnReportPending).toBe(true)
    turnEnd('writer', 'the outcome', at(9), early)
    expect(sent()).toEqual([['peer', 'fyi'], ['boss', renderFallbackReport('the outcome')]])
    expect(panes[0].spawnReportPending).toBe(false)
  })
})

it('hands the turn end\'s earlier messages over, but not those of a marker turn', () => {
  expect(appSource).toContain("ev.timestamp ?? '', markerReply ? [] : ev.turn_msg_items, false, ev.session_id)")
})
