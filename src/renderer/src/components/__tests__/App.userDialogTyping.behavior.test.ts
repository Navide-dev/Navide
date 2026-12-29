// @vitest-environment happy-dom
// Nothing Navide types may go into a sign-in or payment dialog of Claude's: a
// digit picks a row there and an Enter confirms one. The functions are lifted
// out of App.vue and read the dialog off the screen themselves.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPaidMenuGuard } from '../../lib/paidMenuGuard'
import { transformWithEsbuild } from 'vite'
import * as injectEcho from '../../lib/injectEcho'
import * as injectChunkSend from '../../lib/injectChunkSend'
import * as submitTurnConfirm from '../../lib/submitTurnConfirm'
import * as submitStall from '../../lib/submitStall'
import { requestAgentPush } from '../../lib/agentPushRequest'
import { quotaHoldsMessages, screenAsksSignIn, screenShowsLimitMenu, screenShowsUserDialog } from '../../lib/claudeLimitMenu'
import * as paneAnswerKeys from '../../lib/paneAnswerKeys'
import { screenShowsBlockingDialog } from '../../lib/sessionMarkerTurn'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function functionSource(name: string): string {
  const start = appSource.search(new RegExp(`(?:async )?function ${name}\\(`))
  expect(start, `${name} should exist`).toBeGreaterThan(-1)
  const end = appSource.indexOf('\n}\n', start)
  return appSource.slice(start, end + 2)
}

const NAMES = ['injectText', 'userDialogShown', 'switchAsksQuestion', 'deliveryHoldKey', 'paneParkedOnPrompt', 'pushDeliverAgentMessage', 'reconnectPaneMcp', 'reconnectPaneMcpInPlace',
  'userDialogNotPicker', 'setModelViaPicker', 'readModelPickerChoices', 'workspaceTrustShown', 'paneShowsPermissionMenu']
/** What paneShowsPermissionMenu tells an agent's own question by. */
const QUESTION_BOXES = appSource.slice(appSource.indexOf('const QUESTION_BOX: '), appSource.indexOf('/** An automatic reply is the user'))
const COMMANDS = ['ui.pane.setModel', 'ui.pane.listModels', 'ui.pane.setCli']
const KNOWN_GLOBALS = new Set(['Promise', 'Date', 'Array', 'Map', 'Set', 'Object', 'String', 'Number', 'JSON', 'Error', 'console', 'Math', 'undefined', 'RegExp'])

interface Lifted {
  injectText: (...args: unknown[]) => Promise<boolean>
  deliveryHoldKey: (paneId: string) => string | null
  paneParkedOnPrompt: (paneId: string) => boolean
  pushDeliverAgentMessage: (paneId: string, text: string, pushId: string) => Promise<string>
  reconnectPaneMcp: (paneId: string) => Promise<void>
  reconnectPaneMcpInPlace: (paneId: string) => Promise<unknown>
}

function commandSource(name: string): string {
  const start = appSource.indexOf(`registerCommand('${name}'`)
  expect(start, `${name} should exist`).toBeGreaterThan(-1)
  return appSource.slice(start, appSource.indexOf('\n})\n', start) + 4)
}

async function lift(scope: Record<string, unknown>): Promise<Lifted> {
  const { code } = await transformWithEsbuild(`${QUESTION_BOXES}\n${NAMES.map(functionSource).join('\n')}\n${[...COMMANDS, 'ui.pane.sendKeys'].map(commandSource).join('\n')}\nreturn { ${NAMES.join(', ')} }`, 'AppUserDialog.ts', { loader: 'ts' })
  const proxy = new Proxy(scope, {
    has: (target, key) => typeof key === 'string' && (key in target || !KNOWN_GLOBALS.has(key)),
    get: (target, key) => (key === Symbol.unscopables ? undefined : key in target ? target[key as string] : vi.fn()),
  })
  return new Function('scope', `with (scope) { return (function () {${code}})() }`)(proxy) as Lifted
}

const PAYMENT = ' Buy more usage for this month?\n ❯ 1. Go ahead\n   2. Not now\n Enter to confirm · Esc to cancel'
const SIGN_IN = ' How do you want to sign in?\n ❯ 1. With a plan\n   2. With a key'
const SIGN_IN_CODE = ' Open the page in your browser.\n Paste the code here >'
const DIALOGS: [string, string][] = [['payment', PAYMENT], ['sign-in', SIGN_IN], ['sign-in code', SIGN_IN_CODE]]

const WIDTH = 50
const box = (text: string) => [`╭${'─'.repeat(WIDTH - 2)}╮`, `│ ${text.padEnd(WIDTH - 4)} │`, `╰${'─'.repeat(WIDTH - 2)}╯`].join('\n')
const EMPTY = box('>')
const HELD = box('> [Pasted text #1 +58 lines]')
const TEXT = 'work rule line\n'.repeat(57) + 'the last line of what Navide types, long enough'
const T0 = Date.UTC(2026, 11, 26, 6, 0, 0)

/** One Claude pane. `onTyped` and `onEnter` say what its screen shows after. */
async function pane(opts: { screen: string; onTyped?: string; onEnter?: string; guard?: boolean; menuMayCharge?: boolean; scope?: Record<string, unknown> }) {
  let screen = opts.screen
  let bytes = 1_000
  const sends: { type: string; data?: string }[] = []
  const backend = {
    send: vi.fn(async (type: string, payload: { data?: string }) => {
      sends.push({ type, data: payload.data })
      if (type === 'terminal.input' && payload.data === '\r') screen = opts.onEnter ?? screen
      else if (type === 'terminal.input' && payload.data) bytes += 30
      return { ok: true, payload: { ok: true, pending: 0 } }
    }),
  }
  const ref = {
    sessionId: 's1',
    displayStatus: 'idle',
    cleanBuffer: '',
    readScreenTail: (n: number) => screen.split('\n').slice(-n).join('\n'),
    readVisibleScreen: () => screen,
    terminalSize: () => ({ cols: WIDTH, rows: 40 }),
    isBracketedPasteActive: () => true,
    awaitingKind: null,
  }
  const commands = new Map<string, (args: unknown) => Promise<unknown>>()
  const typedByOthers = vi.fn(async () => {
    screen = opts.onTyped ?? screen
    return !opts.onTyped
  })
  const app = await lift({
    menuMayCharge: () => opts.menuMayCharge ?? false,
    ...injectEcho, ...submitTurnConfirm, ...submitStall, ...injectChunkSend,
    requestAgentPush, quotaHoldsMessages, screenShowsLimitMenu, screenShowsUserDialog, screenAsksSignIn, asksQuestionMenu: paneAnswerKeys.asksQuestionMenu,
    screenShowsBlockingDialog, resumeMenuAutoOption: () => null, readStartupPrompt: () => null,
    guardStore: { settled: { value: true }, enabled: { value: opts.guard ?? true } },
    backend,
    paneRefs: { p1: ref },
    paidGuard: createPaidMenuGuard({ agentKey: () => 'claude', screens: () => [screen], onLeft: () => {} }),
    panes: { value: [{ id: 'p1', agentKey: 'claude', realized: true }] },
    registerCommand: (name: string, run: (args: unknown) => Promise<unknown>) => { commands.set(name, run) },
    acp: { owns: () => false },
    modelSwitchingPanes: new Set(),
    injectPane: typedByOthers,
    messaging: { isDelivering: () => false },
    switchPaneCli: typedByOthers,
    claudePickerLabel: () => 'Opus',
    modelSwitchDiagnostic: () => ({}),
    onModelPicker: () => false,
    onModelSwitchConfirm: () => false,
    relayedKeysAt: new Map(), ANSWER_STEP_GAP_MS: 100,
    rebuildPaneViaResume: typedByOthers,
    notifyRestore: { toast: () => {} },
    i18n: { global: { t: (key: string) => key } },
    paneScreenAgentKey: () => 'claude',
    paneVisibleScreen: () => screen,
    AWAITING_SCREEN_LINES: 25,
    settingsGet: () => opts.guard,
    // What the badge says: free. Only the screen tells of the dialog.
    messagingHoldKey: () => null,
    switchPendingHolds: { has: () => false },
    hasQueuedModel: () => false,
    waitsForSessionChoice: () => false,
    paneAgentSpec: () => ({ acceptsMidTurnInput: true }),
    paneScreenBlocked: () => false,
    matchAwaitingInput: () => false,
    paneClearUpdatePrompt: async () => 'none',
    updatePromptOnScreen: () => false,
    readAccountMismatch: () => null,
    clearLeftoverPrompt: async () => {},
    paneCleanBytes: () => bytes,
    TERMINAL_AGENT_KEY: 'terminal',
    agentUsesBracketedPaste: () => true,
    injectionChunks: (body: string) => [body],
    inputBlocks: { get: () => null, onUnblocked: () => {} },
    needsInputWait: () => false,
    awaitEcho: async () => {
      screen = opts.onTyped ?? screen
      return { outcome: 'ready', echo: 'placeholder' }
    },
    echoTimeoutFor: () => 8_000,
    sleep: async (ms: number) => { vi.setSystemTime(Date.now() + ms) },
    paneTurnStartedAt: new Map(),
    paneTurnCompleteAt: new Map([['p1', T0 - 30_000]]),
    paneLastActiveAt: new Map([['p1', T0 - 60_000]]),
    pushCooldownUntil: new Map(),
    pushUnclearAt: new Map(),
    ...opts.scope,
  })
  const evidence: { limitMenu?: boolean; leftInComposer?: boolean; enters?: number; fromAgent?: boolean } = {}
  return {
    app,
    commands,
    typedByOthers,
    evidence,
    type: (label: string) => app.injectText('s1', TEXT, label, true, undefined, evidence),
    typed: () => sends.filter((s) => s.type === 'terminal.input' && s.data).map((s) => s.data as string),
    enters: () => sends.filter((s) => s.type === 'terminal.input' && s.data === '\r').length,
    sends,
  }
}

describe('a sign-in or payment dialog is typed into by nothing Navide sends', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(T0)
  })
  afterEach(() => vi.useRealTimers())

  describe.each([['on', true], ['off', false]])('with Guard %s', (_name, guard) => {
    it.each(DIALOGS)('another pane\'s message waits for the %s dialog, and is not typed', async (_what, screen) => {
      const p = await pane({ screen, guard })
      expect(p.app.deliveryHoldKey('p1')).toBe('user-dialog')
      expect(await p.type('agent-msg')).toBe(false)
      expect(p.evidence.limitMenu).toBe(true)
      expect(p.typed()).toEqual([])
    })
  })

  it.each(['agent-spawn', 'role:Developer', 'kickoff:stage-01', 'nudge:01', 'plugin-dispatch', 'plan-execute', 'loop-start', 'mcp-reconnect'])(
    '%s does not go in either', async (label) => {
      for (const [, screen] of DIALOGS) {
        const p = await pane({ screen })
        expect(await p.type(label)).toBe(false)
        expect(p.typed()).toEqual([])
      }
    })

  it("another pane's message is not typed into a menu that could charge, the user's own is as before", async () => {
    const theirs = await pane({ screen: EMPTY, menuMayCharge: true })
    theirs.evidence.fromAgent = true
    expect(await theirs.type('agent-msg')).toBe(false)
    expect(theirs.evidence.limitMenu).toBe(true)
    expect(theirs.typed()).toEqual([])
    const own = await pane({ screen: EMPTY, menuMayCharge: true })
    expect(own.app.deliveryHoldKey('p1')).toBe(null)
    await own.type('agent-msg')
    expect(own.typed().length).toBeGreaterThan(0)
  })

  it("the user's own answer to such a menu goes in at once, whatever waits", async () => {
    for (const guard of [true, false]) {
      const screen = 'Choose your plan\n\n❯ 1. Pro\n  2. Max\n\nEnter to confirm · Esc to cancel'
      const p = await pane({ screen, guard, menuMayCharge: true, scope: {
        ...paneAnswerKeys, paneAnswerScreen: () => screen, readAccountMismatch: () => null, askedByFormerRun: () => false,
        paneRefs: { p1: { sessionId: 's1', displayStatus: 'awaiting', awaitingKind: 'permission', readScreenTail: () => screen } },
      } })
      const expected = { prompt: paneAnswerKeys.awaitingPromptText(screen), options: ['Pro', 'Max'] }
      expect(await p.commands.get('ui.pane.sendKeys')!({ paneId: 'p1', answer: { kind: 'question', option: 2 }, expected, byUser: true })).toEqual({ ok: true, sent: true })
      expect(p.typed().join('')).toContain('2')
    }
  })

  it("the user's own approval of a permission box with lower-case keys that names a price goes in", async () => {
    const screen = 'This action costs $20.\nDo you want to proceed?\n❯ 1. Yes\n  2. No\n\ntab to amend · esc to cancel'
    for (const guard of [true, false]) {
      for (const [answer, key] of [[{ kind: 'permission', choice: 'allow' }, '1'], [{ kind: 'question', option: 2 }, '2']] as const) {
        const p = await pane({ screen, guard, menuMayCharge: true, scope: {
          ...paneAnswerKeys, paneAnswerScreen: () => screen, readAccountMismatch: () => null, askedByFormerRun: () => false,
          paneRefs: { p1: { sessionId: 's1', displayStatus: 'awaiting', awaitingKind: 'permission', readScreenTail: () => screen } },
        } })
        const expected = { prompt: paneAnswerKeys.awaitingPromptText(screen), options: ['Yes', 'No'] }
        expect(await p.commands.get('ui.pane.sendKeys')!({ paneId: 'p1', answer, expected, byUser: true })).toEqual({ ok: true, sent: true })
        expect(p.typed().join('')).toContain(key)
      }
    }
  })

  it.each(DIALOGS)('a pipeline holds its text while the %s dialog is up', async (_what, screen) => {
    expect((await pane({ screen })).app.paneParkedOnPrompt('p1')).toBe(true)
    expect((await pane({ screen: EMPTY })).app.paneParkedOnPrompt('p1')).toBe(false)
  })

  it.each(['agent-msg', 'kickoff:stage-01'])('%s: no Enter when the dialog comes up after the text went in', async (label) => {
    const p = await pane({ screen: EMPTY, onTyped: PAYMENT })
    expect(await p.type(label)).toBe(false)
    expect(p.typed().length).toBeGreaterThan(0)
    expect(p.enters()).toBe(0)
    expect(p.evidence).toMatchObject({ limitMenu: true, leftInComposer: false })
  })

  it.each(['agent-msg', 'kickoff:stage-01'])('%s: no second Enter when the dialog comes up after the first', async (label) => {
    // The box still shows the paste above it: without the dialog, Enter is pressed again.
    const p = await pane({ screen: EMPTY, onTyped: HELD, onEnter: `${HELD}\n${PAYMENT}` })
    expect(await p.type(label)).toBe(true)
    expect(p.enters()).toBe(1)
    const without = await pane({ screen: EMPTY, onTyped: HELD })
    await without.type(label)
    expect(without.enters()).toBe(3)
  })

  it.each(DIALOGS)('reconnecting the tools and the model commands leave the %s dialog alone', async (_what, screen) => {
    const p = await pane({ screen })
    expect(await p.app.reconnectPaneMcpInPlace('p1')).toEqual({ sent: false, reason: 'held', hold: 'user-dialog' })
    await p.app.reconnectPaneMcp('p1')
    for (const name of COMMANDS) {
      expect(await p.commands.get(name)!({ paneId: 'p1', model: 'opus', agentKey: 'codex' })).toMatchObject({ ok: false, error_code: 'pane-busy', hold: 'user-dialog' })
    }
    expect(p.typedByOthers).not.toHaveBeenCalled()
    expect(p.sends).toEqual([])
    const free = await pane({ screen: EMPTY })
    expect(await free.app.reconnectPaneMcpInPlace('p1')).toEqual({ sent: true })
  })

  it.each(DIALOGS)('the model commands send no Esc and no restart when the %s dialog comes up under them', async (_what, screen) => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const set = await pane({ screen: EMPTY, onTyped: screen })
    expect(await set.commands.get('ui.pane.setModel')!({ paneId: 'p1', model: 'opus' })).toMatchObject({ ok: false, hold: 'user-dialog' })
    expect(set.typedByOthers).toHaveBeenCalledTimes(1) // the picker's command; no rebuild after it
    expect(set.sends).toEqual([])
    const list = await pane({ screen: EMPTY, onTyped: screen })
    expect(await list.commands.get('ui.pane.listModels')!({ paneId: 'p1' })).toMatchObject({ ok: false, error_code: 'picker-not-shown' })
    expect(list.sends).toEqual([])
    warn.mockRestore()
  })

  // An effort has the picker read before anything else is typed.
  it.each(DIALOGS)('a model asked for with an effort is refused the same way when the %s dialog comes up', async (_what, screen) => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const set = await pane({ screen: EMPTY, onTyped: screen })
    expect(await set.commands.get('ui.pane.setModel')!({ paneId: 'p1', model: 'opus', effort: 'high' }))
      .toMatchObject({ ok: false, error_code: 'pane-busy', hold: 'user-dialog' })
    expect(set.typedByOthers).toHaveBeenCalledTimes(1)
    expect(set.sends).toEqual([])
    warn.mockRestore()
  })

  it('a message handed to the CLI by its push channel presses no key', async () => {
    const p = await pane({ screen: PAYMENT })
    expect(await p.app.pushDeliverAgentMessage('p1', TEXT, 'push-1')).toBe('landed')
    expect(p.sends.map((s) => s.type)).toEqual(['agent_msg.push'])
  })
})
