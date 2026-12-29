// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { defineComponent, h, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'
import { paneSendKey } from '../../composables/usePaneSend'
import { spawnOrHandBack } from '../../lib/paneRevival'
import { createSwitchConversations } from '../../lib/switchConversations'
import { createCarriedDrafts, boxHoldsUnsent, draftOfPanes, readCarriedDraft, rebuiltPaneText, switchCarryText, withOwedCarry } from '../../lib/switchCarryOver'
import { createPaneContinueRegistry } from '../../lib/paneContinueRegistry'
import { claudeComposerText, composerOwner } from '../../lib/claudeComposer'
import { VENDORS_WITHOUT_TURN_END, isTurnInFlight, messagingGateStatus } from '../../lib/agentMessaging'
import { resumeBootHold } from '../../lib/resumeBoot'
import { focusedForReclaim, reclaimBlockedBy, reclaimDraftHeld, type ReclaimCandidate } from '../../lib/idleReclaim'
import { recordsScreenTurns } from '../../lib/richScreenRecord'
import { RICH_OUTPUT_VENDORS } from '../../lib/richTurns'
import { paneParkedOnLimitMenu, screenShowsLimitMenu, screenShowsUserDialog } from '../../lib/claudeLimitMenu'
import { asksQuestionMenu, screenShowsPaidMenu } from '../../lib/paneAnswerKeys'
import { reopenOnKey } from '../../composables/useApiKeyTakeover'
import { leftoverStash } from '../../lib/leftoverStash'
import { readComposerLine } from '../../lib/richComposerReaders'
import { acquirePaneRebuildLock, cancelStalePendingCreate, normalizeResumeSessionId, paneBusyForRebuild } from '../../platform/plugin-shell/lib/resume-command'

// What is written in the Formatted box and not sent stays the person's: across
// the two views, an account switch (theirs or the automatic one) and a window
// reload. The real TerminalPane with its real box, and App.vue's own functions
// for the restart; only the CLI behind the terminal is a stand-in.

/** `menu`: what it shows instead of its input box. `slow`: the line whose acks
 *  are not in yet; `acked` is them coming in. `byLine`: no paste of several lines. */
interface Cli { box: string; sent: string[]; menu?: string; slow?: string; acked?: () => void; byLine?: boolean }
const clis = vi.hoisted(() => new Map<string, { box: string; sent: string[]; menu?: string; slow?: string; acked?: () => void; byLine?: boolean }>())
/** Which PTY each pane is on when not its own, and what the backend keeps with each. */
const backendSide = vi.hoisted(() => ({ ptys: new Map<string, string>(), kept: new Map<string, { text: string; in_cli: string; formatted: boolean }>() }))
const cliOf = (id: string): Cli => {
  if (!clis.has(id)) clis.set(id, { box: '', sent: [] })
  return clis.get(id)!
}

vi.mock('@navide/terminal', async (importOriginal) => {
  const { ref } = await import('vue')
  const actual = await importOriginal<typeof import('@navide/terminal')>()
  return {
    ...actual,
    useTerminal: (paneId: string) => {
      const cli = (): { box: string; sent: string[]; menu?: string; slow?: string; acked?: () => void; byLine?: boolean } => {
        if (!clis.has(paneId)) clis.set(paneId, { box: '', sent: [] })
        return clis.get(paneId)!
      }
      const ptyOf = (id: string): string => backendSide.ptys.get(id) ?? `pty-${id}`
      const lastUserKeyAt = ref(0)
      const enter = (): void => { cli().sent.push(cli().box); cli().box = '' }
      return {
        mount: vi.fn(), fit: vi.fn(), focus: vi.fn(), readScreenTail: () => cli().menu ?? '', readVisibleLines: () => [], readStyledScreenRows: () => [],
        readVisibleScreen: () => cli().menu ?? `${'─'.repeat(40)}\n❯ ${cli().box}\n${'─'.repeat(40)}\n`,
        onScreenChange: () => () => {}, cursorKeysApplication: () => false, readBufferLines: () => [], viewport: () => ({ top: 0, atBottom: true }),
        scrollToRow: vi.fn(), scrollToBottom: vi.fn(), stopIneffective: { value: false }, updateXtermTheme: vi.fn(), setDisableStdin: vi.fn(),
        isBracketedPasteActive: () => !cli().byLine, displayStatus: ref('idle'), status: ref('running'), sessionId: ref(ptyOf(paneId)), attachedRichInput: ref(backendSide.ptys.has(paneId) ? backendSide.kept.get(ptyOf(paneId)) ?? null : null), isAltBuffer: ref(false),
        lastActivityAt: ref(Date.now() - 86_400_000), lastUserKeyAt, awaitingKind: ref(null), awaitingHeld: () => ({ since: 0, key: '' }), awaitingText: ref(''), inputKnownEmpty: (at: number) => 0 >= Math.max(lastUserKeyAt.value, at), hasDraft: ref(false), draftText: () => cli().box, unsentPrompt: () => cli().box, lastSubmittedPrompt: () => '',
        serializeScrollback: async () => '',
        typeNewline: () => { cli().box += '\n' },
        typeKeys: (keys: string) => { for (const key of keys) key === '\r' ? enter() : cli().box += key },
        insertText: (text: string, o?: { submit?: boolean; canSubmit?: () => boolean; onSubmit?: (sent: boolean) => void }) => {
          cli().box += text
          if (!o?.submit) return true
          const landed = (): void => {
            const goes = o.canSubmit?.() ?? true
            if (goes) enter()
            o.onSubmit?.(goes)
          }
          if (cli().slow === text) cli().acked = landed
          else landed()
          return true
        },
      }
    },
  }
})

const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const NAMES = ['panesOnCli', 'paneBackgroundTaskIds', 'paneHasBackgroundTasks', 'rebuildPaneViaResume', 'rebuildCarrying', 'takeSwitchCarry', 'restoreSwitchCarry',
  'keepCarriedDraft', 'paneTakesDraft', 'switchDraft', 'unsentOnCli', 'switchHoldsDraft', 'switchStaysPut', 'paneDraftHeldForReclaim',
  'reclaimCandidate', 'withOldDraft', 'quotaRestartPane', 'quotaRestartHeld', 'quotaDraftGoes', 'messagingHoldKey', 'keepBoxDraft', 'writingInBox', 'partlySentFromBox', 'quotaPaneHold', 'paneInTurn', 'paneKeptForUser', 'quotaPaneReadiness', 'judgeQuotaPaneReadiness', 'paneNeverUsed', 'paneBoxKnownEmpty', 'paneOnLimitMenu', 'paneOnPaidLimitMenu', 'limitMenuShown', 'limitStoppedCli', 'userDialogShown']

const DRAFT = 'half a line, not sent'
type Pane = { id: string; agentKey: string; pinnedSessionId: string } & Record<string, unknown>

let wrapper: VueWrapper | undefined
vi.setConfig({ testTimeout: 20_000 }) // the first test loads the whole pane
beforeEach(() => { clis.clear(); backendSide.ptys.clear(); backendSide.kept.clear(); leftoverStash.reset(); sessionStorage.clear() })
afterEach(async () => {
  wrapper?.unmount()
  wrapper = undefined
  const { richPaneState } = await import('../../lib/richPaneState')
  for (const id of clis.keys()) richPaneState.forget(id)
})

/** A window with one Claude pane. `ids`: what the window's panes are called. */
async function openWindow(id = 'p0', agentKey = 'claude') {
  // As a page load has them: every module's memory is new.
  const TerminalPane = (await import('../TerminalPane.vue')).default
  const { richPaneState } = await import('../../lib/richPaneState')
  const { createRichTurns, richTurnsKey } = await import('../../composables/useRichTurns')
  const panes = ref<Pane[]>([{ id, agentKey, agentLabel: 'Claude', realized: true, origin: 'manual', workspacePath: '/ws', pinnedSessionId: 'talk', profileId: 'a' }])
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const paneRefs: Record<string, any> = {}
  const keepRichInput = async (pty: string, kept: { text: string; in_cli: string; formatted: boolean }) => {
    backendSide.kept.set(pty, kept)
    return { id: '1', type: '', ok: true, error: null, timestamp: '', payload: {} }
  }
  const Host = defineComponent({
    // Keyed by the pane's id, as App.vue's grid is.
    render: () => panes.value.filter((p) => p.realized).map((p) => h(TerminalPane as never, {
      key: p.id, ref: (el: unknown) => { if (el) paneRefs[p.id] = el; else delete paneRefs[p.id] },
      paneId: p.id, title: 'Claude', agentKey: p.agentKey, cliSessionId: p.pinnedSessionId, terminalPort: { ...createTerminalDockStub(), keepRichInput }, cliProfiles: {},
    } as never)),
  })
  const send = async (type: string) => ({ id: '1', type, ok: true, error: null, timestamp: '', payload: { ok: true } })
  wrapper = mount(Host, {
    global: {
      plugins: [i18n], stubs: { teleport: true, UsageBadge: true, ApiKeyPaneChip: true },
      provide: { [richTurnsKey as symbol]: createRichTurns({ on: (() => {}) as never }, { accepts: () => true }), [paneSendKey as symbol]: send },
    },
    attachTo: document.body,
  })
  const w = wrapper
  await flushPromises()
  const view = async (which: 'rich' | 'terminal'): Promise<void> => {
    await w.get(`[data-testid="rich-toggle-${which}"]`).trigger('click')
    await flushPromises()
  }
  const box = () => w.find<HTMLTextAreaElement>('[data-testid="rich-composer-input"]')
  return {
    panes, paneRefs, view, box, richPaneState,
    formattedShows: (): boolean => box().exists(),
    /** Typed in the Formatted box and left there. */
    async write(text: string): Promise<void> {
      await view('rich')
      await box().setValue(text)
      expect(box().element.value).toBe(text)
      expect(cliOf(panes.value[0].id)).toEqual({ box: '', sent: [] })
    },
    now: () => panes.value[0].id,
  }
}

/** App.vue's own restart, on that window's panes. */
function app({ panes, paneRefs, richPaneState }: Awaited<ReturnType<typeof openWindow>>, over: Record<string, unknown> = {}) {
  const nothing = (): void => {}
  let opened = 0
  const spawnPane = async (opts: { replacePaneId: string; agentKey?: string }): Promise<string> => {
    const id = `p${++opened}`
    const old = panes.value.find((p) => p.id === opts.replacePaneId)!
    replace({ formerPaneIds: [opts.replacePaneId], ...opts }, id, { ...old, id, realized: true, agentKey: opts.agentKey ?? old.agentKey })
    await flushPromises()
    return id
  }
  const scope: Record<string, unknown> = {
    window: globalThis, panes, paneRefs, richPaneState, recordsScreenTurns, RICH_OUTPUT_VENDORS, FOLLOW_SWITCH_AGENT: 'claude', TYPING_HOLD_MS: 4000, AWAITING_SCREEN_LINES: 40, LOOP_LIMIT_POLL_MS: 20,
    boxHoldsUnsent, draftOfPanes, readCarriedDraft, rebuiltPaneText, switchCarryText, withOwedCarry, readComposerLine, claudeComposerText, reclaimDraftHeld, leftoverStash,
    acquirePaneRebuildLock, cancelStalePendingCreate, normalizeResumeSessionId, paneBusyForRebuild, spawnOrHandBack,
    switchConversations: createSwitchConversations(), carriedDrafts: createCarriedDrafts(), carriedDraftTimer: null, paneContinues: createPaneContinueRegistry(),
    paneContinueTold: new Map(), switchCutBackground: new Map(), unrestoredCarries: new Map(), loopFailoverResumeArmed: new Map(), loopResumeSending: new Set(),
    paneTurnActiveAt: new Map(), paneTurnStartedAt: new Map(), paneHealthWatchers: new Map(), failoverInterruptedPanes: new Map(), switchedOnPaidMenu: new Set(), rebuildingPanes: new Set(),
    paneVisibleScreen: (id: string) => paneRefs[id]?.readVisibleScreen?.() ?? '',
    paneScreenAgentKey: () => 'claude', paneNavideTypedLast: () => false, terminalTwins: () => [], joinedToTwin: () => false, leftByTwin: () => false,
    switchQuestionOpen: () => false, switchAsksQuestion: () => false, quotaQuestionGoes: () => false, switchTurnOpen: () => false, switchQuietTurn: () => false, limitStoppedCli: () => false,
    asksQuestionMenu, screenShowsLimitMenu, screenShowsPaidMenu, paneParkedOnLimitMenu, screenShowsUserDialog, foundLimitStopped: new Map(), limitBackedByErroredTurn: () => false, paneLimitOnScreen: () => false, parkedOnResumeMenu: () => false,
    paneInjectedAt: new Map(), paneBoxFilledAt: new Map(), quotaQuestionSaidAt: new Map(), newerSessions: new Map(), lookForNewerOnce: async () => {}, resumableOnce: async () => true, checkUsageLimitOnce: nothing, lightErroredTurnLimit: nothing, noteLimitStopped: nothing, noteAccountSwitchStart: nothing, reopenOnKey,
    heldStarts: { state: () => undefined }, messagingGateStatus, resumeBootHold, isTurnInFlight, composerOwner, VENDORS_WITHOUT_TURN_END, modelSwitchingPanes: new Set(), pushReadyPanes: new Set(), paneCliSignalAt: () => 0,
    resumeTypingHeld: () => false, pushUnclearAt: new Map(), paneLastActiveAt: new Map(), paneTurnCompleteAt: new Map(), TERMINAL_AGENT_KEY: 'terminal', TERMINAL_TYPING_HOLD_MS: 60_000, terminalAtPrompt: new Map(),
    leftoverToast: () => ({ opts: {} }), notifyRestore: { toast: nothing, confirm: async () => false },
    messaging: { openingWaits: () => false, queuedCountFor: () => 0, handOverQueue: nothing, parkWhileEnding: async (_id: string, _hold: string, end: () => Promise<void>) => end() },
    unregisterPaneMessaging: nothing, paneOrderSwaps: { begin: nothing, end: () => null, cancel: nothing },
    paneResumeSessionId: (p: Pane) => p.pinnedSessionId, freePickedSession: () => '', newerLeftBehind: async () => false, followStopped: async () => '',
    acp: { owns: () => false }, agentSpecs: [{ agentKey: 'claude', resumeArgs: ['--resume'] }], skipFlagFor: () => '', loginPaneRestartable: () => false, rebuildPaneClean: nothing,
    paneCliEnded: () => false, paneIsDead: () => false, paneStays: () => true, paneAlive: () => true, conversationRunner: () => undefined, canResumeSession: async () => true,
    buildResumeCommand: (_agent: string, id: string) => `claude --resume ${id}`, stagesApi: { stages: ref([]) },
    accountFollow: { has: () => true, remove: nothing }, accountSpawnPin: () => undefined, followDirSignedIn: () => true, noteAccountPicked: nothing, noteAutoOpened: nothing,
    isPaneMuted: () => false, setPaneMuted: nothing, persistPaneMuted: nothing, isPaneFavorite: () => false, setPaneFavorite: nothing, persistPaneFavorite: nothing, persistPaneOrder: nothing,
    onKill: async () => {},
    // The replacement takes the old pane's place under an id of its own.
    spawnPane: (o: { replacePaneId: string; agentKey?: string }) => spawnPane(o),
    rekeyLineage: nothing, tellReopenedOnKey: nothing, offerNewerAfterReopen: nothing, sendQuiet: async () => null, sendUnreadReplies: async () => {}, armPaneContinue: nothing, pipelineLog: nothing,
    i18n: { global: { t: (key: string) => key } }, cliProfilesApi: { defaultProfileId: () => 'b' }, promptSafeAccountName: () => 'Work',
    quotaFailover: { commitStands: async () => true, paneHeldBack: () => false }, loopResumesAfterFailover: () => false, shouldContinueAfterFailoverRestart: () => false,
    accountSwitchQueue: { supersede: nothing }, switchPending: { movedElsewhere: nothing, successor: () => undefined }, carryLimitDismissal: nothing, schedulePaneRecoveryCheck: nothing,
    focusPaneId: ref('other'), effectiveFocusPaneId: ref('other'), focusedForReclaim, paneRebuilding: () => false, paneSwitchUnfinished: () => false, paneHeldByStageRouter: () => false,
    paneQuietTurnInFlight: () => false, globalRouterHandle: null, globalManagerPaneId: () => '', watchers: new Map(),
    handOverTurnEnds: nothing, useChannels: () => ({ paneReplaced: nothing }), backend: {}, switchMovedNotice: { rekey: nothing }, selectPane: nothing,
    paneCanRebuild: () => true, newPanesStartOnKey: () => false, sleep: async () => {},
    ...over,
  }
  const picked = ast.statements.filter((n) => ts.isFunctionDeclaration(n) && NAMES.includes(n.name?.text ?? ''))
  expect(picked).toHaveLength(NAMES.length)
  // spawnPane's own handing over of a pane's place, which every replacement goes through.
  const spawn = ast.statements.find((n): n is ts.FunctionDeclaration => ts.isFunctionDeclaration(n) && n.name?.text === 'spawnPane')!
  const swap = spawn.body!.statements.find((n) => ts.isIfStatement(n) && n.expression.getText(ast) === 'opts.replacePaneId')!
  // The takeover by an API key, as App.vue wires it.
  const takeover = ast.statements.find((n) => ts.isExpressionStatement(n) && n.getText(ast).startsWith('useApiKeyTakeover(')) as ts.ExpressionStatement
  const reopen = ((takeover.expression as ts.CallExpression).arguments[1] as ts.ObjectLiteralExpression).properties.find((p) => p.name?.getText(ast) === 'reopen') as ts.PropertyAssignment
  const js = ts.transpileModule([`const reopen = ${reopen.initializer.getText(ast)}`, ...picked.map((n) => n.getText(ast)), `function replace(opts, id, pane) { ${swap.getText(ast)} }`].join('\n'), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  const fns = new Function(...Object.keys(scope), `${js}\nreturn { rebuildCarrying, rebuildPaneViaResume, quotaRestartPane, reclaimCandidate, withOldDraft, replace, reopen, judgeQuotaPaneReadiness }`)(...Object.values(scope)) as {
    rebuildPaneViaResume: (id: string, opts?: object) => Promise<string | undefined>
    reclaimCandidate: (pane: Pane, automatic?: boolean) => ReclaimCandidate
    withOldDraft: (pane: Pane, candidate: ReclaimCandidate, keep?: boolean) => ReclaimCandidate
    replace: (opts: object, id: string, pane: Pane) => void
    reopen: (id: string, profileId: string) => Promise<unknown>
    judgeQuotaPaneReadiness: (id: string, opts: object) => Promise<{ ready: boolean; reason?: string; fresh?: boolean; sessionId?: string | null }>
    rebuildCarrying: (id: string, rebuild: object, account: string, opts: object) => Promise<string | undefined>
    quotaRestartPane: (pane: object, ev: object) => Promise<{ outcome: string; reason?: string }>
  }
  const replace = fns.replace
  return { ...fns, spawnPane }
}

/** Where the text is now: in the box the person sees, or unsent in the CLI's line. */
const kept = (win: Awaited<ReturnType<typeof openWindow>>): string[] =>
  [win.box().exists() ? win.box().element.value : '', cliOf(win.now()).box].filter(Boolean)
const nothingSent = (): void => expect([...clis.values()].flatMap((cli) => cli.sent)).toEqual([])

/** The last key, at the terminal or in the box, was this long ago. */
function lastTyped(win: Awaited<ReturnType<typeof openWindow>>, ago: number): void {
  if (win.paneRefs[win.now()].lastUserKeyAt) win.paneRefs[win.now()].lastUserKeyAt = Date.now() - ago
  const then = vi.spyOn(Date, 'now').mockReturnValue(Date.now() - ago)
  win.richPaneState.noteWriting(win.now())
  then.mockRestore()
}

/** The two switches, as App.vue runs them on a pane that is free. */
const SWITCHES = [
  ['the person switches the account', async (win: Awaited<ReturnType<typeof openWindow>>) => {
    expect(await app(win).rebuildCarrying(win.now(), { suppressBusyToast: true, automatic: true }, 'b', { whole: true })).toBeUndefined()
  }],
  ['the account runs out and Navide switches it', async (win: Awaited<ReturnType<typeof openWindow>>) => {
    lastTyped(win, 5_000) // nobody is typing just now
    expect(await app(win).quotaRestartPane({ paneId: win.now(), agentKey: 'claude' }, { transactionId: 't', agentKey: 'claude', fromSlotId: 'a', toSlotId: 'b' }))
      .toMatchObject({ outcome: 'resumed' })
  }],
] as const

/** Everything else that puts a new pane in the old one's place. A clean rebuild
 *  (rebuildPaneClean), an SSH reconnect and a pane brought back after a backend
 *  restart have no case of their own: they too end in spawnPane with
 *  `replacePaneId`, whose block for it is the one that runs here. */
const REPLACEMENTS = [
  ['it is rebuilt', async (win: Awaited<ReturnType<typeof openWindow>>) => {
    expect(await app(win).rebuildPaneViaResume(win.now(), { byUser: true, suppressBusyToast: true })).toBeUndefined()
  }],
  ['it is restarted onto another model', async (win: Awaited<ReturnType<typeof openWindow>>) => {
    expect(await app(win).rebuildPaneViaResume(win.now(), { byUser: true, suppressBusyToast: true, freshWhenNoTranscript: true, reopenReason: 'model-change' })).toBeUndefined()
  }],
  ['it goes on in another CLI', async (win: Awaited<ReturnType<typeof openWindow>>) => {
    await app(win).spawnPane({ replacePaneId: win.now(), agentKey: 'codex' })
  }],
  ['it is reclaimed and opened again', async (win: Awaited<ReturnType<typeof openWindow>>) => {
    const { spawnPane } = app(win)
    win.panes.value = win.panes.value.map((p) => ({ ...p, realized: false }))
    await flushPromises()
    expect(win.box().exists()).toBe(false)
    await spawnPane({ replacePaneId: win.now() })
  }],
] as const

it('is still in the box after a look at the Terminal view', async () => {
  const win = await openWindow()
  await win.write(DRAFT)
  await win.view('terminal')
  await win.view('rich')
  expect(win.box().element.value).toBe(DRAFT)
  nothingSent()
})

it.each(SWITCHES)('is not lost when %s', async (_how, change) => {
  const win = await openWindow()
  await win.write(DRAFT)
  await change(win)
  expect(win.now()).toBe('p1')
  expect(win.box().element.value).toBe(DRAFT)
  await new Promise((done) => setTimeout(done, 2_500)) // past the carrying of text in the CLI's line, and the box's own look at it
  expect(kept(win)).toEqual([DRAFT]) // once, in the box
  expect(leftoverStash.entries.value).toEqual([])
}, 10_000)

it.each(SWITCHES)('is not sent by itself on the new account when %s', async (_how, change) => {
  const win = await openWindow()
  await win.write(DRAFT)
  await change(win)
  await new Promise((done) => setTimeout(done, 2_500))
  expect(cliOf('p1').sent).toEqual([])
  expect(cliOf('p1').box).toBe('')
  // Sent by the person, it goes once and whole.
  await win.box().trigger('keydown', { key: 'Enter' })
  expect(cliOf('p1')).toEqual({ box: '', sent: [DRAFT] })
}, 10_000)

it.each(SWITCHES)('stays in the Formatted view when %s', async (_how, change) => {
  const win = await openWindow()
  await win.view('rich')
  await change(win)
  expect(win.now()).toBe('p1')
  expect(win.formattedShows()).toBe(true)
  nothingSent()
})

it.each(REPLACEMENTS)('is still in the box, in the Formatted view, when %s', async (_how, change) => {
  const win = await openWindow()
  await win.write(DRAFT)
  await change(win)
  expect(win.now()).toBe('p1')
  expect(win.formattedShows()).toBe(true)
  expect(win.box().element.value).toBe(DRAFT)
  nothingSent()
})

// Nobody touched the pane for a day: only the text keeps it.
it.each([
  ['in the Formatted box', async (win: Awaited<ReturnType<typeof openWindow>>) => win.write(DRAFT), 'has-draft'],
  ['in the Terminal view', async (win: Awaited<ReturnType<typeof openWindow>>) => {
    cliOf(win.now()).box = DRAFT
  }, 'has-draft'],
  ['nowhere', async (win: Awaited<ReturnType<typeof openWindow>>) => win.view('rich'), null],
] as const)('an idle pane is not reclaimed by itself with text typed %s', async (_where, type, blocked) => {
  const win = await openWindow()
  Object.assign(win.panes.value[0], { preparationStatus: 'ready', injectionStatus: 'injected' })
  await type(win)
  lastTyped(win, 86_400_000)
  const { reclaimCandidate, withOldDraft } = app(win)
  const pane = win.panes.value[0]
  expect(reclaimBlockedBy(withOldDraft(pane, reclaimCandidate(pane, true)), 15 * 60_000, Date.now())).toBe(blocked)
})

// The way it goes for text the terminal knows of, on the same harness.
it.each(SWITCHES)('goes along when it was typed in the Terminal view and %s', async (_how, change) => {
  const win = await openWindow()
  cliOf('p0').box = DRAFT
  await change(win)
  await vi.waitFor(() => expect(cliOf('p1').box).toBe(DRAFT), { timeout: 4_000 })
  nothingSent()
}, 10_000)

it('waits for the person to stop typing before the automatic switch, and no longer', async () => {
  const win = await openWindow()
  await win.write(DRAFT)
  const { quotaRestartPane } = app(win)
  const restart = () => quotaRestartPane({ paneId: win.now(), agentKey: 'claude' }, { transactionId: 't', agentKey: 'claude', fromSlotId: 'a', toSlotId: 'b' })
  expect(await restart()).toEqual({ outcome: 'failed', reason: 'busy' })
  expect([win.now(), win.box().element.value]).toEqual(['p0', DRAFT])
  lastTyped(win, 4_001)
  expect(await restart()).toMatchObject({ outcome: 'resumed', paneId: 'p1' })
  expect(win.box().element.value).toBe(DRAFT)
})

it('follows a line written in the Terminal view since, all of it shown and nothing sent', async () => {
  const win = await openWindow()
  await win.write(DRAFT)
  await win.view('terminal')
  cliOf('p0').box = 'typed in Terminal: '
  await win.view('rich')
  // The screen does not show the line's last space; the CLI has it.
  expect(win.box().element.value).toBe(`typed in Terminal:${DRAFT}`)
  expect(cliOf('p0')).toEqual({ box: `typed in Terminal: ${DRAFT}`, sent: [] })
})

it('partly sent when the pane is restarted, is whole in the box and nowhere else', async () => {
  const win = await openWindow()
  await win.write('first\nsecond')
  win.richPaneState.setDraft('p0', { text: 'first\nsecond', inCli: 'first' })
  cliOf('p0').box = 'first'
  await SWITCHES[0][1](win)
  await new Promise((done) => setTimeout(done, 2_500))
  expect(kept(win)).toEqual(['first\nsecond'])
  await win.box().trigger('keydown', { key: 'Enter' })
  expect(cliOf('p1').sent).toEqual(['first\nsecond'])
}, 10_000)

it('does not take the keyboard from what the person is doing when a pane comes back in the Formatted view', async () => {
  const win = await openWindow()
  await win.write(DRAFT)
  const elsewhere = document.body.appendChild(document.createElement('input'))
  elsewhere.focus()
  await SWITCHES[0][1](win)
  expect(document.activeElement).toBe(elsewhere)
  elsewhere.remove()
})

it('goes to the Messages panel where the new pane has no Formatted view', async () => {
  const win = await openWindow()
  await win.write(DRAFT)
  await app(win).spawnPane({ replacePaneId: 'p0', agentKey: 'terminal' })
  expect(leftoverStash.entries.value.map((e) => [e.paneId, e.text])).toEqual([['p1', DRAFT]])
  expect(win.richPaneState.draft('p1')).toBeNull()
  nothingSent()
})

it('is written to no storage', async () => {
  const win = await openWindow()
  const before = JSON.stringify([{ ...localStorage }, { ...sessionStorage }])
  await win.write(DRAFT)
  await win.view('terminal')
  await SWITCHES[0][1](win)
  window.dispatchEvent(new Event('beforeunload'))
  expect(JSON.stringify([{ ...localStorage }, { ...sessionStorage }])).toBe(before)
  expect(before).not.toContain(DRAFT)
})

/** Nobody has typed for five seconds. */
const nobodyTypes = (): void => void vi.setSystemTime(Date.now() + 5_000)
const LIMIT_MENU = [
  "You've hit your limit · resets 4pm (Asia/Taipei)", 'What do you want to do?', '❯ 1. Stop and wait for limit to reset',
  '  2. Wait here, then continue automatically at 4pm', 'Enter to confirm · Esc to cancel',
].join('\n')

describe('text waiting in the box keeps no pane on a spent account', () => {
  beforeEach(() => { vi.useFakeTimers({ toFake: ['Date'] }) })
  afterEach(() => { vi.useRealTimers() })

  it('a new pane nothing was said in yet moves with the automatic switch, its first line with it', async () => {
    const win = await openWindow()
    Object.assign(win.panes.value[0], { sessionOnDisk: false, kickoffStatus: 'none' })
    await win.write(DRAFT)
    nobodyTypes()
    const { judgeQuotaPaneReadiness, quotaRestartPane } = app(win, { resumableOnce: async () => false, canResumeSession: async () => false })
    const ready = await judgeQuotaPaneReadiness('p0', { needsResume: true, transactionId: 't' })
    expect(ready).toEqual({ ready: true, sessionId: null, resumable: false, fresh: true })
    expect(await quotaRestartPane({ paneId: 'p0', agentKey: 'claude', ...ready }, { transactionId: 't', agentKey: 'claude', fromSlotId: 'a', toSlotId: 'b' })).toMatchObject({ paneId: 'p1' })
    expect(win.now()).toBe('p1')
    expect(win.box().element.value).toBe(DRAFT)
    nothingSent()
  })

  it('a pane on the limit menu moves to the API key that takes over, what was written with it', async () => {
    const win = await openWindow()
    Object.assign(win.panes.value[0], { sessionOnDisk: true, usageLimitAt: 1 })
    await win.write(DRAFT)
    cliOf('p0').menu = LIMIT_MENU
    win.paneRefs.p0.displayStatus = 'awaiting'
    nobodyTypes()
    expect(await app(win).reopen('p0', 'key')).toBeUndefined()
    expect(win.now()).toBe('p1')
    expect(win.box().element.value).toBe(DRAFT)
    nothingSent()
  })
})

/** The page goes away in one of the ways it does, and the CLI, still running, is taken over by another. */
const TAKEOVERS = [
  ['the window is reloaded', () => { window.dispatchEvent(new Event('beforeunload')) }],
  ['the pane is moved to a window of its own', (win: Awaited<ReturnType<typeof openWindow>>) => { win.panes.value = [] }], // dropWorkspacePanes, handleGroupDetached
] as const
async function takenOver(win: Awaited<ReturnType<typeof openWindow>>, leave: (win: Awaited<ReturnType<typeof openWindow>>) => void, agentKey?: string) {
  leave(win)
  await flushPromises()
  const kept = new Map(backendSide.kept) // what was sent before the page was gone, and nothing later
  wrapper!.unmount()
  backendSide.kept = kept
  vi.resetModules()
  clis.set('r0', cliOf('p0'))
  backendSide.ptys.set('r0', 'pty-p0')
  return openWindow('r0', agentKey)
}

it.each(TAKEOVERS)('is in the box, in the Formatted view, when %s right after it was typed', async (_how, leave) => {
  const win = await openWindow()
  await win.write(DRAFT)
  const again = await takenOver(win, leave)
  expect(again.formattedShows()).toBe(true)
  expect(again.box().element.value).toBe(DRAFT)
  await new Promise((done) => setTimeout(done, 700)) // past the box's own look at the CLI's line
  expect(kept(again)).toEqual([DRAFT])
  nothingSent()
  await again.box().trigger('keydown', { key: 'Enter' })
  expect(cliOf('r0')).toEqual({ box: '', sent: [DRAFT] })
})

it.each(TAKEOVERS)('partly sent when %s, only the rest of it goes when it is sent again', async (_how, leave) => {
  const win = await openWindow()
  await win.write('first\nsecond')
  win.richPaneState.setDraft('p0', { text: 'first\nsecond', inCli: 'first' })
  cliOf('p0').box = 'first'
  const again = await takenOver(win, leave)
  expect(again.box().element.value).toBe('first\nsecond')
  await again.box().trigger('keydown', { key: 'Enter' })
  await vi.waitFor(() => expect(cliOf('r0').sent).toEqual(['first\nsecond']), { timeout: 3_000 })
})

// A CLI that takes a paste's line breaks for Enter is given the lines one by one.
const LINES = 'line one\nline two\nline three'
const times = (cli: Cli, line: string): number => [cli.box, ...cli.sent].join('\n').split(line).length - 1
it.each(TAKEOVERS)('on its way in line by line when %s, is all in the box and no line goes in twice', async (_how, leave) => {
  const win = await openWindow('p0', 'opencode')
  await win.write(LINES)
  Object.assign(cliOf('p0'), { byLine: true, slow: 'line two' })
  await win.box().trigger('keydown', { key: 'Enter' })
  await vi.waitFor(() => expect(cliOf('p0').box).toBe('line one\nline two'))
  const again = await takenOver(win, leave, 'opencode')
  expect(again.formattedShows()).toBe(true)
  expect(again.box().element.value).toBe(LINES)
  // Sent again as it stands: what is in the CLI's line already does not go in once more.
  await again.box().trigger('keydown', { key: 'Enter' })
  cliOf('p0').acked!() // the view that is gone puts in nothing more
  await flushPromises()
  await new Promise((done) => setTimeout(done, 700))
  expect(['line one', 'line two', 'line three'].map((line) => times(cliOf('r0'), line))).toEqual([1, 1, 0])
  expect(again.box().element.value).toBe(LINES)
  nothingSent()
})

it.each(TAKEOVERS)('gone in line by line, does not come back when %s', async (_how, leave) => {
  const win = await openWindow('p0', 'opencode')
  await win.write(LINES)
  cliOf('p0').byLine = true
  await win.box().trigger('keydown', { key: 'Enter' })
  await vi.waitFor(() => expect(cliOf('p0').sent).toEqual([LINES]))
  const again = await takenOver(win, leave, 'opencode')
  expect(again.box().element.value).toBe('')
  expect(cliOf('r0')).toMatchObject({ box: '', sent: [LINES] })
})

it.each(TAKEOVERS)('sent already, does not come back when %s', async (_how, leave) => {
  const win = await openWindow()
  await win.write(DRAFT)
  await win.box().trigger('keydown', { key: 'Enter' })
  const again = await takenOver(win, leave)
  expect(again.box().element.value).toBe('')
  expect(cliOf('r0')).toEqual({ box: '', sent: [DRAFT] })
})

it('goes to the backend once the typing stops, and again to the CLI a restart gives the pane', async () => {
  const win = await openWindow()
  await win.write(DRAFT)
  await vi.waitFor(() => expect(backendSide.kept.get('pty-p0')).toEqual({ text: DRAFT, in_cli: '', formatted: true }), { timeout: 1_000 })
  await SWITCHES[0][1](win)
  await vi.waitFor(() => expect(backendSide.kept.get('pty-p1')).toEqual({ text: DRAFT, in_cli: '', formatted: true }), { timeout: 1_000 })
})

it('goes to the Messages panel when the new CLI cannot be opened and the pane is gone', async () => {
  const win = await openWindow()
  await win.write(DRAFT)
  const messaging = { openingWaits: () => false, queuedCountFor: () => 0, handOverQueue: () => {}, unregisterPane: () => {}, parkWhileEnding: async (_id: string, _hold: string, end: () => Promise<void>) => end() }
  expect(await app(win, { spawnPane: async () => null, messaging }).rebuildPaneViaResume('p0', { byUser: true, suppressBusyToast: true })).toBe('spawn-failed')
  expect(win.panes.value).toEqual([])
  expect(leftoverStash.entries.value.map((e) => [e.paneId, e.text])).toEqual([['p0', DRAFT]])
  expect(win.richPaneState.draft('p0')).toBeNull()
  nothingSent()
})

it('is gone once the pane is closed: no pane has it, one of the same id included', async () => {
  const win = await openWindow()
  await win.write(DRAFT)
  // onKill's own part for a pane that leaves the list, which closing one ends in.
  const kill = ast.statements.find((n): n is ts.FunctionDeclaration => ts.isFunctionDeclaration(n) && n.name?.text === 'onKill')!
  const leaves = kill.body!.statements.filter((n) => ts.isIfStatement(n) && n.expression.getText(ast) === '!keepInList' && n.getText(ast).includes('closingPanes.delete'))
  expect(leaves).toHaveLength(1)
  const scope = { keepInList: false, paneId: 'p0', closingPanes: new Set(), unreadReplies: new Map(), richPaneState: win.richPaneState, panes: win.panes, disconnectedPaneIds: { value: [] } }
  new Function(...Object.keys(scope), ts.transpile(leaves[0].getText(ast), { target: ts.ScriptTarget.ES2022 }))(...Object.values(scope))
  await flushPromises()
  expect(win.panes.value).toEqual([])
  expect([win.richPaneState.draft('p0'), win.richPaneState.showsFormatted('p0')]).toEqual([null, false])
  win.panes.value = [{ id: 'p0', agentKey: 'claude', realized: true, pinnedSessionId: 'other' }]
  await flushPromises()
  await win.view('rich')
  expect(win.box().element.value).toBe('')
  expect(leftoverStash.entries.value).toEqual([])
})
