// @vitest-environment happy-dom
// An answer from the pipeline's question window can meet a box on Claude's
// screen that is answered in the pane. Whoever gave it is told it did not go in.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { transformWithEsbuild } from 'vite'
import * as accountMismatch from '../../lib/accountMismatch'
import * as claudeLimitMenu from '../../lib/claudeLimitMenu'
import * as cliAwaitingInput from '../../lib/cliAwaitingInput'
import * as cliCoordination from '../../lib/cliCoordination'
import * as injectChunkSend from '../../lib/injectChunkSend'
import * as injectEcho from '../../lib/injectEcho'
import { createPaidMenuGuard } from '../../lib/paidMenuGuard'
import * as paneAnswerKeys from '../../lib/paneAnswerKeys'
import * as resumeMenuAuto from '../../lib/resumeMenuAuto'
import * as sessionMarkerTurn from '../../lib/sessionMarkerTurn'
import * as startupPrompts from '../../lib/startupPrompts'
import * as submitStall from '../../lib/submitStall'
import * as submitTurnConfirm from '../../lib/submitTurnConfirm'
import * as terminalPaidMenu from '../../lib/terminalPaidMenu'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const NAMES = ['injectText', 'onAnswerQuestion', 'triggerAutoAnswer', 'dequeueNextQuestion', 'tellAnswerNotSent', 'truncate', 'paneShowsPermissionMenu', 'lowerCaseKeys', 'paidMenuOnScreen', 'menuMayCharge', 'menuAsksToPay', 'workspaceTrustShown', 'userDialogShown', 'switchAsksQuestion']
function functionSource(name: string): string {
  const start = appSource.search(new RegExp(`(?:async )?function ${name}\\(`))
  expect(start, `${name} should exist`).toBeGreaterThan(-1)
  return appSource.slice(start, appSource.indexOf('\n}\n', start) + 2)
}
const BOXES = appSource.slice(appSource.indexOf('const QUESTION_BOX: '), appSource.indexOf('/** An automatic reply is the user'))
const KNOWN_GLOBALS = new Set(['Promise', 'Date', 'Array', 'Map', 'Set', 'Object', 'String', 'Number', 'JSON', 'Error', 'console', 'Math', 'undefined', 'RegExp'])

const RULE = '─'.repeat(60)
const ANSWER = 'Large, as it holds more'
const EMPTY = `⏺ Done.\n\n${RULE}\n❯ \n${RULE}\n  ? for shortcuts`
const choice = (rows: string[], question = 'Which size?'): string =>
  [RULE, ' ☐ Size', '', ` ${question}`, '', ...rows.map((row, i) => ` ${i ? ' ' : '❯'} ${i + 1}. ${row}`), '', ' Enter to select · ↑/↓ to navigate · Esc to cancel'].join('\n')
const CHOICE = choice(['Large', 'Small', 'Type something.'])
const permission = (command: string): string =>
  [RULE, ' Bash command', '', `   ${command}`, '', ' Do you want to proceed?', ' ❯ 1. Yes', '   2. Yes, and always allow access to /work/app from this project', '   3. No', '', ' Esc to cancel · Tab to amend'].join('\n')
const PERMISSION = permission('touch notes.txt')
const PLAN = [RULE, " Ready to code? Here is Claude's plan:", '', '   Add a page.', '', ' Would you like to proceed?', ' ❯ 1. Yes, and auto-accept edits', '   2. Yes, and manually approve edits', '   3. No, keep planning'].join('\n')

/** One Claude pane. `question` is what the run asks the user. */
async function pane(opts: { screen: string; guard: boolean }) {
  let screen = opts.screen
  let bytes = 1_000
  const toasts = { value: [] as { message: string; key?: string }[] }
  const toast = vi.fn((message: string, o: { key?: string }) => { toasts.value = [...toasts.value.filter((t) => t.key !== o.key), { message, key: o.key }] })
  const question = { paneId: 'p1', stageIndex: 0, slotLabel: 'worker', questions: [{ prompt: 'Which?', type: 'text', options: [] }] }
  const activeQuestion = { value: question as unknown }
  const typed: string[] = []
  const ref = {
    sessionId: 's1', displayStatus: 'awaiting', awaitingKind: 'permission', cleanBuffer: '',
    readScreenTail: (n: number) => screen.split('\n').slice(-n).join('\n'),
    readVisibleScreen: () => screen,
    terminalSize: () => ({ cols: 80, rows: 40 }),
    isBracketedPasteActive: () => true,
  }
  const scope: Record<string, unknown> = {
    ...accountMismatch, ...claudeLimitMenu, ...cliAwaitingInput, ...cliCoordination, ...injectChunkSend, ...injectEcho, ...paneAnswerKeys, ...resumeMenuAuto,
    ...sessionMarkerTurn, ...startupPrompts, ...submitStall, ...submitTurnConfirm, ...terminalPaidMenu,
    guardStore: { settled: { value: true }, enabled: { value: opts.guard } },
    backend: {
      send: async (type: string, payload: { data?: string }) => {
        if (type === 'pipeline.auto_answer') return { ok: true, payload: { ok: true, answer: ANSWER, answers: [ANSWER] } }
        if (type === 'terminal.input' && payload.data) {
          typed.push(payload.data)
          if (payload.data === '\r') screen = EMPTY
          else bytes += 30
        }
        return { ok: true, payload: { ok: true, pending: 0 } }
      },
    },
    notifyRestore: { toast, toasts },
    i18n: { global: { t: (key: string, params?: { pane: string }) => (params ? `${key} ${params.pane}` : key) } },
    activeQuestion, questionQueue: [], questionQueueLen: { value: 0 }, autoAnswerEnabled: { value: false }, autoAnswerPending: { value: false }, autoAnswerText: { value: '' },
    analyzerModel: { value: '' }, pipeline: { task: '', workspacePath: '' }, stagesApi: { stages: { value: [{ id: '01', title: '' }] } },
    watchers: new Map([['p1', { cancelled: false, waitingForAnswer: true, answeredAt: 0 }]]),
    paneRefs: { p1: ref },
    paidGuard: createPaidMenuGuard({ agentKey: () => 'claude', screens: () => [screen], onLeft: () => { toast('msg.left-to-user worker', { key: 'left-to-user:p1' }) } }),
    panes: { value: [{ id: 'p1', agentKey: 'claude', messagingName: 'worker', realized: true }] },
    paneScreenAgentKey: (p: { agentKey: string } | undefined) => p?.agentKey,
    paneVisibleScreen: () => screen,
    AWAITING_SCREEN_LINES: 25,
    TERMINAL_AGENT_KEY: 'terminal',
    paneClearUpdatePrompt: async () => 'none',
    updatePromptOnScreen: () => false,
    clearLeftoverPrompt: async () => {},
    paneCleanBytes: () => bytes,
    agentUsesBracketedPaste: () => true,
    injectionChunks: (body: string) => [body], flattenForInjection: (text: string) => text,
    inputBlocks: { get: () => null, onUnblocked: () => {} },
    needsInputWait: () => false,
    // The CLI painted after the text went in, none of which is the text.
    awaitEcho: async () => {
      if (screen === EMPTY) screen = EMPTY.replace('❯ ', `❯ ${ANSWER}`)
      return { outcome: 'ready', echo: 'growth' }
    },
    echoTimeoutFor: () => 8_000,
    sleep: async (ms: number) => { vi.setSystemTime(Date.now() + ms) },
    paneTurnStartedAt: new Map(), paneTurnCompleteAt: new Map(), paneLastActiveAt: new Map(),
  }
  const proxy = new Proxy(scope, {
    has: (target, key) => typeof key === 'string' && (key in target || !KNOWN_GLOBALS.has(key)),
    get: (target, key) => (key === Symbol.unscopables ? undefined : key in target ? target[key as string] : vi.fn()),
  })
  const { code } = await transformWithEsbuild(`${BOXES}\n${NAMES.map(functionSource).join('\n')}\nreturn { onAnswerQuestion, triggerAutoAnswer }`, 'AppAutoReplyEnter.ts', { loader: 'ts' })
  const app = new Function('scope', `with (scope) { return (function () {${code}})() }`)(proxy) as {
    onAnswerQuestion: (combined: string, answers: string[]) => Promise<void>
    triggerAutoAnswer: (q: unknown) => Promise<void>
  }
  return {
    byHand: () => app.onAnswerQuestion(ANSWER, [ANSWER]),
    byItself: () => app.triggerAutoAnswer(question),
    enters: () => typed.filter((d) => d === '\r').length,
    told: () => toasts.value.map((t) => t.message),
    open: () => activeQuestion.value === question,
    toast,
  }
}

describe('an answer that does not go in is told of', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(Date.UTC(2026, 11, 28, 4, 0, 0))
  })
  afterEach(() => vi.useRealTimers())

  const BOXES_UP: [string, string][] = [["the agent's own list", CHOICE], ['a permission box', PERMISSION], ['a plan', PLAN]]
  describe.each([['on', true], ['off', false]])('Guard %s', (_name, guard) => {
    it.each(BOXES_UP)('given by hand with %s up', async (_what, screen) => {
      const p = await pane({ screen, guard })
      await p.byHand()
      expect([p.enters(), p.open(), p.told()]).toEqual([0, true, ['msg.left-to-user worker']])
      await p.byHand()
      expect(p.told()).toEqual(['msg.left-to-user worker'])
    })

    it.each(BOXES_UP)('given by the run itself with %s up', async (_what, screen) => {
      const p = await pane({ screen, guard })
      await p.byItself()
      expect([p.enters(), p.open(), p.told()]).toEqual([0, true, ['msg.left-to-user worker']])
    })

    it('and one that goes in is not', async () => {
      for (const how of ['byHand', 'byItself'] as const) {
        const p = await pane({ screen: EMPTY, guard })
        await p[how]()
        expect([p.enters(), p.open(), p.toast.mock.calls]).toEqual([1, false, []])
      }
    })
  })
})
