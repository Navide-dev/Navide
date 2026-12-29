// @vitest-environment happy-dom
// A pane parked on its CLI's folder trust dialog does not read as awaiting, so
// a message was typed into it. The dialog takes an Enter, or a newline in the
// text, as the row its cursor is on. These run the real App functions on the
// real screen reading, with IO replaced at the boundaries.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPaidMenuGuard } from '../../lib/paidMenuGuard'
import { transformWithEsbuild } from 'vite'
import * as injectEcho from '../../lib/injectEcho'
import * as injectChunkSend from '../../lib/injectChunkSend'
import * as submitTurnConfirm from '../../lib/submitTurnConfirm'
import * as submitStall from '../../lib/submitStall'
import { createHeldPaneStarts, type HeldPaneStartsDeps } from '../../lib/heldPaneStarts'
import { loginCommandFor } from '../../lib/cliLoginExpired'
import { screenShowsLoginStep } from '../../lib/claudeLoginStep'
import { screenShowsResumeMenu } from '../../lib/paneRescue'
import { acceptStartupTrust } from '../../lib/startupTrust'
import { answerStartupPrompt, decideStartupPrompt, readStartupPrompt } from '../../lib/startupPrompts'
import { useAgentMessaging, _resetMessagingForTest } from '../../composables/useAgentMessaging'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const KNOWN_GLOBALS = new Set(['Promise', 'Date', 'Array', 'Map', 'Set', 'Object', 'String', 'Number', 'JSON', 'Error', 'console', 'Math', 'undefined', 'RegExp'])

async function appFunction(name: string, scope: Record<string, unknown>): Promise<(...args: unknown[]) => any> {
  const start = appSource.search(new RegExp(`(?:async )?function ${name}\\(`))
  expect(start, `${name} should exist`).toBeGreaterThan(-1)
  const source = appSource.slice(start, appSource.indexOf('\n}\n', start) + 2)
  const { code } = await transformWithEsbuild(`${source}\nreturn ${name}`, 'AppTrustDialog.ts', { loader: 'ts' })
  scope = { paidGuard: createPaidMenuGuard({ agentKey: () => 'claude', screens: () => [''], onLeft: () => {} }), ...scope }
  const proxy = new Proxy(scope, {
    has: (target, key) => typeof key === 'string' && (key in target || !KNOWN_GLOBALS.has(key)),
    get: (target, key) => (key === Symbol.unscopables ? undefined : key in target ? target[key as string] : vi.fn()),
  })
  return new Function('scope', `with (scope) { return (function () {${code}})() }`)(proxy)
}

const claudeDialog = (rows: string[]): string => [
  ' Accessing workspace:',
  '',
  ' /Users/alex/proj',
  '',
  ' Quick safety check: Is this a project you created or one you trust? (Like your own code, a well-known',
  " open source project, or work from your team). If not, take a moment to review what's in this folder first.",
  '',
  " Claude Code'll be able to read, edit, and execute files here.",
  '',
  ' Security guide',
  '',
  ...rows,
  '',
  ' Enter to confirm · Esc to cancel',
].join('\n')

const RESUME_MENU = [
  ' This session is 3d 4h old and 412.3k tokens.',
  '',
  ' ❯ 1. Resume from summary (instant, recommended)',
  '   2. Resume full session as-is',
  "   3. Don't ask me again",
  '',
  ' Enter to confirm · Esc to cancel',
].join('\n')

const LOGIN_STEPS: Array<[string, string]> = [
  ['the method menu (2.1.327)', readFileSync(resolve(process.cwd(), 'src/renderer/src/lib/__tests__/fixtures/claude-2.1.327-first-run-login-method.txt'), 'utf8')],
  // Rebuilt around the prompt the official docs quote, not a capture.
  ['the code prompt', [' Browser did not open? Use the url below to sign in', '', ' Paste code here if prompted >'].join('\n')],
]

const DIALOGS: Array<[string, string, string]> = [
  // Not a v2.1.339 capture: the wording is 2.1.329's, the rows are rebuilt from
  // a description of v2.1.339 (no numbers, the cursor on "No, exit").
  ['Claude Code, no numbers, on "No, exit"', 'claude', claudeDialog([' ❯ No, exit', '   Yes, I trust this folder'])],
  ['Claude Code, numbered, on "Yes"', 'claude', claudeDialog([' ❯ 1. Yes, I trust this folder', '   2. No, exit'])],
  ['Codex', 'codex', [
    ' You are in /Users/alex/proj',
    '',
    ' Trust this folder? Codex can read, edit, and run files here, subject to your permission settings.',
    '',
    ' › 1. Trust and continue',
    '   2. Open restricted',
  ].join('\n')],
]
const COMPOSER = [` ╭${'─'.repeat(40)}╮`, ` │ > ${' '.repeat(37)}│`, ` ╰${'─'.repeat(40)}╯`].join('\n')
const FOLDER = '/Users/alex/proj'
const DOWN = '\x1b[B'
const MESSAGE = '[Navide MSG] from: lead\nplease look at the build'

/** injectText on a pane showing `screen`; `echo` runs while the echo is
 *  watched, and any repaint then reads as the text having landed. */
async function send(agentKey: string, screen: string, echo: (show: (next: string) => void) => void = () => {}) {
  let shown = screen
  let bytes = 1_000
  const typed: string[] = []
  const injectText = await appFunction('injectText', {
    ...injectEcho, ...submitTurnConfirm, ...submitStall, ...injectChunkSend,
    readStartupPrompt, screenShowsLoginStep, loginCommandFor,
    backend: {
      send: async (_type: string, payload: { data: string }) => {
        typed.push(payload.data)
        bytes += 30
        // The CLI draws what it takes in its box.
        if (payload.data === MESSAGE && shown === COMPOSER) {
          const [first, second] = MESSAGE.split('\n').map((line) => line.padEnd(37))
          shown = COMPOSER.replace(`> ${' '.repeat(37)}│`, `> ${first}│\n │   ${second}│`)
        }
        return { ok: true, payload: { ok: true, pending: 0 } }
      },
    },
    paneRefs: { p1: {
      sessionId: 's1', displayStatus: 'idle', cleanBuffer: '', awaitingKind: null,
      readScreenTail: () => shown, readVisibleScreen: () => shown,
      terminalSize: () => ({ cols: 120, rows: 40 }), isBracketedPasteActive: () => true,
    } },
    panes: { value: [{ id: 'p1', agentKey }] },
    paidGuard: createPaidMenuGuard({ agentKey: () => agentKey, screens: () => [shown], onLeft: () => {} }),
    paneCleanBytes: () => bytes,
    TERMINAL_AGENT_KEY: 'terminal',
    agentUsesBracketedPaste: () => true,
    paneMultilineRefusal: () => false,
    injectionChunks: (body: string) => [body],
    inputBlocks: { get: () => null, onUnblocked: () => {} },
    needsInputWait: () => false,
    awaitEcho: async () => {
      echo((next) => { shown = next })
      return { outcome: 'ready', echo: 'growth' }
    },
    echoTimeoutFor: () => 8_000,
    sleep: async (ms: number) => { vi.setSystemTime(Date.now() + ms) },
    paneTurnStartedAt: new Map(), paneTurnCompleteAt: new Map(), paneLastActiveAt: new Map(),
  })
  const evidence: { accountDialog?: boolean } = {}
  const ok = await injectText('s1', MESSAGE, undefined, true, undefined, evidence)
  return { ok, typed, evidence }
}

describe('a message for a pane parked on the folder trust dialog', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(Date.UTC(2026, 11, 25))
  })
  afterEach(() => vi.useRealTimers())

  it.each(DIALOGS)('%s: waits in the queue, and goes once the dialog is gone', async (_name, agentKey, dialog) => {
    let shown = dialog
    const hold = await appFunction('deliveryHoldKey', {
      readStartupPrompt,
      screenShowsResumeMenu,
      messagingHoldKey: () => null,
      switchPendingHolds: { has: () => false },
      hasQueuedModel: () => false,
      quotaHoldsMessages: () => false,
      panes: { value: [{ id: 'p1', agentKey }] },
      paneScreenAgentKey: () => undefined,
      paneVisibleScreen: () => shown,
    })
    expect(hold('p1')).toBe('folder-ask')
    shown = COMPOSER
    expect(hold('p1')).toBeNull()
  })

  it('Claude Code\'s resume menu holds it the same way, however long it stays up', async () => {
    let shown = RESUME_MENU
    const hold = await appFunction('deliveryHoldKey', {
      readStartupPrompt,
      screenShowsResumeMenu,
      messagingHoldKey: () => null,
      switchPendingHolds: { has: () => false },
      hasQueuedModel: () => false,
      quotaHoldsMessages: () => false,
      panes: { value: [{ id: 'p1', agentKey: 'claude' }] },
      paneScreenAgentKey: () => undefined,
      paneVisibleScreen: () => shown,
    })
    expect(hold('p1')).toBe('starting')
    shown = COMPOSER
    expect(hold('p1')).toBeNull()
  })

  it.each(LOGIN_STEPS)('a sign-in screen, %s: holds a message, and nothing is typed into it', async (_name, step) => {
    let shown = step
    const hold = await appFunction('deliveryHoldKey', {
      readStartupPrompt,
      screenShowsResumeMenu,
      screenShowsLoginStep,
      messagingHoldKey: () => null,
      switchPendingHolds: { has: () => false },
      hasQueuedModel: () => false,
      quotaHoldsMessages: () => false,
      panes: { value: [{ id: 'p1', agentKey: 'claude' }] },
      paneScreenAgentKey: () => undefined,
      paneVisibleScreen: () => shown,
    })
    expect(hold('p1')).toBe('user-dialog')
    // The same words above an open input box hold nothing.
    shown = `${step}\n${COMPOSER}`
    expect(hold('p1')).toBeNull()

    const { ok, typed, evidence } = await send('claude', step)
    expect(typed).toEqual([])
    expect([ok, evidence.accountDialog]).toEqual([false, true])
    const late = await send('claude', COMPOSER, (show) => show(step))
    expect(late.typed).toEqual([MESSAGE])
  })

  it.each(DIALOGS)('%s: nothing is typed into it, no Enter either', async (_name, agentKey, dialog) => {
    const { ok, typed, evidence } = await send(agentKey, dialog)
    expect(typed).toEqual([])
    // What puts the message back at the head of the queue (deliverAgentMessage).
    expect([ok, evidence.accountDialog]).toEqual([false, true])
  })

  it.each(DIALOGS)('%s: no Enter when it comes up after the text was typed', async (_name, agentKey, dialog) => {
    const { ok, typed, evidence } = await send(agentKey, COMPOSER, (show) => show(dialog))
    expect(typed).toEqual([MESSAGE])
    expect([ok, evidence.accountDialog]).toEqual([false, true])
  })

  it('an open composer still gets the text and its Enter', async () => {
    const { typed } = await send('claude', COMPOSER)
    expect(typed.slice(0, 2)).toEqual([MESSAGE, '\r'])
  })

  /** One message queued for p1, whose screen is the dialog, in the real queue. */
  async function queued() {
    const shown: Record<string, string> = { boss: COMPOSER, p1: DIALOGS[0][2] }
    const typed: Array<[string, string]> = []
    const hold = await appFunction('deliveryHoldKey', {
      readStartupPrompt,
      screenShowsResumeMenu,
      messagingHoldKey: () => null,
      switchPendingHolds: { has: () => false },
      hasQueuedModel: () => false,
      quotaHoldsMessages: () => false,
      panes: { value: ['boss', 'p1', 'p1b'].map((id) => ({ id, agentKey: 'claude' })) },
      paneScreenAgentKey: () => undefined,
      paneVisibleScreen: (id: string) => shown[id],
    })
    _resetMessagingForTest()
    const m = useAgentMessaging()
    m.configureMessaging({
      now: () => Date.now(),
      deliver: async (id, text) => { typed.push([id, text]); return true },
      isPaneIdle: (id) => hold(id) === null,
      idleHoldKey: (id) => hold(id),
    })
    m.registerPane('boss', 'claude', 'lead')
    m.registerPane('p1', 'claude', 'worker')
    const pump = async (): Promise<void> => {
      for (let i = 0; i < 3; i++) {
        m.pump()
        await new Promise((done) => setTimeout(done, 0))
      }
    }
    const msg = m.sendMessage('lead', 'worker', 'please look at the build')
    await pump()
    const typedInto = (id: string): string[] => typed.filter(([to]) => to === id).map(([, text]) => text)
    return { shown, m, msg, pump, typedInto }
  }

  it('the pane closed with the dialog up: marked failed, and its sender is told', async () => {
    const { m, msg, pump, typedInto } = await queued()
    expect(msg.status).toBe('queued')
    const told = (): number => m.messages.value.filter((x) => x.to === 'lead' && x.kind === 'notice').length
    const before = told()
    m.unregisterPane('p1')
    await pump()
    expect([msg.status, msg.reason?.key]).toEqual(['failed', 'pane-closed'])
    expect(told()).toBe(before + 1)
    expect(typedInto('p1')).toEqual([])
  })

  it('the pane restarted on another account: goes to the new one, once, after its own dialog', async () => {
    const { shown, m, msg, pump, typedInto } = await queued()
    // The order rebuildPaneViaResume moves the queue in.
    m.handOverQueue('p1', 'rebuild-hold:p1')
    m.unregisterPane('p1')
    shown.p1b = DIALOGS[0][2]
    m.registerPane('p1b', 'claude', 'worker')
    m.handOverQueue('rebuild-hold:p1', 'p1b')
    await pump()
    expect(msg.status).toBe('queued')
    expect(typedInto('p1b')).toEqual([])
    shown.p1b = COMPOSER
    await pump()
    expect(msg.status).toBe('delivered')
    expect(typedInto('p1b')).toEqual([expect.stringContaining('please look at the build')])
    expect(typedInto('p1')).toEqual([])
  })
})

// The keys that answer the dialog go straight to the terminal, past the
// message queue and injectText, so the hold above does not stop them.
describe('the dialog itself is still answered', () => {
  /** A pane on `dialog` whose CLI moves its cursor and takes the row. */
  async function pane(agentKey: string, dialog: string) {
    const cli = { shown: dialog, typed: [] as string[], allowed: true, answer: Promise.resolve<unknown>(null) }
    const ref = {
      sessionId: 's1', displayStatus: 'idle', startHeld: null, navideDirs: [],
      readScreenTail: () => cli.shown, terminalSize: () => ({ cols: 120, rows: 40 }),
    }
    const panes = { value: [{ id: 'p1', agentKey, workspacePath: FOLDER }] }
    const heldStarts = createHeldPaneStarts({
      ref: () => ref,
      pane: () => undefined,
      mayAnswer: async () => (cli.allowed ? { allowed: true } : { allowed: false, path: FOLDER }),
      answerTrust: () => { cli.answer = answer('p1') },
    } as unknown as HeldPaneStartsDeps)
    const scope = {
      panes, heldStarts, readStartupPrompt, decideStartupPrompt, answerStartupPrompt,
      paneRefs: { p1: ref },
      paneAlive: () => true,
      sleep: async () => {},
      STARTUP_PROMPT_SCREEN_LINES: 60,
      STARTUP_PROMPT_KEY_SETTLE_MS: 0,
      backend: {
        send: async (_type: string, payload: { data: string }) => {
          cli.typed.push(payload.data)
          if (payload.data === DOWN) cli.shown = claudeDialog(['   No, exit', ' ❯ Yes, I trust this folder'])
          if (payload.data === '\r') cli.shown = COMPOSER
        },
      },
    }
    const startupPromptDeps = await appFunction('startupPromptDeps', scope)
    const answer = await appFunction('answerWorkspaceTrust', { ...scope, startupPromptDeps })
    return { cli, heldStarts, answer }
  }
  const keysFor = (dialog: string): string[] => (dialog.includes('❯ No, exit') ? [DOWN, '\r'] : ['\r'])

  it.each(DIALOGS)('%s: by Navide itself, for the pane\'s own folder', async (_name, agentKey, dialog) => {
    const { cli, answer } = await pane(agentKey, dialog)
    expect(await answer('p1')).toEqual({ outcome: 'answered' })
    expect(cli.typed).toEqual(keysFor(dialog))
  })

  it.each(DIALOGS)('%s: after the user allowed the folder on the card', async (_name, agentKey, dialog) => {
    const { cli, heldStarts, answer } = await pane(agentKey, dialog)
    cli.allowed = false
    expect(await answer('p1')).toMatchObject({ outcome: 'held' })
    expect(cli.typed).toEqual([])
    cli.allowed = true
    heldStarts.answered(FOLDER, 'approved')
    expect(await cli.answer).toEqual({ outcome: 'answered' })
    expect(cli.typed).toEqual(keysFor(dialog))
  })
})

// Grok's dialog has its own watcher (watchStartupTrust), which writes to the
// terminal the same way.
describe('Grok\'s dialog is still answered', () => {
  const GROK_DIALOG = [
    'Do you trust the contents of this directory?',
    FOLDER,
    'Grok Build may run or modify contents in this directory, posing security risks.',
    '  Yes, proceed   y',
    '  No, quit       n',
  ].join('\n')

  async function grokPane(allowed: boolean) {
    const cli = { shown: GROK_DIALOG, typed: [] as string[], allowed }
    const ref = { sessionId: 's1', startHeld: null, readScreenTail: () => cli.shown }
    const startupTrustWatches = new Map<string, Promise<boolean>>()
    const heldStarts = createHeldPaneStarts({
      ref: () => ref,
      pane: () => undefined,
      mayAnswer: async () => (cli.allowed ? { allowed: true } : { allowed: false, path: FOLDER }),
      answerTrust: () => { watch('p1', 'grok', FOLDER) },
    } as unknown as HeldPaneStartsDeps)
    const watch = await appFunction('watchStartupTrust', {
      acceptStartupTrust, startupTrustWatches, heldStarts,
      paneRefs: { p1: ref },
      paneCleanBytes: () => 100,
      paneAlive: () => true,
      sleep: () => new Promise((done) => setTimeout(done, 0)),
      AWAITING_SCREEN_LINES: 25,
      DISMISS_TIMEOUT_MS: 5_000,
      NO_DIALOG_QUIET_MS: 1_000,
      backend: {
        send: async (_type: string, payload: { data: string }) => {
          cli.typed.push(payload.data)
          cli.shown = COMPOSER
        },
      },
    })
    watch('p1', 'grok', FOLDER)
    return { cli, heldStarts, startupTrustWatches }
  }

  it('by Navide itself, for the pane\'s own folder', async () => {
    const { cli, startupTrustWatches } = await grokPane(true)
    expect(await startupTrustWatches.get('p1')).toBe(true)
    expect(cli.typed).toEqual(['y'])
  })

  it('after the user allowed the folder on the card, once', async () => {
    const { cli, heldStarts, startupTrustWatches } = await grokPane(false)
    const first = startupTrustWatches.get('p1')
    await vi.waitFor(() => expect(heldStarts.trustWaits('p1')).toBe(true))
    expect(cli.typed).toEqual([])
    cli.allowed = true
    heldStarts.answered(FOLDER, 'approved')
    await Promise.all([first, startupTrustWatches.get('p1')])
    expect(cli.typed).toEqual(['y'])
  })
})

// A /model that did not open its picker is tidied up with Esc, which the trust
// dialog reads as cancel.
describe('the Esc after a /model that did not open its picker', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.spyOn(console, 'warn').mockImplementation(() => {})
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  async function keysAfter(name: string, shown: string, injected: boolean): Promise<string[]> {
    const typed: string[] = []
    const scope = {
      readStartupPrompt,
      panes: { value: [{ id: 'p1', agentKey: 'claude' }] },
      paneScreenAgentKey: () => undefined,
      paneVisibleScreen: () => shown,
      paneRefs: { p1: { sessionId: 's1', displayStatus: 'idle', readScreenTail: () => shown } },
      injectPane: async () => injected,
      claudePickerLabel: () => 'Opus',
      sleep: async (ms: number) => { vi.setSystemTime(Date.now() + ms) },
      MODEL_PICKER_WAIT_MS: 300,
      MODEL_PICKER_POLL_MS: 100,
      backend: { send: async (_type: string, payload: { data: string }) => { typed.push(payload.data) } },
    }
    const workspaceTrustShown = await appFunction('workspaceTrustShown', scope)
    await (await appFunction(name, { ...scope, workspaceTrustShown }))('p1', 'opus')
    return typed
  }

  for (const name of ['setModelViaPicker', 'readModelPickerChoices']) {
    it.each([['was not typed', false], ['was typed', true]] as const)(`${name}, the command %s: not sent into the dialog`, async (_when, injected) => {
      expect(await keysAfter(name, DIALOGS[0][2], injected)).toEqual([])
      expect(await keysAfter(name, COMPOSER, injected)).toEqual(['\x1b'])
    })
  }
})
