// @vitest-environment happy-dom
// The line that ties a new pane to its session file is pasted at launch and
// submitted with Enter. On a folder trust dialog that Enter trusted the folder
// for the user. These run the real App functions on the real screen reading.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPaidMenuGuard } from '../../lib/paidMenuGuard'
import { transformWithEsbuild } from 'vite'
import { matchAwaitingInput } from '../../lib/cliAwaitingInput'
import { screenShowsBlockingDialog } from '../../lib/sessionMarkerTurn'
import { answerPromptText, parseMenuOptions } from '../../lib/paneAnswerKeys'
import { createKickoffReporter } from '../../lib/spawnKickoff'
import { injectStandaloneTask } from '../../lib/standalonePaneTask'
import { answerStartupPrompt, decideStartupPrompt, readStartupPrompt, settleStartupPrompts, waitStartupPromptGone } from '../../lib/startupPrompts'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const KNOWN_GLOBALS = new Set(['Promise', 'Date', 'Array', 'Map', 'Set', 'Object', 'String', 'Number', 'JSON', 'Error', 'console', 'Math', 'undefined', 'RegExp'])

async function appFunction(name: string, scope: Record<string, unknown>): Promise<(...args: unknown[]) => any> {
  const start = appSource.search(new RegExp(`(?:async )?function ${name}\\(`))
  expect(start, `${name} should exist`).toBeGreaterThan(-1)
  const source = appSource.slice(start, appSource.indexOf('\n}\n', start) + 2)
  const { code } = await transformWithEsbuild(`${source}\nreturn ${name}`, 'AppSessionMarker.ts', { loader: 'ts' })
  const proxy = new Proxy(scope, {
    has: (target, key) => typeof key === 'string' && (key in target || !KNOWN_GLOBALS.has(key)),
    get: (target, key) => (key === Symbol.unscopables ? undefined : key in target ? target[key as string] : vi.fn()),
  })
  return new Function('scope', `with (scope) { return (function () {${code}})() }`)(proxy)
}

const fixture = (name: string): string => readFileSync(resolve(process.cwd(), 'src/renderer/src/lib/__tests__/fixtures', name), 'utf8')
const DIALOGS: Array<[string, string, string]> = [
  // Both captured from the CLI.
  ['Pi', 'pi', fixture('pi-0.84.0-project-trust.txt')],
  ['Copilot', 'copilot', fixture('cli-prompts/copilot-folder-trust.txt')],
  // Not a capture: any other CLI asking in words Navide knows (startupPrompts).
  ['another CLI', 'antigravity', [
    ' You are in /Users/alex/proj',
    '',
    ' Trust this folder? It can be read, edited and run from here.',
    '',
    ' › 1. Trust and continue',
    '   2. Open restricted',
  ].join('\n')],
]
const COMPOSER = [` ╭${'─'.repeat(40)}╮`, ` │ > ${' '.repeat(37)}│`, ` ╰${'─'.repeat(40)}╯`].join('\n')
const MARKER = '\x1b[200~<!-- agent-team-session: at-pane:p1 -->\x1b[201~'

type On = { slept?: (count: number, show: (next: string) => void) => void; pasted?: (show: (next: string) => void) => void }

/** A pane that shows `first`. `slept` runs after each wait, `pasted` after the
 *  marker's paste; both may change the screen. */
async function paneOn(agentKey: string, first: string, on: On = {}, workspacePath = '') {
  let shown = first
  let sleeps = 0
  const show = (next: string): void => { shown = next }
  const typed: Array<{ data: string; over: string }> = []
  const reports: Array<{ after: number; payload: Record<string, unknown> }> = []
  const start = Date.now()
  const pane = { id: 'p1', agentKey, workspacePath, sessionMarker: 'at-pane:p1' }
  const scope: Record<string, unknown> = {
    matchAwaitingInput, screenShowsBlockingDialog, readStartupPrompt, decideStartupPrompt, answerStartupPrompt,
    panes: { value: [pane] },
    paneRefs: { p1: {
      sessionId: 's1', readScreenTail: () => shown, readVisibleScreen: () => shown,
      get displayStatus() { return shown === COMPOSER ? 'idle' : 'awaiting' },
    } },
    paneVisibleScreen: () => shown,
    // The composer holds the marker once it is pasted.
    paidGuard: createPaidMenuGuard({ agentKey: () => 'claude',
      screens: () => [shown === COMPOSER && typed.some((t) => t.data === MARKER) ? COMPOSER.replace('> ', '> <!-- agent-team-session: at-pane:p1 --> ') : shown], onLeft: () => {},
    }),
    echoTimeoutFor: () => 6_000,
    paneScreenAgentKey: (p?: { agentKey: string }) => p?.agentKey,
    paneAlive: () => true,
    heldStarts: { settled: async () => {}, mayAnswer: async () => true, queueTask: () => false, trustWaits: () => false },
    waitForStartupActivity: async () => true,
    sleep: async (ms: number) => {
      vi.setSystemTime(Date.now() + ms)
      on.slept?.(++sleeps, show)
    },
    AWAITING_SCREEN_LINES: 25,
    STARTUP_PROMPT_SCREEN_LINES: 60,
    STARTUP_PROMPT_KEY_SETTLE_MS: 700,
    BLOCKING_DIALOG_TIMEOUT_MS: 300_000,
    BRACKETED_PASTE_START: '\x1b[200~',
    BRACKETED_PASTE_END: '\x1b[201~',
    backend: {
      send: async (type: string, payload: { data: string }) => {
        if (type === 'agent_spawn.kickoff') reports.push({ after: Date.now() - start, payload: { ...payload } })
        if (type !== 'terminal.input') return
        typed.push({ data: payload.data, over: shown })
        if (payload.data === MARKER) on.pasted?.(show)
        // The dialog takes Enter as the row its cursor is on.
        else if (payload.data === '\r' && shown === first) show(COMPOSER)
      },
    },
  }
  for (const name of ['sessionMarkerLine', 'startupPromptDeps', 'answerWorkspaceTrust', 'workspaceTrustShown', 'paneScreenBlocked', 'waitForBlockingDialogClear']) {
    scope[name] = await appFunction(name, scope)
  }
  scope.sendSessionMarkerBootstrap = await appFunction('sendSessionMarkerBootstrap', scope)
  return { pane, scope, typed, reports, screen: () => shown }
}

async function launch(agentKey: string, first: string, on: On = {}) {
  const { pane, scope, typed } = await paneOn(agentKey, first, on)
  const sent = await (scope.sendSessionMarkerBootstrap as (...args: unknown[]) => Promise<boolean>)(pane, 'tag')
  return { sent, typed }
}

/** cli_open_agent opens a pane on `dialog` with a task; the user answers after
 *  `answeredAfter` ms. With a parent pane, or `standalone` without one. */
async function open(agentKey: string, dialog: string, answeredAfter: number, standalone = false, workspacePath = '') {
  const start = Date.now()
  const { scope, typed, reports, screen } = await paneOn(agentKey, dialog, {
    slept: (_count, show) => { if (Date.now() - start >= answeredAfter) show(COMPOSER) },
  }, workspacePath)
  Object.assign(scope, {
    answerPromptText, parseMenuOptions, createKickoffReporter, settleStartupPrompts, waitStartupPromptGone,
    promptReadyNow: () => screen() === COMPOSER,
    waitForPromptReady: async () => true,
    renderSpawnKickoff: (task: string) => task,
    normalizeForMatch: (text: string) => text,
    injectPane: async (_id: string, text: string) => { typed.push({ data: text, over: screen() }); return true },
    runKickoffAttempts: async (loop: { inject: (attempt: number) => Promise<object> }) => ({
      ...await loop.inject(1), settled: true, outcome: 'sent',
    }),
    STARTUP_PROMPT_WATCH_MS: 15_000,
    STARTUP_PROMPT_HOLD_MS: 600_000,
  })
  for (const name of ['reportHeldPrompt', 'waitTrustAnswered', 'holdKickoffForStartupPrompt']) {
    if (appSource.includes(`function ${name}(`)) scope[name] = await appFunction(name, scope)
  }
  if (standalone) {
    const report = createKickoffReporter({
      requestId: 'r1', paneId: 'p1',
      send: (payload) => { void (scope.backend as { send: (type: string, payload: object) => unknown }).send('agent_spawn.kickoff', payload) },
    })
    const deps = (await appFunction('standaloneTaskDeps', scope))(report)
    await injectStandaloneTask('p1', 'the task', 'mcp-task', deps, { report })
  } else {
    await (await appFunction('kickoffRequestedPane', scope))('p1', 'lead', 'the task', 'r1')
  }
  return { typed, reports }
}

describe('the session marker of a pane that opens on a folder trust dialog', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(Date.UTC(2026, 11, 25))
  })
  afterEach(() => vi.useRealTimers())

  it.each(DIALOGS)('%s: goes in once the user has answered, never into the dialog', async (_name, agentKey, dialog) => {
    const { sent, typed } = await launch(agentKey, dialog, { slept: (count, show) => { if (count === 3) show(COMPOSER) } })
    expect(typed).toEqual([{ data: MARKER, over: COMPOSER }, { data: '\r', over: COMPOSER }])
    expect(sent).toBe(true)
  })

  it.each(DIALOGS)('%s: no Enter when the dialog comes up after the paste', async (_name, agentKey, dialog) => {
    const { sent, typed } = await launch(agentKey, COMPOSER, { pasted: (show) => show(dialog) })
    expect(typed.map((t) => t.data)).toEqual([MARKER])
    expect(sent).toBe(false)
  })

  it('is not sent at all while nobody answers', async () => {
    const { sent, typed } = await launch('pi', DIALOGS[0][2])
    expect(typed).toEqual([])
    expect(sent).toBe(false)
  })

  // cli_open_agent stops waiting for an answer after 240 s.
  it.each([
    ['Pi, a pane with a parent', DIALOGS[0], false],
    ['Copilot, a pane with a parent', DIALOGS[1], false],
    ['Copilot, a pane without one', DIALOGS[1], true],
  ] as const)('%s: its opener hears of the dialog as the wait begins, and the task goes in after it', async (_name, [, agentKey, dialog], standalone) => {
    const { typed, reports } = await open(agentKey, dialog, 250_000, standalone)
    expect(reports).toHaveLength(1)
    expect(reports[0].payload).toMatchObject({
      request_id: 'r1', kickoff: 'blocked-by-prompt',
      prompt: answerPromptText(dialog), options: parseMenuOptions(dialog),
    })
    expect(reports[0].after).toBeLessThan(1_000)
    expect(typed).toEqual([MARKER, '\r', 'the task'].map((data) => ({ data, over: COMPOSER })))
  })

  // The first look at a new pane (dismissStartupDialog) is over once its screen
  // is quiet; it is a stand-in here, so this dialog is one that came up later.
  it('that names the pane\'s own folder: Navide answers it, and nobody is told to', async () => {
    const [, agentKey, dialog] = DIALOGS[2]
    const { typed, reports } = await open(agentKey, dialog, Infinity, false, '/Users/alex/proj')
    expect(typed).toEqual([
      { data: '\r', over: dialog },
      ...[MARKER, '\r', 'the task'].map((data) => ({ data, over: COMPOSER })),
    ])
    expect(reports.map((r) => r.payload.kickoff)).toEqual(['sent'])
  })

  it('that names another folder: left to the user, and said at once', async () => {
    const [, agentKey, dialog] = DIALOGS[2]
    const { typed, reports } = await open(agentKey, dialog, 20_000, false, '/Users/alex/other')
    expect(reports.map((r) => r.payload.kickoff)).toEqual(['blocked-by-prompt'])
    expect(reports[0].after).toBeLessThan(1_000)
    expect(typed).toEqual([MARKER, '\r', 'the task'].map((data) => ({ data, over: COMPOSER })))
  })

  it('answered after the marker gave up: the task still goes in, the marker does not', async () => {
    const { typed, reports } = await open('copilot', DIALOGS[1][2], 360_000)
    expect(typed).toEqual([{ data: 'the task', over: COMPOSER }])
    expect(reports.map((r) => r.payload.kickoff)).toEqual(['blocked-by-prompt'])
  })

  it('goes in at once, with its Enter, when there is no dialog', async () => {
    const { sent, typed } = await launch('pi', COMPOSER)
    expect(typed.map((t) => t.data)).toEqual([MARKER, '\r'])
    expect(sent).toBe(true)
  })
})
