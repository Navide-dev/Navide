// @vitest-environment happy-dom
// 12-26: a pane switched to another CLI kept its queue on "starting" for good.
// Its handoff was typed once, seconds after the start, and the pane was never
// told that it had settled, so nothing queued for it was ever sent. These run
// the real App functions and the real message queue on a stand-in CLI, with IO
// replaced at the boundaries.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { transformWithEsbuild } from 'vite'
import * as spawnKickoff from '../../lib/spawnKickoff'
import * as startupPrompts from '../../lib/startupPrompts'
import * as submitStall from '../../lib/submitStall'
import * as submitTurnConfirm from '../../lib/submitTurnConfirm'
import * as injectEcho from '../../lib/injectEcho'
import * as injectChunkSend from '../../lib/injectChunkSend'
import { createPaidMenuGuard } from '../../lib/paidMenuGuard'
import { activityShowsTurn, messagingGateStatus, renderEnvelope, renderSpawnKickoff } from '../../lib/agentMessaging'
import { runPipelineKickoff } from '../../lib/cliCoordination'
import * as pipelineDelivery from '../../lib/pipelineDelivery'
import { screenShowsBlockingDialog } from '../../lib/sessionMarkerTurn'
import { acpOnlyAgentSpec } from '../../lib/acpOnlyAgents'
import { matchAwaitingInput } from '../../lib/cliAwaitingInput'
import { answeringAccountMismatchItself, readAccountMismatch } from '../../lib/accountMismatch'
import { holdsSignIn, holdsSignInAboveDialog, holdsSignInAround, rowsApprove } from '../../lib/signInScreen'
import { buildPaneStatusReply } from '../../platform/terminal/lib/cliContext'
import { accountDialogText, answerPromptText, approvalBoxText, AWAITING_COMMAND_LINES, awaitingCommandText, awaitingPromptDisplay, awaitingPromptText, parseMenuOptions, screenShowsCursorMenu, screenShowsPaidMenu, asksQuestionMenu, menuSpeaksOfPaying, namesPaying, otherRowsSpeakOfPaying } from '../../lib/paneAnswerKeys'
import { screenShowsLoginStep } from '../../lib/claudeLoginStep'
import { screenShowsResumeMenu } from '../../lib/paneRescue'
import { inputBoxEmpty, readComposerLine, readsInputBox } from '../../lib/richComposerReaders'
import { quotaHoldsMessages, screenShowsLimitMenu, screenShowsUserDialog } from '../../lib/claudeLimitMenu'
import { createOpenCliSwitches } from '../../lib/openCliSwitches'
import { createRevivalHolds, paneExitedFor, spawnOrHandBack } from '../../lib/paneRevival'
import { unrecoveredLines } from '../../lib/paneRecoveryCheck'
import { claudeComposerText } from '../../lib/claudeComposer'
import { reclaimDraftHeld } from '../../lib/idleReclaim'
import { boxHoldsUnsent } from '../../lib/switchCarryOver'
import { richPaneState } from '../../lib/richPaneState'
import { acquirePaneRebuildLock, paneCanRebuild } from '../../platform/plugin-shell/lib/resume-command'
import { NOTICE_SENDER, useAgentMessaging, _resetMessagingForTest } from '../../composables/useAgentMessaging'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const GLOBALS = new Set(['Promise', 'Date', 'Array', 'Map', 'Set', 'Object', 'String', 'Number', 'JSON', 'Error', 'console', 'Math',
  'undefined', 'RegExp', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'localStorage'])
const FUNCTIONS = ['switchPaneCli', 'sendSwitchHandoff', 'kickoffRequestedPane', 'reportHeldPrompt', 'holdKickoffForStartupPrompt', 'startupPromptDeps',
  'waitTrustAnswered', 'waitForPromptReady', 'waitForStartupActivity', 'dismissStartupDialog', 'answerWorkspaceTrust',
  'pressContinueNotice', 'messagingHoldKey', 'deliveryHoldKey', 'sessionMarkerLine', 'paneAlive', 'paneCleanBytes',
  'paneScreenBlocked', 'waitForBlockingDialogClear', 'waitForQuiet', 'paneVisibleScreen', 'switchedCliEnded', 'reportHandoffState', 'switchedOntoSignIn', 'approvalHoldsSignIn', 'toolApprovalBox', 'asksToolApproval',
  'paneAnswerScreen', 'handoffStoppedOn', 'handoffToldOn', 'accountMismatchSelfAnswering', 'handoffStallDue', 'handoffScreenLeft', 'followSwitchHandoff', 'returnToOldCli', 'takeBackSwitch', 'queueLateHandoff', 'resumeOpenSwitch', 'startDeclined',
  'paneStillMovingIn', 'queueHandoffFirst', 'queueFirst', 'injectUnlessDialog', 'paneContinueState', 'followRoleHandoff', 'scheduleInjection', 'paneParkedOnPrompt', 'waitHeldWorkspaceTrust', 'heldWorkspaceTrust', 'sendSessionMarkerBootstrap', 'rebuildPaneClean',
  'switchedPaneGone', 'reportUnrecoveredPanes', 'paneTakesAnswer', 'paneHoldsTyping', 'paneReadyStatus', 'queueOpeningTask', 'openingHeld', 'keepsTaskOut', 'workspaceTrustShown', 'switchHoldsDraft', 'panesOnCli', 'paneAsksInWords', 'switchQuestionOpen', 'awaitRoleTurn', 'kickoffPacing', 'injectText', 'paidMenuOnScreen',
  'judgeQuotaPaneReadiness', 'quotaPaneHold', 'noteTurnActivity', 'noteConversation', 'menuAsksToPay', 'lowerCaseKeys', 'noteHandoffTyped', 'noteHandoffEntered', 'handoffMayBeIn', 'tellHandoffUnverified', 'handoffLeftUnsure', 'spawnAcpBack', 'withdrawAcpHandoff', 'queueAcpHandoff', 'acpHandoffRefused', 'cliSwitchDialogSays', 'tellHandoffUnverifiedOnce', 'paneDraftHeldForReclaim', 'paneNavideTypedLast']
// What App asks about a screen: one the harness does not have must not pass for "no".
const ASKS_THE_SCREEN = /OnScreen|Menu|Dialog|Shown|SignIn|Blocked/
const NOT_ASKED_HERE = new Set(['updatePromptOnScreen', 'paneParkedOnLimitMenu', 'blockingDialogShown'])
const absent = (name: string) => (ASKS_THE_SCREEN.test(name) && !NOT_ASKED_HERE.has(name)
  ? () => { throw new Error(`${name}: the harness has no stand-in for it`) }
  : vi.fn())
const CONSTANTS = ['MENU_KEEPS_OUT', 'paneContinueTold', 'KICKOFF_PROMPT_READY_TIMEOUT_MS', 'KICKOFF_PROMPT_READY_TIMEOUT_RESUME_MS', 'PROMPT_READY_QUIET_MS',
  'KICKOFF_MAX_ATTEMPTS', 'STARTUP_PROMPT_WATCH_MS', 'STARTUP_PROMPT_HOLD_MS', 'STARTUP_PROMPT_KEY_SETTLE_MS',
  'STARTUP_PROMPT_SCREEN_LINES', 'CLI_SWITCH_HANDOFF_ANSWER_MS', 'DISMISS_TIMEOUT_MS', 'NO_DIALOG_QUIET_MS', 'TRUST_DIALOG_PATTERNS',
  'BLOCKING_DIALOG_TIMEOUT_MS', 'AWAITING_SCREEN_LINES', 'CLI_SWITCH_STALL_MS', 'CLI_SWITCH_STALL_SETTLE_MS', 'CLI_SWITCH_STALL_LATEST_MS', 'CLI_SWITCH_HANDOFF_TRIES',
  'accountMismatchTries', 'ACCOUNT_MISMATCH_MAX_TRIES', 'openSwitches', 'rebuiltSwitches', 'SWITCH_MOVE_IN_MS', 'injectingPanes', 'acpHandoffs', 'eagerRestoreIds', 'QUESTION_BOX', 'MIN_INJECTION_LEAD_MS', 'ROLE_PROMPT_DELAY_MS', 'TYPING_HOLD_MS', 'SWITCH_STAYS_AFTER_MS']

type App = Record<string, (...args: any[]) => any> & { openSwitches: ReturnType<typeof createOpenCliSwitches> }

async function appFunctions(scope: Record<string, unknown>): Promise<App> {
  // Copied with its getters, which a spread would read once (cliSwitchAsked changes as the dialog asks).
  scope = Object.defineProperties({ terminalTwins: () => [] }, Object.getOwnPropertyDescriptors(scope))
  const functions = FUNCTIONS.map((name) => {
    const start = appSource.search(new RegExp(`(?:async )?function ${name}\\(`))
    expect(start, `${name} should exist`).toBeGreaterThan(-1)
    return appSource.slice(start, appSource.indexOf('\n}\n', start) + 2)
  })
  const constants = CONSTANTS.map((name) => {
    const start = appSource.indexOf(`\nconst ${name}`) + 1
    expect(start, `${name} should exist`).toBeGreaterThan(0)
    const line = appSource.slice(start, appSource.indexOf('\n', start))
    return /[[{]$/.test(line) ? appSource.slice(start, appSource.indexOf(line.endsWith('[') ? '\n]' : '\n}', start) + 2) : line
  }).map((line) => (typeof scope.answerMs === 'number' && line.startsWith('const CLI_SWITCH_HANDOFF_ANSWER_MS =') ? `const CLI_SWITCH_HANDOFF_ANSWER_MS = ${scope.answerMs}` : line))
  // The end of a restore: the marker, for a new conversation nothing else types it into.
  const last = appSource.indexOf("fresh && fresh.agentKey !== 'terminal' &&")
  const marker = appSource.slice(appSource.lastIndexOf('if (', last), appSource.indexOf('\n      }\n', last) + 8)
  expect(marker).toContain('void sendSessionMarkerBootstrap(fresh')
  functions.push(`function markRestoredPane(fresh: any) { ${marker} }`)
  const at = appSource.indexOf("registerCommand('ui.pane.setCli'")
  const command = appSource.slice(at, appSource.indexOf('\n})\n', at) + 4)
  const statusAt = appSource.indexOf("registerCommand('ui.pane.getStatus'")
  const statusCommand = appSource.slice(statusAt, appSource.indexOf('\n})\n', statusAt) + 4)
  const { code } = await transformWithEsbuild(
    `${[...constants, ...functions, command, statusCommand].join('\n')}\nreturn { ${FUNCTIONS.join(', ')}, openSwitches, markRestoredPane }`, 'AppSwitchHandoff.ts', { loader: 'ts' })
  const proxy = new Proxy(scope, {
    has: (target, key) => typeof key === 'string' && (key in target || !GLOBALS.has(key)),
    get: (target, key) => (key === Symbol.unscopables ? undefined : key in target ? target[key as string] : absent(String(key))),
  })
  return new Function('scope', `with (scope) { return (function () {${code}})() }`)(proxy)
}

const WORKSPACE = '/Users/alex/proj'
const COMPOSER = ' > '
const codexTrust = (folder: string): string => [
  ` You are in ${folder}`,
  '',
  ' Trust this folder? Codex can read, edit, and run files here, subject to your permission settings.',
  '',
  ' › 1. Trust and continue',
  '   2. Open restricted',
].join('\n')
const agyTrust = (folder: string, cursorOnYes = true): string => [
  `Accessing workspace: ${folder}`,
  '',
  'Do you trust the contents of this project?',
  '',
  `${cursorOnYes ? '>' : ' '} Yes, I trust this folder`,
  `${cursorOnYes ? ' ' : '>'} No, exit`,
].join('\n')
const HOOKS = [' Hooks need review', ' 1 hook is new or changed.', '', ' › 1. Review hooks', '   2. Trust all and continue', '',
  ' Press enter to confirm or esc to go back'].join('\n')
const THEME = [' Pick a theme', ' ❯ 1. Dark', '   2. Light', '', ' Enter to confirm'].join('\n')
// Antigravity's box at rest (cliAwaitingInput.test.ts), under an opening that ends on a question.
const agyBox = (line = '', footer = '? for shortcuts      Gemini 3.8 Flash · medium'): string =>
  ['  What would you like to work on?', '─────────────', `> ${line}`, '─────────────', footer].join('\n')
// The question an opened Antigravity stood on when its first task did not go in (0.2.59).
const AGY_OPENED = agyBox().replace('What would you like to work on?', '請問需要協助處理什麼任務？')
// Antigravity out of quota: rows without numbers, a status line under the key hint (12-26).
const AGY_QUOTA = ["⚠ You've reached your Google AI Pro quota limit. Resets 7:30 PM.", '─'.repeat(40), '>', '─'.repeat(40),
  'Antigravity CLI  quota limit reached', 'Quota limit reached  (Google AI Pro)', '', '> Upgrade to AI Ultra',
  '  You can upgrade to a Google AI Ultra plan to receive higher rate limits.', '  Add AI credits', '  Purchase top-up credits in your browser',
  '  Switch model', '  Continue with another available model (/model)', '  Not now', '  Wait until quota resets 7:30 PM', '',
  'Keyboard: ↑/↓ Navigate  enter Select  esc Close', '', '                    auto · Gemini Neon · high'].join('\n')
const PAID_MENU = '  What do you want to do?\n\n› 1. Buy more credits\n  2. Wait\n\n  Press enter to confirm or esc to cancel'
const HANDOFF = 'You are taking over this pane. The last task was the build.'
const QUEUED = 'please look at the build'
const CLEAR = '\x15'

/** The old CLI's last turn ended on a question, and what else is on its pane. */
type Asks = { screen: string; kind?: string; inWords?: boolean; ref?: Record<string, unknown>; box?: boolean; dialog?: boolean; origin?: string; midTurn?: boolean; acp?: boolean }

/** Switch "worker" from Claude to Codex (or `to`), with one message already waiting for
 *  it. The new CLI opens on `screen`; Enter there opens its input box. */
async function switchPane(opts: { /** The user asked for the switch. */ byUser?: boolean; /** The new CLI is not started at all. */ newFails?: boolean; /** The old pane is an ACP pane, with this ACP session. */ acp?: string; /** A CLI without a terminal version. */ noSpec?: string; /** The new CLI is an ACP pane; how each prompt sent to it ends, then 'sent'. */ toAcp?: Array<'sent' | 'refused' | 'unsure' | 'hangs'>; /** Why it takes no message yet. */ acpHold?: string; /** The "Switch CLI" dialog is open for the pane: it asked for this switch and waits for the answer, its ask failed, or something else asked. */ cliDialog?: 'asked' | 'failed' | 'open'; /** How long the switch waits before it answers "waiting" (CLI_SWITCH_HANDOFF_ANSWER_MS). */ answerMs?: number; to?: string; screen?: string; status?: string; injects?: boolean | 'throws' | 'hangs' | /** Enter went out, and nothing showed it was taken. */ 'unseen' | /** The same, read as not submitted, with no echo seen. */ 'unechoed' | /** The same, its echo seen. */ 'held'; roleKey?: string; spawnMs?: number; queued?: string[]; diesAtOnce?: boolean; folder?: 'waiting' | 'declined'; oldFails?: boolean; rebuildFails?: 'null' | 'throws'; noneStarts?: boolean; roleTakesMs?: number; opensUp?: boolean; byCommand?: boolean; account?: string; keyOnly?: boolean; killMs?: number; from?: string; asks?: Asks; opening?: string; handoffAnswer?: string; /** Typed by App.vue's own injectText, with its checks. */ realTyping?: boolean; /** The new CLI has no conversation until something is said in it. */ saysNothing?: boolean; /** Claude's dialogs are told by their shape, as in App.vue. */ realDialogs?: boolean; /** What a paste leaves on screen. */ pasted?: (text: string) => string; roleAnswer?: [screen: string, kind: string]; /** How the wait for the role's turn to settle ends when that turn was not heard to start. */ roleSettles?: 'no-activity' | 'timeout' } = {}) {
  type DialogAsked = { paneId: string; at: number; answeredAt?: number; unverified: Promise<boolean> }
  let dialogAsked: DialogAsked | null = null
  const typed: Array<[string, string]> = []
  const left: string[] = [] // panes the user is told a text is still in the box of
  const paneTurnStartedAt = new Map<string, number>()
  const paneTurnCompleteAt = new Map<string, number>()
  const paneTurnActiveAt = new Map<string, number>()
  const states: Array<Record<string, any>> = []
  const records: Array<Record<string, any>> = []
  const unspawned: string[] = [] // panes whose record is taken away
  const acpPanes = new Set(opts.acp === undefined ? [] : ['old'])
  const prompts: string[] = [] // every prompt an ACP pane was sent, taken or not
  let acpHold: string | null = opts.acpHold ?? null
  const toasts: string[] = []
  const verdicts: Array<Record<string, any>> = [] // what cli_open_agent is told
  const notices: Array<Record<string, any>> = [] // to the workspace's chats, in the order of what follows
  let heard = 0 // how many of those the backend has passed on
  const closed: Array<Record<string, any>> = [] // to the pane's own chat, with the button that wakes it
  const commands = new Map<string, (args: unknown) => Promise<any>>()
  const old = {
    id: 'old', agentKey: opts.from ?? 'claude', realized: true, workspacePath: WORKSPACE, origin: opts.asks?.origin ?? 'manual', roleKey: opts.roleKey ?? '',
    injectionStatus: 'skipped', kickoffStatus: 'none', kickoffPrompt: '', messagingName: 'worker', model: 'opus', profileId: opts.account,
    pinnedSessionId: 'sess-1', sessionOnDisk: true,
  }
  const panes = { value: [old] as Array<Record<string, any>> }
  const restoringPanePromises = new Map<string, unknown>()
  let dialogUp = false // a sign-in or payment dialog of Claude's
  let scrolled = '' // above the visible screen, read only for a command's whole box
  const screenRef = (screen: string, status: string) => {
    const ref: Record<string, any> = {
      sessionId: 's', status: 'running', displayStatus: status, awaitingKind: null, cleanBytesSeen: 500, cleanBuffer: screen,
      lastRawActivityAt: Date.now(), markBoxOnScreen: vi.fn(), terminalSize: () => ({ cols: 120, rows: 40 }), isBracketedPasteActive: () => !!opts.pasted,
      readScreenTail: (lines: number) => (lines === AWAITING_COMMAND_LINES ? scrolled : '') + ref.cleanBuffer, readVisibleScreen: () => ref.cleanBuffer,
    }
    return ref
  }
  const paneRefs: Record<string, any> = { old: screenRef(COMPOSER, 'idle') }
  // The user is asked first about the folder the new CLI starts in.
  let folder: 'waiting' | 'declined' | null = null
  let folderPane = 'new'
  const answerFolder = (allowed: boolean): void => {
    folder = allowed ? null : 'declined'
    Object.assign(paneRefs[folderPane], allowed ? { status: 'running', displayStatus: 'idle', sessionId: 's' } : { status: 'error', displayStatus: 'stopped' })
  }
  const exit = (): void => { Object.assign(paneRefs.new, { status: 'exited', displayStatus: 'exited' }) }
  const muted = new Set(['old'])
  const favorite = new Set(['old'])
  const minimizedPanes = { value: new Set(['old']) }
  const savedMinimized: string[] = []
  const mark = (set: Set<string>) => (id: string, on: boolean): void => { if (on) set.add(id); else set.delete(id) }
  const folderState = (id: string) => (id === folderPane ? folder : null)
  const show = (screen: string, id = 'new'): void => {
    paneRefs[id].cleanBuffer = screen
    paneRefs[id].cleanBytesSeen += screen.length + 1
    paneRefs[id].lastRawActivityAt = Date.now()
  }
  _resetMessagingForTest()
  localStorage.clear()
  const messaging = useAgentMessaging()
  const spawnPane = vi.fn(async (o: Record<string, any>) => {
    if (opts.spawnMs) await new Promise((done) => setTimeout(done, opts.spawnMs))
    if (opts.newFails && spawnPane.mock.calls.length === 1) return null
    if (opts.oldFails && spawnPane.mock.calls.length === 2) return null
    if (opts.noneStarts && spawnPane.mock.calls.length > 1) return null
    if (opts.rebuildFails && spawnPane.mock.calls.length === 2) {
      if (opts.rebuildFails === 'throws') throw new Error('no such program')
      return null
    }
    // The first is the new CLI; the one after it is the old CLI coming back.
    const id = spawnPane.mock.calls.length > 1 ? 'back' : 'new'
    if (o.display === 'acp') acpPanes.add(id)
    const pane = {
      ...old, id, agentKey: o.agentKey, sessionMarker: `at-pane:${id}`, kickoffPrompt: o.kickoffPrompt ?? '',
      kickoffStatus: o.kickoffPrompt ? 'pending' : 'none', formerPaneIds: o.formerPaneIds,
      // One started afresh (rebuildPaneClean) has no conversation, as spawnPane has it.
      sessionOnDisk: opts.saysNothing || (spawnPane.mock.calls.length > 1 && o.isResume === false) ? undefined : true,
    }
    // In the place of the one it replaces, with what is queued for it, as App.vue does.
    panes.value = panes.value.map((p) => (p.id === o.replacePaneId ? pane : p))
    messaging.handOverQueue(o.replacePaneId, id)
    messaging.unregisterPane(o.replacePaneId)
    paneRefs[id] = id === 'back' ? screenRef(COMPOSER, 'idle') : screenRef(opts.screen ?? COMPOSER, opts.status ?? 'idle')
    if (id === 'new' && opts.diesAtOnce) exit()
    if (id === 'back' && folder === 'waiting' && o.agentKey !== old.agentKey) {
      // The new CLI rebuilt: it asks about its folder again.
      folderPane = 'back'
      Object.assign(paneRefs.back, { status: 'idle', displayStatus: 'awaiting', sessionId: null })
    }
    if (id === 'new' && opts.folder) {
      folder = opts.folder
      Object.assign(paneRefs.new, { status: 'idle', displayStatus: 'awaiting', sessionId: null })
      if (folder === 'declined') answerFolder(false)
    }
    messaging.registerPane(id, o.agentKey, 'worker')
    if (id === 'new' && opts.roleKey && !folder) app.scheduleInjection(pane)
    return id
  })
  const app: App = await appFunctions({
    ...pipelineDelivery, ...spawnKickoff, ...startupPrompts, ...submitStall, ...submitTurnConfirm, ...injectEcho,
    holdsSignIn, holdsSignInAboveDialog, holdsSignInAround, readAccountMismatch, answeringAccountMismatchItself, copyOnAccountMismatch: () => true, answerPromptText, screenShowsLoginStep, screenShowsResumeMenu, accountDialogText, approvalBoxText, AWAITING_COMMAND_LINES, buildPaneStatusReply, readPaneShareText: (ref: Record<string, any>) => ref.cleanBuffer, awaitingPromptDisplay, optionScopesFor: () => [],
    asksQuestionMenu, menuSpeaksOfPaying, namesPaying, otherRowsSpeakOfPaying, rowsApprove,
    claudeComposerText, reclaimDraftHeld, boxHoldsUnsent, paneInjectedAt: new Map<string, number>(),
    messagingGateStatus, renderEnvelope, renderSpawnKickoff, inputBoxEmpty, readComposerLine, readsInputBox, quotaHoldsMessages, screenShowsPaidMenu, screenShowsCursorMenu, awaitingPromptText, awaitingCommandText, parseMenuOptions, screenShowsBlockingDialog, spawnOrHandBack, acquirePaneRebuildLock,
    paidGuard: createPaidMenuGuard({ agentKey: (id) => panes.value.find((p) => p.id === id)?.agentKey ?? 'claude', screens: (id) => [paneRefs[id]?.cleanBuffer ?? ''], onLeft: (id) => left.push(id), quiet: (id) => app.messagingHoldKey(id) === null, turnSince: (id, at) => (paneTurnStartedAt.get(id) ?? 0) > at }),
    LEFT_TEXT_LINES: 200, READY_GROWTH_MIN: injectEcho.READY_GROWTH_MIN,
    // What the real injectText needs up to its first key (realTyping).
    ...injectChunkSend, agentUsesBracketedPaste: () => true, injectionChunks: (body: string) => [body], flattenForInjection: (t: string) => t,
    inputBlocks: { get: () => null, onUnblocked: () => {} }, awaitEcho: async () => (opts.pasted ? { outcome: 'ready', echo: 'growth' } : { outcome: 'silent' }), composerClearKeys: () => [CLEAR], screenShowsLimitMenu, clearLeftoverPrompt: async () => {},
    BRACKETED_PASTE_START: '\x1b[200~', BRACKETED_PASTE_END: '\x1b[201~',
    runPipelineKickoff, ROLE_STANDBY_SUFFIX: '', KICKOFF_ECHO_WAIT_MS: 120_000, PARKED_ON_PROMPT_REASON: 'parked',
    rolesApi: { find: (key: string) => (key === 'reviewer' ? { label: 'Reviewer', system_prompt: 'ROLE PROMPT' } : undefined) },
    setPrepStatus: (p: Record<string, any>, next: string) => { p.preparationStatus = next },
    createOpenCliSwitches, OPEN_CLI_SWITCH_KEPT_MS: 6 * 3_600_000,
    pendingPtyLostPanes: new Set(), pendingOffScreenPtyLostPanes: new Set(), restoringPanePromises, scheduledRestoreIds: new Set(),
    isPaneMuted: (id: string) => muted.has(id), isPaneFavorite: (id: string) => favorite.has(id),
    minimizedPanes, stagesApi: { stages: { value: [] } },
    rekeyLineage: (from: string, to: string) => app.resumeOpenSwitch(from, to),
    setPaneMuted: mark(muted), setPaneFavorite: mark(favorite),
    panes, paneRefs, messaging, spawnPane,
    TERMINAL_AGENT_KEY: 'terminal', TURN_START_SIGNAL: submitTurnConfirm.TURN_START_SIGNAL, NOTICE_SENDER, paneScreenAgentKey: (p?: { agentKey: string }) => p?.agentKey,
    matchAwaitingInput: (agent: string, screen: string) => !!opts.asks?.box || matchAwaitingInput(agent, screen), userDialogShown: (id: string) => dialogUp || !!opts.asks?.dialog || (!!opts.realDialogs && opts.to === 'claude' && paneRefs[id].awaitingKind !== 'question' && screenShowsUserDialog(paneRefs[id].cleanBuffer)), paneAgentSpec: (key: string) => (key === opts.noSpec ? undefined : {}), agentSpecs: [{ agentKey: 'claude', resumeArgs: ['--resume'] }], skipFlagFor: () => '',
    registerCommand: (name: string, run: (args: unknown) => Promise<unknown>) => { commands.set(name, run) },
    // Each conversation has an id of its own, as each CLI gives it.
    paneResumeSessionId: (p: { id: string; agentKey: string }) => (p.agentKey === 'claude' ? 'sess-1' : `sess-${p.id}`), buildResumeCommand: (key: string, id: string) => `${key} --resume ${id}`,
    sendQuiet: async (type: string, payload: Record<string, any>) => {
      if (type === 'panes.recovery_failed') {
        notices.push(payload)
        await new Promise((done) => setTimeout(done, 500)) // the backend passes it on
        heard = notices.length
      }
      if (type === 'manual_pane.unspawn') unspawned.push(payload.pane_id)
      if (type !== 'manual_pane.spawn') return
      records.push(payload)
      if (opts.opensUp) minimizedPanes.value = new Set()
    },
    persistPaneMinimized: (id: string, on: boolean) => { if (on) savedMinimized.push(id) },
    switchPendingHolds: new Set<string>(), hasQueuedModel: () => false, waitsForSessionChoice: () => false, limitMenuShown: () => false,
    rebuildingPanes: new Set<string>(), modelSwitchingPanes: new Set<string>(),
    pushReadyPanes: new Set(), pushUnclearAt: new Map(), terminalAtPrompt: new Map(), VENDORS_WITHOUT_TURN_END: new Set(),
    paneTurnStartedAt, runPaneSentAt: new Map(), paneTurnCompleteAt, waitForActivityThenSettle: async () => opts.roleSettles, paneLastActiveAt: new Map(opts.asks?.midTurn ? [['old', 1]] : []), startupTrustWatches: new Map(),
    useChannels: () => ({ paneClosed: (id: string, info: Record<string, any>) => { closed.push({ id, ...info, recorded: records.length, noticed: heard }) } }),
    unrecoveredLines, revealInvisibleText: (text: string) => text, i18n: { global: { t: (key: string) => key } }, notifyRestore: { toast: (text: string) => { toasts.push(text) } }, sysNotify: { notifyPaneState: vi.fn() }, pipelineLog: vi.fn(), currentWorkspace: { value: '/Users/alex/other' },
    richPaneState, accountFollow: { remove: vi.fn(), has: () => false }, FOLLOW_SWITCH_AGENT: 'claude', quotaFailover: { paneHeldBack: () => false }, paneOnPaidLimitMenu: () => false,
    newerSessions: new Map(), resumableOnce: async (p: Record<string, any>) => !!p.sessionOnDisk, paneCanRebuild: (p: Parameters<typeof paneCanRebuild>[0]) => p.agentKey !== 'claude' || paneCanRebuild(p),
    activityShowsTurn, paneTurnActiveAt, paneTurnInterruptedAt: new Map(),
    DEFAULT_SLOT_ID: '__default__',
    // Opened on the pane before the switch; it follows that id as App's cliSwitchPane does.
    cliSwitchPane: { get value() { return opts.cliDialog ? panes.value.find((p) => p.id === 'old' || p.formerPaneIds?.includes('old')) ?? null : null } },
    get cliSwitchAsked() { return dialogAsked },
    answerMs: opts.answerMs,
    cliProfilesApi: {
      findProfile: () => undefined, defaultProfileId: () => 'login', newPaneProfileId: () => 'key-for-new-panes',
      apiKeyOnlyAgents: { value: opts.keyOnly ? ['claude'] : [] },
    },
    duringAcpSpawn: (spawn: () => unknown) => spawn(),
    acp: { owns: (id: string) => !!opts.asks?.acp || acpPanes.has(id), sessionOf: (id: string) => (id === 'old' && paneRefs.old ? opts.acp ?? '' : ''), startDeclined: () => acpHold === 'declined', holdKey: () => acpHold },
    acpOnlyAgentSpec, acpEnabled: { value: true },
    paneOrderSwaps: { begin: vi.fn(), end: () => null, cancel: vi.fn() },
    heldStarts: {
      settled: async (id: string) => { while (folderState(id) === 'waiting') await new Promise((done) => setTimeout(done, 500)) },
      state: folderState, mayAnswer: async () => true, trustWaits: () => false,
      queueTask: (id: string, task: string) => folderState(id) === 'waiting' && !!messaging.sendMessage(NOTICE_SENDER, 'worker', task),
    },
    onKill: async (id: string) => {
      if (opts.killMs && id === 'new') await new Promise((done) => setTimeout(done, opts.killMs))
      delete paneRefs[id]
      messaging.unregisterPane(id)
    },
    sleep: (ms: number) => new Promise((done) => setTimeout(done, ms)),
    backend: {
      status: { value: 'connected' },
      send: async (type: string, payload: Record<string, any>) => {
        if (type === 'pane.handoff_state') states.push(payload)
        if (type === 'agent_spawn.kickoff') verdicts.push(payload)
        if (type !== 'terminal.input') return { ok: true, payload: { ok: true } }
        typed.push(['keys', payload.data])
        const id = String(payload.terminal_session_id ?? '').replace(/^s-/, '') === 'fresh' ? 'fresh' : 'new'
        if (payload.data === '\r') {
          show(COMPOSER, id)
          if (opts.pasted) paneTurnStartedAt.set(id, Date.now()) // its turn starts
        }
        else if (opts.pasted && payload.data === CLEAR) show(opts.pasted(''), id)
        else if (opts.pasted && payload.data.length > 2) show(opts.pasted(payload.data.replace(/\x1b\[20[01]~/g, '')), id)
        return { ok: true, payload: { ok: true } }
      },
    },
    injectPane: async (id: string, text: string, label: string, lines: boolean, abort: unknown, seen?: Record<string, unknown>) => {
      if (opts.realTyping) {
        paneRefs[id].sessionId = `s-${id}` // it finds the pane by its session
        return app.injectText(paneRefs[id].sessionId, text, label, lines, abort, seen)
      }
      if (text.startsWith('ROLE PROMPT')) {
        if (opts.roleTakesMs) await new Promise((done) => setTimeout(done, opts.roleTakesMs))
        typed.push(['role', text])
        if (opts.roleAnswer) {
          const [cleanBuffer, awaitingKind] = opts.roleAnswer
          Object.assign(paneRefs[id], { cleanBuffer, displayStatus: 'awaiting', awaitingKind, lastRawActivityAt: Date.now() })
        }
        return true
      }
      const intoDialog = ![COMPOSER, agyBox(), AGY_OPENED].includes(paneRefs[id].cleanBuffer)
      typed.push([intoDialog ? 'handoff into the dialog' : 'handoff', text])
      if (opts.injects === 'hangs') return new Promise<boolean>(() => {}) // Navide ends meanwhile
      if (opts.injects === 'throws') throw new Error('the pane went away')
      if (intoDialog || opts.injects === false) return false
      if (opts.injects === 'unechoed' || opts.injects === 'held') {
        Object.assign(seen ?? {}, { enters: 1, ...(opts.injects === 'held' ? { echo: 'growth' } : {}) })
        return false
      }
      if (opts.injects === 'unseen') {
        Object.assign(seen ?? {}, { echo: 'growth', submit: 'growth', enters: 1 })
        return true
      }
      if (opts.handoffAnswer) Object.assign(paneRefs[id], { cleanBuffer: opts.handoffAnswer, displayStatus: 'awaiting', awaitingKind: 'question' })
      Object.assign(seen ?? {}, { echo: 'tail', submit: 'tail-left' })
      return true
    },
  })
  messaging.configureMessaging({
    now: () => Date.now(),
    deliver: async (id, text) => {
      if (acpPanes.has(id) && opts.toAcp) {
        prompts.push(text)
        const how = opts.toAcp.shift() ?? 'sent'
        if (how === 'hangs') await new Promise((done) => setTimeout(done, 60_000))
        if (how === 'refused') return false
        if (how === 'unsure') return { unconfirmed: true }
      }
      if (opts.pasted) {
        const seen: Record<string, unknown> = {}
        paneRefs[id].sessionId = `s-${id}`
        const ok = await app.injectText(`s-${id}`, text, 'agent-msg', true, undefined, seen)
        if (!ok && seen.limitMenu) return null // back to the head of the queue, as deliverAgentMessage does
      }
      typed.push(['message', text])
      return true
    },
    isPaneIdle: (id) => app.deliveryHoldKey(id) === null,
    idleHoldKey: (id) => app.deliveryHoldKey(id),
    // As App.vue supplies them (App.messagingPaneExited.test.ts pins the text).
    paneExited: (id) => paneExitedFor({
      pane: panes.value.find((p) => p.id === id) as { id: string; realized?: boolean } | undefined,
      acp: false, status: paneRefs[id]?.displayStatus, revivingIds: [app.openSwitches], holds: createRevivalHolds(),
    }),
    startDeclined: (id) => app.startDeclined(id) && !app.openSwitches.has(id),
    openingDelivered: (id) => { panes.value.find((p) => p.id === id)!.kickoffStatus = 'sent' },
  })
  messaging.registerPane('lead', 'claude', 'lead')
  messaging.registerPane('old', 'claude', 'worker')
  // The old CLI was at work when the message came in, and has just stopped.
  paneRefs.old.displayStatus = 'starting'
  const queued = opts.queued ?? [QUEUED]
  for (const text of queued) messaging.sendMessage('lead', 'worker', text)
  if (opts.opening) messaging.sendMessage('lead', 'worker', opts.opening, { openingTask: renderSpawnKickoff(opts.opening, 'lead') })
  messaging.pump()
  expect(messaging.queuedCountFor('old')).toBe(queued.length + (opts.opening ? 1 : 0))

  const startedAt = Date.now()
  const kickoffs: string[] = []
  // What cliSwitchSend keeps of the dialog's own ask: its answer, when it gets one.
  let dialogAnswer: (unverified: boolean) => void = () => {}
  if (opts.cliDialog === 'asked' || opts.cliDialog === 'failed') {
    const asked: DialogAsked = { paneId: 'old', at: Date.now(), unverified: Promise.resolve(false) }
    asked.unverified = new Promise<boolean>((resolve) => { dialogAnswer = resolve }).finally(() => { asked.answeredAt = Date.now() })
    dialogAsked = asked
  }
  if (opts.cliDialog === 'failed') dialogAnswer(false)
  let answeredAfter = -1
  if (opts.byCommand) paneRefs.old.displayStatus = 'idle'
  if (opts.asks) {
    const { screen, kind = 'question', inWords = true, ref } = opts.asks
    Object.assign(paneRefs.old, { cleanBuffer: screen, displayStatus: 'awaiting', awaitingKind: kind, ...ref })
    Object.assign(old, { askedInWords: inWords || undefined })
  }
  const result = (opts.byCommand
    ? commands.get('ui.pane.setCli')!({ paneId: 'old', agentKey: opts.to ?? (opts.from === 'codex' ? 'claude' : 'codex'), kickoff: HANDOFF })
    : app.switchPaneCli('old', { agentKey: opts.to ?? 'codex', kickoff: HANDOFF, ...(opts.byUser ? { byUser: true } : {}), ...(opts.toAcp ? { acp: true } : {}), onKickoff: (s: string) => { kickoffs.push(s); dialogAnswer(s === 'unverified') } }))
    .then((r: unknown) => { answeredAfter = Date.now() - startedAt; return r })
  await vi.advanceTimersByTimeAsync(0) // the old CLI ends, the new one starts
  return {
    app, typed, left, paneTurnStartedAt, paneTurnCompleteAt, toasts, verdicts, kickoffs, result, spawnPane, show, messaging, states, records, unspawned, prompts,
    fromChat: (text: string) => messaging.acceptRemoteMessage({ msgKey: `chat:${text}`, targetPaneId: 'new', fromDisplay: 'telegram:alex', content: text, external: true, userInput: true }),
    acpReady: () => { acpHold = null },
    acpDeclined: () => { acpHold = 'declined' },
    inQueue: () => messaging.messages.value.filter((m) => m.status === 'queued').map((m) => m.content), notices, closed, opts, answerFolder,
    exit, muted, favorite, minimizedPanes, savedMinimized, panes,
    get minimized() { return minimizedPanes.value },
    rebuild: () => app.rebuildPaneClean('new'),
    /** The CLI ends its turn on a question, or on something it waits for. */
    dialog: (up: boolean) => { dialogUp = up },
    scrolledAbove: (lines: string) => { scrolled = lines },
    ask: (screen: string, kind: string | null = 'question', id = 'new') => {
      Object.assign(paneRefs[id], { cleanBuffer: screen, displayStatus: 'awaiting', awaitingKind: kind, lastRawActivityAt: Date.now() })
    },
    /** The pane is an ordinary new one, opened by "lead" with a task. */
    open: (screen: string, kind: string | null, task: string, agentKey = 'antigravity', requestId?: string): Promise<boolean> => {
      paneRefs.fresh = screenRef(screen, kind === 'idle' ? 'idle' : 'awaiting')
      paneRefs.fresh.awaitingKind = kind === 'idle' ? null : kind
      panes.value = [...panes.value, { ...old, id: 'fresh', agentKey, roleKey: '', messagingName: 'helper', sessionMarker: '' }]
      messaging.registerPane('fresh', agentKey, 'helper')
      return app.kickoffRequestedPane('fresh', 'lead', task, requestId)
    },
    ref: (id: string) => paneRefs[id],
    settle: () => { paneRefs.new.displayStatus = 'idle' },
    /** The dialog asks for this pane's switch, and hears in `heard` whether the handoff is not known to be in. */
    dialogAsks: (paneId: string, heard: Promise<boolean>) => {
      const asked: DialogAsked = { paneId, at: Date.now(), unverified: heard }
      asked.unverified = heard.finally(() => { asked.answeredAt = Date.now() })
      dialogAsked = asked
    },
    startedAt,
    busy: () => { paneRefs.new.displayStatus = 'running' },
    /** The user closes the pane: its CLI ends at once, the list lets go of it once the backend answered. */
    close: async (listed = 0) => {
      app.openSwitches.close('new', true) // onKill's first step (acp-unchanged-main.json holds its text)
      exit()
      if (listed) await new Promise((done) => setTimeout(done, listed))
      messaging.unregisterPane('new')
      panes.value = []
    },
    /** Navide starts again and the pane comes back as "again": nothing in memory is left of the switch.
     *  `inWindow`: no restart, the pane is rebuilt here, on its conversation ('resumed') or without one ('afresh'). */
    restart: (screen: string, { moving = 0, inWindow = '' as '' | 'resumed' | 'afresh', from = 'new', to = 'again' } = {}) => {
      if (!inWindow) app.openSwitches.close(from, false)
      paneRefs[to] = screenRef(screen, 'idle')
      messaging.handOverQueue(from, to)
      messaging.unregisterPane(from)
      delete paneRefs[from]
      panes.value = [{ ...old, id: to, agentKey: opts.to ?? 'codex', sessionMarker: `at-pane:${to}`, formerPaneIds: from === 'new' ? ['new'] : [from, 'new'], sessionOnDisk: inWindow === 'afresh' ? undefined : true }]
      messaging.registerPane(to, opts.to ?? 'codex', 'worker')
      if (acpPanes.has(from)) acpPanes.add(to)
      if (folder) {
        // The folder is still being asked about.
        folderPane = to
        Object.assign(paneRefs[to], { status: 'idle', displayStatus: 'awaiting', sessionId: null })
      }
      if (moving) {
        restoringPanePromises.set(from, null)
        setTimeout(() => restoringPanePromises.delete(from), moving)
      }
      app.resumeOpenSwitch(from, to)
      app.markRestoredPane(panes.value[0])
    },
    /** The handoff turns out to be in. */
    settleSwitch: () => { app.openSwitches.delete('new') },
    /** The CLI's log shows a turn under way. */
    turnStarts: (id: string) => { paneTurnActiveAt.set(id, Date.now()) },
    /** Its hook says a tool waits. */
    hookHolds: () => { paneRefs.new.awaitingHeld = () => ({ since: 1, key: 'Bash' }) },
    status: (id = 'new', withCommand = false) => commands.get('ui.pane.getStatus')!({ paneId: id, withCommand }) as any,
    holdsSwitch: (id: string) => app.openSwitches.has(id),
    setCli: (args: Record<string, unknown>) => commands.get('ui.pane.setCli')!(args),
    messages: () => typed.filter(([kind]) => kind === 'message').map(([, text]) => text),
    answeredAfter: () => answeredAfter,
    pane: () => panes.value[0],
    /** What the pane answers when its account is to be switched. */
    accountSwitch: (transactionId?: string): Promise<any> => app.judgeQuotaPaneReadiness(panes.value[0].id, { needsResume: true, transactionId }),
    /** Let time pass, the queue pumped as the window does. */
    pass: async (ms: number) => {
      for (let at = 0; at < ms; at += 1_000) {
        await vi.advanceTimersByTimeAsync(1_000)
        messaging.pump()
      }
    },
    order: () => typed.map(([kind]) => kind),
  }
}

describe('the handoff of a pane switched to another CLI, and what was queued for it', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(Date.UTC(2026, 11, 26))
  })
  afterEach(() => {
    _resetMessagingForTest()
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it('goes in once, and the queued message follows it', async () => {
    const h = await switchPane()
    await h.pass(60_000)
    expect(h.order()).toEqual(['handoff', 'message'])
    expect(h.typed[0][1]).toContain(HANDOFF)
    // What the backend matches the new CLI's session file by; no report-back footer.
    expect(h.typed[0][1]).toContain('agent-team-session: at-pane:new')
    expect(h.typed[0][1]).not.toContain('---MSG-START---')
    expect(h.typed[1][1]).toContain(QUEUED)
    expect([h.kickoffs, h.pane().kickoffStatus, await h.result]).toEqual([['sent'], 'sent', undefined])
  })

  it("answers the trust dialog on the pane's own folder, then types", async () => {
    const h = await switchPane({ screen: codexTrust(WORKSPACE) })
    await h.pass(60_000)
    expect(h.order()).toEqual(['keys', 'handoff', 'message'])
    expect(h.typed[0][1]).toBe('\r')
    expect(h.kickoffs).toEqual(['sent'])
  })

  it('waits for the user on a trust dialog left to them, and goes on once it is answered', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other') })
    await h.pass(180_000)
    // Nothing typed into the dialog; the switch itself has answered, in time.
    expect(h.typed).toEqual([])
    expect(h.kickoffs).toEqual(['waiting'])
    expect(h.answeredAfter()).toBeLessThan(45_000)
    expect(h.messaging.queuedCountFor('new')).toBe(1)
    h.show(COMPOSER)
    await h.pass(30_000)
    expect(h.order()).toEqual(['handoff', 'message'])
    expect([h.kickoffs, h.pane().kickoffStatus]).toEqual([['waiting'], 'sent'])
  })

  it("goes on by itself past Antigravity's trust screen for the pane's own folder", async () => {
    const h = await switchPane({ to: 'antigravity', screen: agyTrust(WORKSPACE) })
    await h.pass(60_000)
    expect(h.order()).toEqual(['keys', 'handoff', 'message'])
    expect(h.typed[0][1]).toBe('\r')
    expect(h.kickoffs).toEqual(['sent'])
  })

  it.each([
    ['another folder', agyTrust('/Users/alex/other')],
    ['the cursor on No', agyTrust(WORKSPACE, false)],
  ])("leaves Antigravity's trust screen to the user (%s), and goes on once it is answered", async (_name, screen) => {
    const h = await switchPane({ to: 'antigravity', screen })
    await h.pass(180_000)
    expect(h.typed).toEqual([])
    expect(h.kickoffs).toEqual(['waiting'])
    h.show(COMPOSER)
    await h.pass(30_000)
    expect(h.order()).toEqual(['handoff', 'message'])
  })

  it('answers within its time when the CLI is slow to start and to be ready', async () => {
    const h = await switchPane({ status: 'running', spawnMs: 20_000 })
    await h.pass(120_000)
    expect(h.kickoffs).toEqual(['waiting'])
    expect(h.answeredAfter()).toBeLessThan(45_000)
    expect(h.order()[0]).toBe('handoff')
    expect(h.states[0]).toMatchObject({ pane_id: 'new', state: 'starting', screen: '' })
  })

  it('types nothing into a dialog that takes only Enter or Esc, however long it stays', async () => {
    const h = await switchPane({ screen: HOOKS })
    await h.pass(400_000)
    expect(h.typed).toEqual([])
    expect(h.kickoffs).toEqual(['waiting'])
    expect(h.messaging.queuedCountFor('new')).toBe(1)
    h.show(COMPOSER)
    await h.pass(30_000)
    expect(h.order()).toEqual(['handoff', 'message'])
    expect(h.pane().kickoffStatus).toBe('sent')
  })

  it('types nothing into a CLI still busy after such a dialog, says so, and types once it takes input', async () => {
    const h = await switchPane({ screen: HOOKS })
    await h.pass(30_000)
    h.busy()
    h.show('Loading…')
    await h.pass(120_000)
    expect(h.typed).toEqual([])
    expect(h.pane().kickoffStatus).toBe('pending')
    expect(h.states.map((s) => s.state)).toEqual(['starting'])
    h.show(COMPOSER)
    h.settle()
    await h.pass(60_000)
    expect(h.order()).toEqual(['handoff', 'message'])
    expect(h.states.map((s) => s.state)).toEqual(['starting', 'sent'])
  })

  it('never says it went in when the CLI takes no input after such a dialog', async () => {
    const h = await switchPane({ screen: HOOKS })
    await h.pass(30_000)
    h.busy()
    h.show('Loading…')
    await h.pass(1_500_000)
    expect(h.order()).not.toContain('handoff')
    expect(h.pane().kickoffStatus).toBe('failed')
    expect(h.states.map((s) => s.state)).toEqual(['starting', 'stopped', 'failed'])
  })

  it('waits for a launch prompt for as long as the user takes', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other') })
    await h.pass(1_500_000)
    expect(h.typed).toEqual([])
    expect(h.messaging.queuedCountFor('new')).toBe(1)
    h.show(COMPOSER)
    await h.pass(60_000)
    expect(h.order()).toEqual(['handoff', 'message'])
    // 1,560 one-second steps of the fake clock: up to 4 s on a loaded machine.
  }, 30_000)

  it.each([false, 'throws'] as const)('types it again on the next screen when it did not go in (%s)', async (injects) => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const h = await switchPane({ injects })
    await h.pass(120_000)
    expect(h.kickoffs).toEqual(['waiting'])
    expect(h.messages()).toEqual([])
    h.opts.injects = true
    h.typed.length = 0
    h.show(' One more thing: press Enter to go on')
    await h.pass(1_000)
    h.show(COMPOSER)
    await h.pass(60_000)
    expect(h.order()).toEqual(['handoff', 'message'])
    expect(h.pane().kickoffStatus).toBe('sent')
  })

  it.each([false, 'throws'] as const)('given up on (%s), it goes first in the queue and the queue opens, with word of it', async (injects) => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const h = await switchPane({ injects })
    await h.pass(800_000)
    expect(h.pane().kickoffStatus).toBe('failed')
    expect(h.messages()).toHaveLength(2)
    expect(h.messages()[0]).toContain(HANDOFF)
    expect(h.messages()[1]).toContain(QUEUED)
    expect(h.states.map((s) => s.state)).toEqual(['stopped', 'failed'])
  })

  describe('read as not in, though the CLI took something in since it was typed', () => {
    const handoffs = (h: Awaited<ReturnType<typeof switchPane>>) => h.order().filter((kind) => kind === 'handoff').length

    it.each([
      ['a turn begun after it', false, (h: Awaited<ReturnType<typeof switchPane>>) => h.paneTurnStartedAt.set('new', Date.now())],
      ['a conversation where it had none', true, (h: Awaited<ReturnType<typeof switchPane>>) => h.app.noteConversation(h.pane())],
    ] as const)('%s: not typed again, not queued, and said so', async (_what, saysNothing, takes) => {
      const h = await switchPane({ from: 'codex', to: 'claude', injects: false, saysNothing })
      await h.pass(5_000)
      const typedBy = handoffs(h)
      expect(typedBy).toBeGreaterThan(0)
      takes(h)
      await h.pass(800_000)
      expect(handoffs(h)).toBe(typedBy)
      // What waited behind it goes out; the handoff is not among it.
      expect([h.pane().kickoffStatus, h.messages().some((text) => text.includes(HANDOFF)), h.pane().handoffGivenUp]).toEqual(['unverified', false, undefined])
      expect(h.states.at(-1)).toMatchObject({ pane_id: 'new', state: 'unverified' })
      expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified']) // at the computer too, once
    })
  })

  it.each([['by itself', 'tx-1'], ['by the user', undefined]])('kept out, it holds up no other Claude pane of an account switch (asked %s), and still goes in once, first', async (_who, tx) => {
    const h = await switchPane({ from: 'codex', to: 'claude', injects: false })
    await h.pass(120_000)
    // Left behind alone, asked again and again until it is in.
    for (let i = 0; i < 5; i++) {
      expect(await h.accountSwitch(tx)).toEqual({ ready: false, reason: 'resume-unknown' })
      await h.pass(2_000)
    }
    expect([h.pane().kickoffStatus, h.messages(), h.messaging.queuedCountFor('new')]).toEqual(['pending', [], 1])
    h.opts.injects = true
    h.typed.length = 0
    h.show(' One more thing: press Enter to go on')
    await h.pass(1_000)
    h.show(COMPOSER)
    await h.pass(60_000)
    expect(h.order()).toEqual(['handoff', 'message'])
    expect(h.states.map((s) => s.state)).toEqual(['stopped', 'sent'])
    // In, it follows the others.
    expect(await h.accountSwitch(tx)).toEqual({ ready: true, sessionId: 'sess-1', resumable: true })
  })

  describe('given up on, with nothing said in the new CLI yet', () => {
    const givenUp = async () => {
      const h = await switchPane({ from: 'codex', to: 'claude', injects: false, saysNothing: true })
      await h.pass(800_000)
      expect([h.pane().kickoffStatus, h.pane().handoffGivenUp]).toEqual(['failed', true])
      return h
    }
    const waits = { ready: false, reason: 'resume-unknown' }
    const follows = { ready: true, sessionId: 'sess-1', resumable: true }

    it.each([['by itself', 'tx-1'], ['by the user', undefined]])('an account switch (asked %s) keeps asking, and takes the pane along once it can be resumed', async (_who, tx) => {
      const h = await givenUp()
      for (let i = 0; i < 5; i++) {
        expect(await h.accountSwitch(tx)).toEqual(waits)
        await h.pass(2_000)
      }
      // The CLI takes the handoff out of the queue: its turn starts, then its log is there.
      h.app.noteTurnActivity('new', { detail: 'user', text: HANDOFF })
      h.app.noteConversation(h.pane())
      expect(h.pane().handoffGivenUp).toBeUndefined()
      expect(await h.accountSwitch(tx)).toEqual(follows)
    })

    it('a conversation of its own is enough', async () => {
      const h = await givenUp()
      h.app.noteConversation(h.pane())
      expect(h.pane().handoffGivenUp).toBeUndefined()
      expect(await h.accountSwitch()).toEqual(follows)
    })

    it('so is a turn the user starts; one that leaves nothing to resume is not waited for again', async () => {
      const h = await givenUp()
      h.app.noteTurnActivity('new', { detail: 'user' }) // no words of anyone's: not a turn
      expect(await h.accountSwitch()).toEqual(waits)
      h.app.noteTurnActivity('new', { detail: 'user', text: 'never mind, look at the tests' })
      expect(h.pane().handoffGivenUp).toBeUndefined()
      expect(await h.accountSwitch()).toEqual({ ready: false, reason: 'not-resumable' })
    })

    it('a rebuilt pane, and one switched to a CLI again, start without the mark', async () => {
      const rebuilt = await givenUp()
      void rebuilt.rebuild()
      await rebuilt.pass(1_000)
      expect([rebuilt.pane().id, rebuilt.pane().handoffGivenUp]).toEqual(['back', undefined])
      const again = await givenUp()
      void again.app.switchPaneCli('new', { agentKey: 'codex', kickoff: HANDOFF })
      await again.pass(1_000)
      expect([again.pane().id, again.pane().agentKey, again.pane().handoffGivenUp]).toEqual(['back', 'codex', undefined])
    })

    it('a closed pane is asked nothing', async () => {
      const h = await givenUp()
      await h.close()
      expect(await h.app.judgeQuotaPaneReadiness('new', { needsResume: true })).toEqual({ ready: false, reason: 'refused' })
    })

    it('a pane without that mark that cannot be resumed is left behind as before', async () => {
      const h = await switchPane({ from: 'codex', to: 'claude', saysNothing: true })
      await h.pass(60_000)
      expect(await h.accountSwitch()).toEqual({ ready: false, reason: 'not-resumable' })
    })

    it('both events that show a conversation take the mark off', () => {
      expect(appSource.split('sessionOnDisk = true').length - 1).toBe(1)
      for (const from of ['if (pinsSessionAtLaunch(ev.vendor) && ev.session_id) {', "backend.on('session.detected'"]) {
        const at = appSource.indexOf(from)
        expect(at).toBeGreaterThan(-1)
        expect(appSource.slice(at, at + 2_200)).toContain('noteConversation(pane)')
      }
    })
  })

  it('is waited for while it is being typed, on a prompt of the user\'s, and by any other CLI', async () => {
    const typing = await switchPane({ from: 'codex', to: 'claude', status: 'running' })
    await typing.pass(2_000)
    expect(await typing.accountSwitch()).toEqual({ ready: false, reason: 'busy' })
    const asked = await switchPane({ from: 'codex', to: 'claude', injects: false })
    await asked.pass(120_000)
    asked.ask(THEME)
    expect(await asked.accountSwitch()).toEqual({ ready: false, reason: 'permission-pending' })
    const other = await switchPane({ injects: false })
    await other.pass(120_000)
    expect(await other.accountSwitch()).toEqual({ ready: false, reason: 'busy' })
  })

  it('sends five queued messages one by one, in order, each once', async () => {
    const queued = ['first', 'second', 'third', 'fourth', 'fifth'].map((n) => `the ${n} thing to look at`)
    const h = await switchPane({ screen: codexTrust('/Users/alex/other'), queued })
    await h.pass(90_000)
    expect(h.messaging.queuedCountFor('new')).toBe(5)
    h.show(COMPOSER)
    await h.pass(120_000)
    expect(h.order()).toEqual(['handoff', ...queued.map(() => 'message')])
    expect(h.messages().map((text) => queued.find((q) => text.includes(q)))).toEqual(queued)
  })

  it("leaves a role pane's to role injection", async () => {
    const h = await switchPane({ roleKey: 'reviewer' })
    await h.pass(60_000)
    expect(h.kickoffs).toEqual(['with-role'])
    expect(h.order()).toEqual(['role', 'handoff', 'message']) // once, and not before the role
    expect(h.spawnPane.mock.calls[0][0].kickoffPrompt).toBe(HANDOFF)
  })
})

describe('a switch that gets stuck is told within a minute', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(Date.UTC(2026, 11, 26))
  })
  afterEach(() => {
    _resetMessagingForTest()
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it.each([
    ["a trust dialog for another folder", codexTrust('/Users/alex/other'), 'awaiting', 'Trust this folder?'],
    ['a dialog that takes only Enter or Esc', HOOKS, 'idle', 'Hooks need review'],
    ['a menu', THEME, 'awaiting', 'Pick a theme'],
  ])('%s: told with its text, to be answered at the computer', async (_name, screen, status, text) => {
    const h = await switchPane({ screen, status })
    await h.pass(60_000)
    expect(h.states).toHaveLength(1)
    expect(h.states[0]).toMatchObject({ pane_id: 'new', state: 'stopped' })
    expect(h.states[0]).not.toHaveProperty('menu')
    expect(h.states[0].screen).toContain(text)
    // Once per prompt, not once a second.
    await h.pass(120_000)
    expect(h.states).toHaveLength(1)
  })

  // Made up, and put together here: no address or code stands in this file.
  const URL = ['https', '://', 'login.example.test', '/activate'].join('')
  const CODE = ['WXYZ', '2345'].join('-')
  const SIGN_IN = [' Welcome', '', ' Finish in your browser:', ` ${URL}`, '', ` ${CODE}`, '', ' Press enter to continue or esc to cancel'].join('\n')

  it.each([
    ['a sign-in', SIGN_IN, 'awaiting'],
    ['a sign-in no badge tells of', SIGN_IN, 'idle'],
    ['a menu of ways to sign in', ' Select login method:\n\n › 1. Account\n   2. Other\n\n Press enter to confirm or esc to go back', 'awaiting'],
    ['a menu that costs money', PAID_MENU, 'awaiting'],
  ])('%s: told in time, its text and buttons kept back', async (_name, screen, status) => {
    const h = await switchPane({ screen, status })
    await h.pass(60_000)
    expect(h.states).toEqual([expect.objectContaining({ pane_id: 'new', state: 'stopped', screen: '', withheld: true })])
    // The flow's next step is no news, and no text either.
    h.show(screen.replace('Welcome', 'Still waiting'))
    await h.pass(120_000)
    expect(h.states).toHaveLength(1)
    expect(JSON.stringify(h.states)).not.toContain(CODE)
    // Nor does the pane's status, which the chat cards, the phone and other agents read.
    const reply = h.status()
    expect(reply).toMatchObject({ buffer: '', signInOnScreen: true })
    expect(Object.keys(reply).filter((key) => key.startsWith('awaitingPrompt') || key === 'awaitingOptions')).toEqual([])
  })

  // Codex's approval box, and one drawn around a sign-in.
  const approval = (...asked: string[]): string => [' Would you like to run the following command?', '', ...asked, '',
    ' › 1. Yes, proceed', '   2. No, and tell Codex what to do differently', '', ' Press enter to confirm or esc to cancel'].join('\n')

  it('an approval of a command that names an address goes to the chat with its text', async () => {
    const screen = approval(` $ curl ${URL}?token=1`)
    const h = await switchPane({ screen, status: 'awaiting' })
    h.ask(screen, 'permission')
    await h.pass(60_000)
    expect(h.states).toEqual([expect.objectContaining({ state: 'stopped', withheld: false, approval: expect.stringContaining(URL) })])
    expect(h.states[0].screen).toContain(URL)
    expect(h.status().awaitingPrompt).toContain(URL)
    expect(h.status().awaitingOptions).toHaveLength(2)
    expect(h.status().signInOnScreen).toBeUndefined()
  })

  it.each([
    ['an approval box around a sign-in', approval(` Allow this device? Open ${URL}`, ` ${CODE}`)],
    ['a menu that is no approval box of this CLI', ['', ` Finish at ${URL}`, '', ' › 1. Yes, done', '   2. Cancel'].join('\n')],
    ['a sign-in with a row to allow', [' Sign in', ` ${URL}`, ` ${CODE}`, '', ' › 1. Allow', '   2. Cancel'].join('\n')],
  ])('%s is kept back all the same', async (_name, screen) => {
    const h = await switchPane({ screen, status: 'awaiting' })
    h.ask(screen, 'permission')
    await h.pass(60_000)
    expect(h.states).toEqual([expect.objectContaining({ state: 'stopped', screen: '', withheld: true })])
    expect(h.status().signInOnScreen).toBe(true)
    expect(h.status().awaitingOptions).toBeUndefined()
  })

  it('a pane that is not being switched keeps its status as it was', async () => {
    const h = await switchPane({ screen: SIGN_IN, status: 'awaiting' })
    h.settleSwitch()
    expect(h.status().signInOnScreen).toBeUndefined()
    expect(h.status().awaitingPrompt).toContain(CODE)
  })

  // Claude Code's account dialog as it draws it: three rows, no numbers.
  const ACCOUNT = ['  This session belongs to another account', '', '  Started as    another account', '  Logged in as  someone@example.com', '',
    '  ❯ Exit Claude Code', '    Change login', '    Copy to someone@example.com and continue', '', '  Enter to confirm · Esc to exit'].join('\n')
  const ACCOUNT_ROWS = ['Exit Claude Code', 'Change login', 'Copy to someone@example.com and continue']
  const ACCOUNT_CONFIRM = ['  Copy this session to someone@example.com?', '',
    '  Continuing this conversation in a new account shares its history, including the files that Claude read, with that account.', '',
    '    Continue', '  ❯ Go Back', '', '  Enter to confirm · Esc to cancel'].join('\n')

  it.each([
    ['by itself', '', ACCOUNT, ACCOUNT_ROWS],
    ['under a talk that names a login, a code and a plan', ' The login page asks for a code.\n /usage-credits to finish what you started.\n', ACCOUNT, ACCOUNT_ROWS],
    ['its second step', ' OK\n', ACCOUNT_CONFIRM, ['Continue', 'Go Back']],
    ['of a login that is all digits', '', ACCOUNT.replaceAll('someone@', '123456789@'), ACCOUNT_ROWS.map((row) => row.replace('someone@', '123456789@'))],
  ])("Claude's account dialog keeps its text and its rows: %s", async (_name, above, dialog, rows) => {
    const h = await switchPane({ from: 'codex', to: 'claude', screen: above + dialog, status: 'awaiting', realDialogs: true })
    await h.pass(60_000)
    expect(h.states).toEqual([expect.objectContaining({ state: 'stopped', withheld: false })])
    expect(h.states[0].screen).toBe(awaitingPromptText(dialog))
    expect(h.states[0].approval).toBe(h.states[0].screen)
    for (const withCommand of [false, true]) {
      const reply = h.status('new', withCommand)
      expect(reply.signInOnScreen).toBeUndefined()
      expect(reply.awaitingOptions).toEqual(rows)
      expect(reply.awaitingPrompt).toContain(awaitingPromptText(dialog))
    }
  })

  it.each(['', 'reviewer'])('an account dialog Navide still answers itself is told as a slow start, and with its rows once it gave up (role: %j)', async (roleKey) => {
    const h = await switchPane({ from: 'codex', to: 'claude', screen: ACCOUNT, status: 'running', realDialogs: true, roleKey })
    h.panes.value.find((p) => p.id === 'new')!.accountMismatch = { startedAs: 'another account', loggedInAs: 'someone@example.com', since: Date.now() }
    await h.pass(60_000)
    expect(h.states).toEqual([expect.objectContaining({ state: 'starting', screen: '' })])
    await h.pass(110_000)
    expect(h.states).toHaveLength(1)
    await h.pass(10_000) // three minutes: it is the user's now
    h.ref('new').displayStatus = 'awaiting'
    await h.pass(20_000)
    expect(h.states).toHaveLength(2)
    expect(h.states[1]).toMatchObject({ state: 'stopped', withheld: false, screen: awaitingPromptText(ACCOUNT) })
  })

  it.each([[` ${URL}\n`, ''], [` ${CODE}\n`, ''], [' Enter the code below:\n', ''], [' Password: zebra\n', ''], ['', `\n  ${CODE}`]])('a sign-in right above the account dialog, or under it, keeps it back: %#', async (above, below) => {
    const h = await switchPane({ from: 'codex', to: 'claude', screen: above + ACCOUNT + below, status: 'awaiting' })
    await h.pass(60_000)
    expect(h.states).toEqual([expect.objectContaining({ screen: '', withheld: true })])
    expect(h.status()).toMatchObject({ buffer: '', signInOnScreen: true })
  })

  it('one further up is in no part of what the account dialog is told with', async () => {
    const above = ['─'.repeat(80), ` Finish at ${URL}`, ` ${CODE}`, ...Array.from({ length: 12 }, (_, i) => ` line ${i}`), ''].join('\n')
    const h = await switchPane({ from: 'codex', to: 'claude', screen: above + ACCOUNT, status: 'awaiting' })
    await h.pass(60_000)
    expect(h.status().awaitingOptions).toEqual(ACCOUNT_ROWS)
    expect(JSON.stringify([h.status('new', true), h.states])).not.toContain(CODE)
    expect(JSON.stringify([h.status('new', true), h.states])).not.toContain(URL)
  })

  it('the notice and the status tell the folder question by the same text', async () => {
    const screen = [' line one', ' line two', '', ' Accessing workspace:', '', ' /Users/alex/other', '', ' Quick safety check: Is this a project you created or one you trust?', '',
      ' ❯ 1. Yes, I trust this folder', '   2. No, exit', '', ' Enter to confirm · Esc to cancel'].join('\n')
    const h = await switchPane({ from: 'codex', to: 'claude', screen, status: 'awaiting' })
    await h.pass(60_000)
    expect(h.states[0].screen).toBe(h.status('new', true).awaitingPrompt) // else the same question is told twice
    expect(h.states[0].screen).not.toContain('line one')
  })

  it('a sign-in that scrolled by above a trust dialog does not keep the dialog back', async () => {
    const above = [' Signed in.', ...Array.from({ length: 14 }, (_, i) => ` line ${i}`), ''].join('\n')
    const h = await switchPane({ screen: above + codexTrust('/Users/alex/other'), status: 'awaiting' })
    await h.pass(60_000)
    expect(h.states[0]).toMatchObject({ state: 'stopped', withheld: false })
    expect(h.states[0].screen).toContain('Trust this folder?')
  })

  it('a trust dialog is told whatever its folder is called', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/code/login'), status: 'awaiting' })
    await h.pass(60_000)
    expect(h.states[0]).toMatchObject({ state: 'stopped', withheld: false })
    expect(h.states[0].screen).toContain('/Users/alex/code/login')
    expect(h.status().signInOnScreen).toBeUndefined()
  })

  it('a sign-in further up than the trust dialog is in no part of the status', async () => {
    const above = [` Finish at ${URL}`, ` ${CODE}`, ...Array.from({ length: 14 }, (_, i) => ` line ${i}`), ''].join('\n')
    const h = await switchPane({ screen: above + codexTrust('/Users/alex/other'), status: 'awaiting' })
    await h.pass(60_000)
    const reply = h.status('new', true)
    expect(JSON.stringify([reply, h.states])).not.toContain(CODE)
    expect(JSON.stringify([reply, h.states])).not.toContain(URL)
    // The dialog itself is still told, and its box counts as cut off.
    expect(reply.awaitingPrompt).toContain('Trust this folder?')
    expect(reply.awaitingOptions.length).toBeGreaterThan(0)
    expect(reply).toMatchObject({ awaitingCommandCut: true })
    expect(reply.awaitingCommand).toBeUndefined()
  })

  it('nor in the prompt a card shows from the start of its box', async () => {
    const screen = ['─'.repeat(80), ` Finish at ${URL}`, ` ${CODE}`, ...Array.from({ length: 12 }, (_, i) => ` line ${i}`),
      ' Accessing workspace:', ' /Users/alex/other', ' Quick safety check: Is this a project you created or one you trust?',
      ' ❯ 1. Yes, I trust this folder', '   2. No, exit', ' Enter to confirm · Esc to cancel'].join('\n')
    expect(awaitingPromptDisplay('claude', screen)).toContain(CODE)
    const h = await switchPane({ from: 'codex', to: 'claude', screen, status: 'awaiting' })
    await h.pass(60_000)
    const reply = h.status()
    expect(reply.awaitingPrompt).toContain('Accessing workspace')
    expect(reply.awaitingPromptDisplay).toContain('Accessing workspace') // read from its title on, without what is above
    expect(JSON.stringify([reply, h.states])).not.toContain(CODE)
  })

  it.each([
    ['a sign-in', [` Finish at ${URL}`, ` ${CODE}`]],
    ['an address alone', [` ${URL}`]],
    ['a code alone', [` ${CODE}`]],
    ['digits alone', [` ${['482', '913'].join('')}`]],
  ])('%s right above an approval box is kept back with it', async (_name, above) => {
    const screen = [...above, '', approval(' $ ls')].join('\n')
    const h = await switchPane({ screen, status: 'awaiting' })
    h.ask(screen, 'permission')
    await h.pass(60_000)
    expect(h.states).toEqual([expect.objectContaining({ screen: '', withheld: true })])
    for (const line of above) expect(JSON.stringify(h.status('new', true))).not.toContain(line.trim())
    expect(h.status().signInOnScreen).toBe(true)
  })

  it('says of a menu about paying whether an agent could tell its paid row, for a pane no switch opened too', async () => {
    const rows = (question: string, ...options: string[]): string =>
      [` ${question}`, '', ...options.map((row, i) => ` ${i ? ' ' : '›'} ${i + 1}. ${row}`), '', ' Press enter to confirm or esc to go back'].join('\n')
    for (const [screen, paid, unknown] of [
      [rows('What now?', 'Buy more credits', 'Wait'), true, undefined],
      [rows('What now?', 'Buy more credits', 'Pro, $20 a month'), true, true],
      [rows('Choose your plan', 'Pro', 'Max'), undefined, true],
      [rows('Pick a colour', 'Dark', 'Light'), undefined, undefined],
    ] as const) {
      const h = await switchPane({ screen, status: 'awaiting' })
      h.settleSwitch()
      const status = h.status('new', true)
      expect(status.awaitingOptions, screen).toHaveLength(2)
      expect([status.awaitingPaid, status.awaitingPaidUnknown], screen).toEqual([paid, unknown])
    }
  })

  it("says so of a box of Claude's with lower-case keys that no hook told of, wherever on screen a price stands", async () => {
    const LIST = '↑/↓ to navigate · enter to select · esc to cancel'
    const box = (above: string, keys: string): string => `${above}\n\n Go on?\n ❯ 1. Yes\n   2. No\n\n ${keys}`
    const CAPITALS = 'Esc to cancel · Tab to amend'
    for (const [screen, hook, unknown] of [
      [box('The plan costs $20 a month.', LIST), false, true],
      [box('The plan costs $20 a month.', 'tab to amend · esc to cancel'), false, true],
      [box('The plan costs $20 a month.', LIST), true, undefined],
      [box('The plan costs $20 a month.', 'tab to amend · esc to cancel'), true, undefined],
      [box('The plan is ready.', LIST), false, undefined],
      [box('The plan is ready.', 'tab to amend · esc to cancel'), false, undefined],
      [box('The plan costs $20 a month.', CAPITALS), false, undefined],
    ] as const) {
      const h = await switchPane({ from: 'codex', to: 'claude', screen, status: 'awaiting' })
      h.settleSwitch()
      if (hook) h.hookHolds()
      expect(h.status('new', true).awaitingPaidUnknown, `${screen} hook ${hook}`).toBe(unknown)
    }
  })

  it('a menu whose box Guard would not get whole is answered at the computer', async () => {
    const h = await switchPane({ screen: THEME, status: 'awaiting' })
    await h.pass(60_000)
    expect(h.status('new', true)).toMatchObject({ awaitingOptions: expect.any(Array) })
    // The sign-in is above what the visible screen shows, and within what the command is read from.
    h.scrolledAbove([` Finish at ${URL}`, ` ${CODE}`, ''].join('\n'))
    const reply = h.status('new', true)
    expect(reply).toMatchObject({ signInOnScreen: true, buffer: '' })
    expect(Object.keys(reply).filter((key) => key.startsWith('awaitingPrompt') || key.startsWith('awaitingCommand') || key === 'awaitingOptions')).toEqual([])
  })

  it('an approval keeps its text when only the opening stands above it', async () => {
    const screen = [' Codex 0.172.0', ' ~/code/app', '', approval(` $ curl ${URL}`)].join('\n')
    const h = await switchPane({ screen, status: 'awaiting' })
    h.ask(screen, 'permission')
    await h.pass(60_000)
    expect(h.states).toEqual([expect.objectContaining({ state: 'stopped', withheld: false, approval: expect.stringContaining(URL) })])
    expect(h.status('new', true).awaitingCommand).toContain(URL)
  })

  it('says nothing when the handoff went in, and how it ended when that took longer', async () => {
    const quick = await switchPane()
    await quick.pass(90_000)
    expect(quick.states).toEqual([])
    const slow = await switchPane({ screen: codexTrust('/Users/alex/other') })
    await slow.pass(20_000)
    slow.show(COMPOSER)
    await slow.pass(60_000)
    expect(slow.states.map((s) => s.state)).toEqual(['sent'])
  })
})

describe('the handoff of a pane with a role', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(Date.UTC(2026, 11, 26))
  })
  afterEach(() => {
    _resetMessagingForTest()
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it('goes in after the role prompt, then the queue', async () => {
    const h = await switchPane({ roleKey: 'reviewer' })
    await h.pass(60_000)
    expect(h.order()).toEqual(['role', 'handoff', 'message'])
    expect(h.states).toEqual([expect.objectContaining({ pane_id: 'new', state: 'sent' })])
    expect(h.holdsSwitch('new')).toBe(false)
  })

  it('says within a minute that a prompt keeps it out, and goes in once that is answered', async () => {
    const h = await switchPane({ roleKey: 'reviewer', screen: HOOKS, status: 'awaiting' })
    await h.pass(60_000)
    expect(h.typed).toEqual([])
    expect(h.states).toEqual([expect.objectContaining({ pane_id: 'new', state: 'stopped' })])
    h.show(COMPOSER)
    h.settle()
    await h.pass(60_000)
    expect(h.order()).toEqual(['role', 'handoff', 'message'])
    expect(h.states.at(-1)).toMatchObject({ pane_id: 'new', state: 'sent' })
  })

  it('says within a minute that it is not in yet, with no prompt on screen, and once more when it is', async () => {
    const h = await switchPane({ roleKey: 'reviewer', roleTakesMs: 100_000 }) // a busy computer
    await h.pass(60_000)
    expect(h.states).toEqual([expect.objectContaining({ pane_id: 'new', state: 'starting', screen: '' })])
    await h.pass(90_000)
    expect(h.states.map((s) => s.state)).toEqual(['starting', 'sent'])
    expect(h.order()).toEqual(['role', 'handoff', 'message'])
  })

  it.each(['', 'reviewer'])('says so within a minute though the screen never holds still (role: "%s")', async (roleKey) => {
    const h = await switchPane({ roleKey, screen: THEME, status: 'awaiting' })
    for (let second = 0; second < 60; second++) {
      h.show(`${THEME}\n ${second}`)
      await h.pass(1_000)
    }
    expect(h.states[0]).toMatchObject({ pane_id: 'new', state: 'stopped' })
  })

  it('one that never took goes first in the queue, and the chats hear of it', async () => {
    const h = await switchPane({ roleKey: 'reviewer', injects: false })
    await h.pass(180_000)
    expect(h.states.at(-1)).toMatchObject({ pane_id: 'new', state: 'failed' })
    expect(h.messages()).toHaveLength(2)
    expect(h.messages()[0]).toContain(HANDOFF)
    expect(h.messages()[1]).toContain(QUEUED)
  })

  describe('read as not in', () => {
    /** Until the handoff is typed (and read as not in). */
    const typedIn = async (h: Awaited<ReturnType<typeof switchPane>>) => {
      expect(h.order()).not.toContain('handoff')
      for (let second = 0; second < 120 && !h.order().includes('handoff'); second++) await h.pass(1_000)
      expect(h.order()).toContain('handoff')
      await h.pass(1_000)
    }
    const queuedAgain = (h: Awaited<ReturnType<typeof switchPane>>) => h.messages().some((text) => text.includes(HANDOFF))

    it('a turn begun after it, the role\'s turn over before it was typed: not queued again, and said so', async () => {
      const h = await switchPane({ roleKey: 'reviewer', injects: false })
      for (let second = 0; second < 120 && !h.order().includes('role'); second++) await h.pass(1_000)
      expect(h.order()).not.toContain('handoff')
      await h.pass(1_000)
      h.paneTurnStartedAt.set('new', Date.now())
      h.paneTurnCompleteAt.set('new', Date.now()) // the role prompt's turn
      await typedIn(h)
      h.paneTurnStartedAt.set('new', Date.now())
      await h.pass(180_000)
      expect([h.pane().kickoffStatus, queuedAgain(h)]).toEqual(['unverified', false])
      expect(h.states.at(-1)).toMatchObject({ pane_id: 'new', state: 'unverified' })
      expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified']) // at the computer too, once
    })

    // Typed anyway, in the role's turn: nothing was heard of it in 30 s, or it was still writing.
    it.each([
      ['no-activity', 'heard of only after the handoff was typed'],
      ['timeout', 'begun before the handoff was typed'],
    ] as const)('the role\'s own turn (%s: %s) is not the handoff taken in: it is queued, first', async (roleSettles, _heard) => {
      const h = await switchPane({ roleKey: 'reviewer', injects: false, roleSettles })
      if (roleSettles === 'timeout') h.paneTurnStartedAt.set('new', Date.now())
      await typedIn(h)
      if (roleSettles === 'no-activity') h.paneTurnStartedAt.set('new', Date.now())
      h.app.noteTurnActivity('new', { detail: 'user', text: 'ROLE PROMPT' })
      await h.pass(180_000)
      expect(h.states.at(-1)).toMatchObject({ pane_id: 'new', state: 'failed' })
      expect([h.pane().kickoffStatus, queuedAgain(h)]).toEqual(['failed', true])
      expect(h.toasts).toEqual([])
    })

    // The pane took over the old CLI's turn end with its id (seedTurnClocks).
    it('the old CLI\'s turn end, kept for the pane, is not the role\'s turn over: it is queued, first', async () => {
      const h = await switchPane({ roleKey: 'reviewer', injects: false, roleSettles: 'no-activity' })
      h.paneTurnCompleteAt.set('new', h.app.openSwitches.get('new')!.at - 60_000)
      await typedIn(h)
      h.paneTurnStartedAt.set('new', Date.now()) // the role's turn, heard of late
      await h.pass(180_000)
      expect([h.pane().kickoffStatus, queuedAgain(h)]).toEqual(['failed', true])
      expect(h.toasts).toEqual([])
    })

    // It ended a turn after the switch began, before it was closed.
    it('the old CLI\'s turn end since the switch began is not the role\'s turn over either', async () => {
      const h = await switchPane({ roleKey: 'reviewer', injects: false, roleSettles: 'no-activity' })
      expect(h.order()).not.toContain('role')
      h.paneTurnCompleteAt.set('new', h.app.openSwitches.get('new')!.at)
      await typedIn(h)
      h.paneTurnStartedAt.set('new', Date.now())
      await h.pass(180_000)
      expect([h.pane().kickoffStatus, queuedAgain(h)]).toEqual(['failed', true])
      expect(h.toasts).toEqual([])
    })

    it('the turn after the role\'s, that one over since the handoff was typed: not queued again', async () => {
      const h = await switchPane({ roleKey: 'reviewer', injects: false, roleSettles: 'timeout' })
      h.paneTurnStartedAt.set('new', Date.now())
      await typedIn(h)
      h.paneTurnCompleteAt.set('new', Date.now()) // the role's turn ends
      await h.pass(1_000)
      h.paneTurnStartedAt.set('new', Date.now()) // and the next begins
      await h.pass(180_000)
      expect([h.pane().kickoffStatus, queuedAgain(h)]).toEqual(['unverified', false])
      expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified'])
    })
  })
})

describe('to a CLI that runs as an ACP pane (Gemini), after the one it was switched to took the handoff', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(Date.UTC(2026, 11, 26))
  })
  afterEach(() => {
    _resetMessagingForTest()
    vi.restoreAllMocks()
    vi.useRealTimers()
  })
  const toGemini = (opts: Parameters<typeof switchPane>[0] = {}) => switchPane({ from: 'codex', to: 'gemini', toAcp: [], noSpec: 'gemini', ...opts })
  const handoffs = (h: { prompts: string[] }) => h.prompts.filter((p) => p.includes(HANDOFF))

  it('opens a new ACP conversation and sends the handoff once, ahead of what waited', async () => {
    const h = await toGemini({ queued: ['one'] })
    await h.pass(30_000)
    expect(await h.result).toBeUndefined()
    expect(h.spawnPane.mock.calls[0][0]).toMatchObject({ agentKey: 'gemini', display: 'acp', acpSessionId: '', isResume: false, handedOver: true })
    expect(h.prompts.map((p) => (p.includes(HANDOFF) ? 'handoff' : 'message'))).toEqual(['handoff', 'message'])
    expect(h.typed.filter(([kind]) => kind !== 'message')).toEqual([]) // nothing is typed at it
    expect([h.kickoffs, h.pane().kickoffStatus, h.holdsSwitch('new')]).toEqual([['sent'], 'sent', false])
    expect(h.unspawned).toEqual(['new']) // no terminal record of it
  })

  it('with a role: its prompt, then the handoff, in one message', async () => {
    const h = await toGemini({ roleKey: 'reviewer' })
    await h.pass(60_000)
    expect(handoffs(h)).toHaveLength(1)
    expect(h.prompts[0].indexOf('ROLE PROMPT')).toBeGreaterThan(-1)
    expect(h.prompts[0].indexOf('ROLE PROMPT')).toBeLessThan(h.prompts[0].indexOf(HANDOFF))
    expect(h.prompts.filter((p) => p.includes('ROLE PROMPT'))).toHaveLength(1)
  })

  it('goes in ahead of what the user says from a chat meanwhile', async () => {
    const h = await toGemini({ acpHold: 'starting', queued: ['one'] })
    await h.pass(5_000)
    h.fromChat('two')
    await h.pass(5_000)
    h.acpReady()
    await h.pass(60_000)
    expect(h.prompts.map((p) => [HANDOFF, 'one', 'two'].findIndex((t) => p.includes(t)))).toEqual([0, 2, 1])
  })

  it('that may have been taken is not sent again, and the user hears so', async () => {
    const h = await toGemini({ toAcp: ['unsure'] })
    await h.pass(300_000)
    expect(handoffs(h)).toHaveLength(1)
    expect(h.kickoffs).toEqual(['unverified'])
    expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified'])
  })

  it('that was refused is sent again until it is taken, once', async () => {
    const h = await toGemini({ toAcp: ['refused', 'refused'] })
    await h.pass(300_000)
    expect(handoffs(h)).toHaveLength(3) // two were turned down
    expect(h.kickoffs).toEqual(['sent'])
    expect(h.inQueue()).toEqual([])
  })

  it.each(['ends', 'is refused its folder'])('%s before it took the handoff: the old CLI is back, without it', async (how) => {
    const h = await toGemini({ acpHold: how === 'ends' ? 'starting' : 'folder-ask', queued: ['one'] })
    await h.pass(5_000)
    if (how === 'ends') h.exit()
    else h.acpDeclined()
    await h.pass(60_000)
    expect(h.spawnPane.mock.calls[1][0]).toMatchObject({ agentKey: 'codex', resumeSessionId: 'sess-old' })
    expect(h.spawnPane.mock.calls[1][0].display).toBeUndefined()
    h.acpReady()
    await h.pass(60_000)
    expect(handoffs(h)).toEqual([])
    expect(h.messages()).toHaveLength(1) // what waited, and not the handoff
    expect(h.messages()[0]).toContain('one')
  })

  it('asked back while it still starts: the handoff is withdrawn', async () => {
    const h = await toGemini({ acpHold: 'folder-ask' })
    await h.pass(5_000)
    const back = h.setCli({ paneId: 'new', agentKey: 'codex', back: true })
    await h.pass(30_000)
    expect(await back).toMatchObject({ ok: true, resumed: true })
    h.acpReady()
    await h.pass(60_000)
    expect([handoffs(h), h.messages().filter((text) => text.includes(HANDOFF)), h.inQueue()]).toEqual([[], [], []])
  })

  it('asked back, the old CLI does not start, and it is in the pane again: it gets the handoff once', async () => {
    const h = await toGemini({ acpHold: 'folder-ask', oldFails: true })
    await h.pass(5_000)
    const back = h.setCli({ paneId: 'new', agentKey: 'codex', back: true })
    await h.pass(30_000)
    expect(await back).toMatchObject({ ok: false, restored: false, handoffQueued: true })
    expect(handoffs(h)).toEqual([])
    h.acpReady()
    await h.pass(60_000)
    expect(h.spawnPane.mock.calls[2][0]).toMatchObject({ agentKey: 'gemini', display: 'acp' })
    expect(handoffs(h)).toHaveLength(1)
  })

  it('the same with a role: its prompt goes first, and no session marker is added', async () => {
    const h = await toGemini({ acpHold: 'folder-ask', oldFails: true, roleKey: 'reviewer' })
    await h.pass(5_000)
    const back = h.setCli({ paneId: 'new', agentKey: 'codex', back: true })
    await h.pass(30_000)
    expect(await back).toMatchObject({ ok: false, handoffQueued: true })
    h.acpReady()
    await h.pass(60_000)
    expect(handoffs(h)).toHaveLength(1)
    const [sent] = handoffs(h)
    expect(sent.indexOf('ROLE PROMPT')).toBeGreaterThan(-1)
    expect(sent.indexOf('ROLE PROMPT')).toBeLessThan(sent.indexOf(HANDOFF))
    expect(sent).not.toContain('agent-team-session')
  })

  it('after a restart while a refused handoff waits to go in again, it goes in again, and is not called unsure', async () => {
    const h = await toGemini({ toAcp: ['refused'] })
    for (let tick = 0; tick < 600 && h.prompts.length === 0; tick++) await h.pass(100)
    expect(handoffs(h)).toHaveLength(1) // turned down
    await h.pass(600) // seen as refused, before it is sent again
    h.restart(COMPOSER)
    await h.pass(120_000)
    expect(handoffs(h)).toHaveLength(2)
    expect(h.toasts).toEqual([])
  })

  it('after a restart with the handoff still waiting, it goes in once', async () => {
    const h = await toGemini({ acpHold: 'starting' })
    await h.pass(5_000)
    h.restart(COMPOSER)
    h.acpReady()
    await h.pass(120_000)
    expect(handoffs(h)).toHaveLength(1)
  })

  it('only when the backend says so: no other pane can ask for it', async () => {
    const h = await switchPane({ from: 'codex', to: 'claude', noSpec: 'gemini' })
    await h.pass(60_000)
    expect(await h.setCli({ paneId: 'new', agentKey: 'gemini', kickoff: HANDOFF })).toMatchObject({ ok: false, error_code: 'unknown-cli' })
    expect(await h.setCli({ paneId: 'new', agentKey: 'mcode-x', kickoff: HANDOFF, acp: true })).toMatchObject({ ok: false, error_code: 'unknown-cli' })
  })
})

describe('a CLI whose turns nothing tells (TURN_START_SIGNAL)', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(Date.UTC(2026, 11, 26))
  })
  afterEach(() => {
    _resetMessagingForTest()
    vi.restoreAllMocks()
    vi.useRealTimers()
  })
  const handoffs = (h: Awaited<ReturnType<typeof switchPane>>) => h.order().filter((what) => what === 'handoff').length
  const queuedAgain = (h: Awaited<ReturnType<typeof switchPane>>) => h.messages().some((text) => text.includes(HANDOFF))

  it('one whose turns are told gets an unseen handoff a second time, as before', async () => {
    const h = await switchPane({ to: 'codex', injects: 'unseen' })
    await h.pass(180_000)
    expect(handoffs(h)).toBeGreaterThan(1)
  })

  it.each(['mcode', 'devin', 'kiro'])('%s: once its Enter went out it is not typed or queued again, and said so', async (to) => {
    const h = await switchPane({ to, injects: 'unseen' })
    await h.pass(180_000)
    expect(handoffs(h)).toBe(1)
    expect([h.pane().kickoffStatus, queuedAgain(h)]).toEqual(['unverified', false])
    expect(h.states.at(-1)).toMatchObject({ pane_id: 'new', state: 'unverified' })
    expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified'])
  })

  describe('said once, by the dialog or the window, never by both and never by neither', () => {
    it('mcode: the dialog that asked for the switch and hears "not sure" says it itself, not the window as well', async () => {
      // Told before the answer is due: here the wait for it is longer than it takes.
      const h = await switchPane({ to: 'mcode', injects: 'unseen', cliDialog: 'asked', answerMs: 60_000 })
      await h.pass(180_000)
      expect(h.kickoffs).toEqual(['unverified'])
      expect(h.toasts).toEqual([])
    })

    it('mcode: the dialog stays open on "not sure", and another switch of the pane is not sure later: the window says that one', async () => {
      const h = await switchPane({ to: 'mcode', injects: 'unseen', cliDialog: 'asked', answerMs: 60_000 })
      await h.pass(180_000)
      expect([h.kickoffs, h.toasts]).toEqual([['unverified'], []]) // the dialog said it
      // An AI tool, a chat or a way back by itself, begun after that answer.
      await h.app.tellHandoffUnverifiedOnce(h.pane(), Date.now())
      expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified'])
      // The dialog's own switch is still its own to say.
      await h.app.tellHandoffUnverifiedOnce(h.pane(), h.startedAt)
      expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified'])
    })

    it('mcode: the dialog was told "waiting" before it was known: the window says it later', async () => {
      const h = await switchPane({ to: 'mcode', injects: 'unseen', cliDialog: 'asked', screen: codexTrust('/Users/alex/other') })
      await h.pass(90_000)
      expect(h.kickoffs).toEqual(['waiting'])
      h.show(COMPOSER)
      await h.pass(180_000)
      expect(h.pane().kickoffStatus).toBe('unverified')
      expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified'])
    })

    it('mcode: the dialog is open but something else asked for the switch: the window says it', async () => {
      const h = await switchPane({ to: 'mcode', injects: 'unseen', cliDialog: 'open', answerMs: 60_000 })
      await h.pass(180_000)
      expect(h.kickoffs).toEqual(['unverified'])
      expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified'])
    })

    it('mcode: the dialog got no answer (an error or a timeout): the window says it', async () => {
      const h = await switchPane({ to: 'mcode', injects: 'unseen', cliDialog: 'failed' })
      await h.pass(180_000)
      expect(h.pane().kickoffStatus).toBe('unverified')
      expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified'])
    })
  })

  describe('a pane with a role, whose Enter went out and read as not submitted with no echo', () => {
    it('codex: it is typed again, as before', async () => {
      const h = await switchPane({ to: 'codex', roleKey: 'reviewer', injects: 'unechoed' })
      await h.pass(180_000)
      expect(handoffs(h)).toBeGreaterThan(1)
    })

    it.each(['mcode', 'devin', 'kiro'])('%s: it is not typed or queued again, and said so', async (to) => {
      const h = await switchPane({ to, roleKey: 'reviewer', injects: 'unechoed' })
      await h.pass(180_000)
      expect(handoffs(h)).toBe(1)
      expect([h.pane().kickoffStatus, queuedAgain(h)]).toEqual(['unverified', false])
      expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified'])
    })
  })

  it('codex: held in the box of a pane with a role, it is said at the computer too', async () => {
    const h = await switchPane({ to: 'codex', roleKey: 'reviewer', injects: 'held' })
    await h.pass(180_000)
    expect([handoffs(h), h.pane().kickoffStatus]).toEqual([1, 'unverified'])
    expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified'])
  })

  it('mcode: one whose Enter never went out is queued, as before', async () => {
    const h = await switchPane({ to: 'mcode', injects: false })
    await h.pass(11 * 60_000) // it waits 10 minutes for another screen first
    expect([h.pane().kickoffStatus, queuedAgain(h)]).toEqual(['failed', true])
    expect(h.toasts).toEqual([])
  })
})

describe('back to the old CLI', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(Date.UTC(2026, 11, 26))
  })
  afterEach(() => {
    _resetMessagingForTest()
    vi.restoreAllMocks()
    vi.useRealTimers()
  })
  /** The old conversation, in the new pane's place, under every id it had. */
  const resumed = {
    agentKey: 'claude', isResume: true, commandOverride: 'claude --resume sess-1', resumeSessionId: 'sess-1',
    replacePaneId: 'new', formerPaneIds: ['new', 'old'], model: 'opus',
    // Never on an API key it did not run on (the backend looks at both).
    reopenedFrom: '', reopenReason: 'cli-switch-back',
  }
  const record = { pane_id: 'back', previous_pane_id: 'new', agent: 'claude', session_id: 'sess-1', model: 'opus', succession: true }

  it('by itself, when the new CLI ends right after it started', async () => {
    const h = await switchPane({ diesAtOnce: true })
    await h.pass(30_000)
    expect(await h.result).toEqual({ failure: 'spawn-failed', restored: true })
    expect(h.spawnPane.mock.calls[1][0]).toMatchObject(resumed)
    expect(h.records.at(-1)).toMatchObject(record)
    expect(h.kickoffs).toEqual([])
    expect(h.messages()).toHaveLength(1)
    expect(h.messages()[0]).toContain(QUEUED)
  })

  // They asked for the other CLI, not for the old one again: told as a new pane of
  // theirs, its account signed out, it would open on the API key chosen for those
  // (backend: test_entries_to_an_api_key.py).
  it.each([
    ['the account it ran on', 'work', 'work'],
    ['none known', undefined, ''],
  ])('when the new CLI does not start, it is no new pane, though the user asked for the switch (%s)', async (_name, account, from) => {
    const h = await switchPane({ byUser: true, newFails: true, account })
    await h.pass(30_000)
    expect(await h.result).toMatchObject({ failure: 'spawn-failed', restored: true })
    // The new CLI is theirs, and may open on that key.
    expect(h.spawnPane.mock.calls[0][0]).toMatchObject({ agentKey: 'codex', reopenedFrom: undefined, replacePaneId: 'old' })
    expect(h.spawnPane.mock.calls[1][0]).toMatchObject({
      agentKey: 'claude', profileId: account, reopenedFrom: from, reopenReason: 'cli-switch-back', replacePaneId: 'old',
    })
  })

  describe('an ACP pane goes back as one, on the ACP session it had', () => {
    const asAcp = { display: 'acp', acpSessionId: 'acp-1', isResume: false, commandOverride: '' }

    it.each(['claude', 'gemini'])('%s: by itself, when the new CLI ends right after it started', async (from) => {
      const h = await switchPane({ from, to: 'codex', acp: 'acp-1', diesAtOnce: true })
      expect(h.spawnPane.mock.calls[0][0].display).toBeUndefined() // the new CLI is a terminal pane
      await h.pass(30_000)
      expect(await h.result).toEqual({ failure: 'spawn-failed', restored: true })
      expect(h.spawnPane.mock.calls[1][0]).toMatchObject({ ...asAcp, agentKey: from, replacePaneId: 'new', formerPaneIds: ['new', 'old'] })
      // No record is left to bring it back as a terminal pane after a restart.
      expect(h.unspawned).toEqual(['back'])
    })

    it('by itself, when it ends later without having taken the handoff', async () => {
      const h = await switchPane({ acp: 'acp-1', screen: codexTrust('/Users/alex/other') })
      await h.pass(30_000)
      h.exit()
      await h.pass(30_000)
      expect(h.spawnPane.mock.calls[1][0]).toMatchObject({ ...asAcp, agentKey: 'claude' })
      expect(h.states.at(-1)).toMatchObject({ pane_id: 'back', state: 'restored' })
    })

    it('when the user asks, though no list of terminal CLIs has it', async () => {
      const h = await switchPane({ from: 'gemini', to: 'codex', acp: 'acp-1', screen: codexTrust('/Users/alex/other'), noSpec: 'gemini' })
      await h.pass(30_000)
      expect(await h.setCli({ paneId: 'new', agentKey: 'gemini' })).toMatchObject({ ok: false, error_code: 'unknown-cli' })
      const back = h.setCli({ paneId: 'new', agentKey: 'gemini', back: true })
      await h.pass(30_000)
      expect(await back).toEqual({ ok: true, paneId: 'back', resumed: true })
      expect(h.spawnPane.mock.calls[1][0]).toMatchObject({ ...asAcp, agentKey: 'gemini' })
    })

    it('a terminal pane does not, and keeps its record', async () => {
      const h = await switchPane({ diesAtOnce: true })
      await h.pass(30_000)
      expect(h.spawnPane.mock.calls[1][0].display).toBeUndefined()
      expect(h.unspawned).toEqual([])
    })
  })

  it('by itself, when it ends later without having taken the handoff, and says so', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other') })
    await h.pass(30_000)
    expect(await h.result).toBeUndefined()
    h.exit()
    await h.pass(30_000)
    expect(h.spawnPane.mock.calls[1][0]).toMatchObject(resumed)
    expect(h.states.at(-1)).toMatchObject({ pane_id: 'back', state: 'restored' })
    expect(h.order()).toEqual(['message'])
  })

  it('when asked, off a CLI stopped on its launch prompt; an ordinary switch still waits', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other') })
    await h.pass(30_000)
    expect(await h.setCli({ paneId: 'new', agentKey: 'claude' })).toMatchObject({ ok: false, error_code: 'pane-busy' })
    expect(await h.setCli({ paneId: 'new', agentKey: 'codex', back: true })).toMatchObject({ ok: false, error_code: 'no-way-back' })
    const back = h.setCli({ paneId: 'new', agentKey: 'claude', back: true })
    await h.pass(30_000)
    expect(await back).toEqual({ ok: true, paneId: 'back', resumed: true })
    expect(h.spawnPane.mock.calls[1][0]).toMatchObject(resumed)
    expect(h.order()).toEqual(['message'])
  })

  // An ACP pane is made one here: a switch only ever starts a terminal-backed CLI.
  it.each([['a terminal pane', false], ['an ACP pane', true]])('when asked, does not lose what the user has typed into %s', async (_what, acp) => {
    const draft = 'half a line of mine'
    const h = await switchPane({ screen: codexTrust('/Users/alex/other') })
    await h.pass(30_000)
    h.opts.asks = { screen: COMPOSER, acp }
    h.show(COMPOSER + draft)
    Object.assign(h.ref('new'), { hasDraft: true, lastUserKeyAt: Date.now() })
    const back = h.setCli({ paneId: 'new', agentKey: 'claude', back: true })
    await h.pass(30_000)
    await back
    // Still in the box it was typed into, or brought along: either will do.
    const boxes = h.panes.value.map((p) => String(h.ref(p.id)?.cleanBuffer ?? ''))
    expect([...boxes, ...h.typed.map(([, text]) => text)].some((text) => text.includes(draft))).toBe(true)
  })

  it('when asked, waits for the user at the keyboard as an ordinary switch does, and goes once they are done', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other') })
    await h.pass(30_000)
    const ask = () => h.setCli({ paneId: 'new', agentKey: 'claude', back: true })
    const held = { ok: false, error_code: 'pane-busy', hold: 'typing' }
    Object.assign(h.ref('new'), { hasDraft: true, lastUserKeyAt: Date.now() - 30_000 })
    expect(await ask()).toMatchObject(held)
    // The box is empty again, the last key a moment ago.
    Object.assign(h.ref('new'), { hasDraft: false, lastUserKeyAt: Date.now() })
    expect(await ask()).toMatchObject(held)
    expect(h.spawnPane).toHaveBeenCalledTimes(1)
    await h.pass(4_000)
    const back = ask()
    await h.pass(30_000)
    expect(await back).toEqual({ ok: true, paneId: 'back', resumed: true })
  })

  it('with every message that waited, sent once and in order, and those that came meanwhile', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other'), queued: ['one', 'two'] })
    await h.pass(20_000)
    h.messaging.sendMessage('lead', 'worker', 'three')
    h.exit()
    await h.pass(60_000)
    expect(h.messages().map((m) => ['one', 'two', 'three'].find((t) => m.includes(t)))).toEqual(['one', 'two', 'three'])
  })

  it('never for a pane the user closed, however late the list lets go of it', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other') })
    await h.pass(50_000)
    void h.close(5_000)
    await h.pass(30_000)
    expect(h.spawnPane).toHaveBeenCalledTimes(1)
    expect(h.states.map((s) => s.state)).not.toContain('restored')

    const early = await switchPane({ status: 'starting' })
    await early.pass(5_000)
    void early.close(5_000)
    await early.pass(30_000)
    expect(await early.result).toEqual({ failure: 'missing-pane' })
    expect(early.spawnPane).toHaveBeenCalledTimes(1)
  })

  it.each([['muted'], ['favorite'], ['minimized']] as const)('a %s pane stays so, there and back', async (which) => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other') })
    await h.pass(20_000)
    expect([...h[which]]).toEqual(['new'])
    h.exit()
    await h.pass(20_000)
    expect([...h[which]]).toEqual(['back'])
  })

  it.each([[false, ['new']], [true, []]])('is saved as minimized unless the user opened it up during the switch (%s)', async (opensUp, saved) => {
    const h = await switchPane({ opensUp })
    await h.pass(20_000)
    expect(h.savedMinimized).toEqual(saved)
  })

  it('goes on after a restart of Navide: the handoff first, then the queue', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other') })
    await h.pass(60_000)
    h.restart(COMPOSER)
    await h.pass(60_000)
    expect(h.order()).toEqual(['handoff', 'message'])
    expect(h.typed[0][1]).toContain(HANDOFF)
    expect(h.typed[0][1]).toContain('at-pane:again')
    expect(h.states).toContainEqual(expect.objectContaining({ pane_id: 'again', state: 'waiting', came_from: 'claude' }))
    expect(Object.keys(localStorage).filter((key) => key.includes('openCliSwitch'))).toEqual([]) // settled
    expect(h.toasts).toEqual([])
  })

  it.each([[0], [7 * 3_600_000]])('restarted while the handoff was being typed (%s ms off): not typed again, and said so', async (off) => {
    const h = await switchPane({ injects: 'hangs', queued: ['one', 'two', 'three'] })
    await h.pass(20_000)
    expect(h.order()).toEqual(['handoff'])
    vi.setSystemTime(Date.now() + off)
    h.restart(COMPOSER)
    await h.pass(60_000)
    // Its conversation was not found in this case, so the marker is typed as after any restore.
    expect(h.order().filter((kind) => kind !== 'keys')).toEqual(['handoff', 'message', 'message', 'message'])
    expect(h.messages().map((m) => ['one', 'two', 'three'].find((word) => m.includes(word)))).toEqual(['one', 'two', 'three'])
    expect(h.states.filter((s) => s.pane_id === 'again').map((s) => s.state)).toEqual(['unverified'])
    expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified']) // at the computer too, once
    expect(h.pane().handoffGivenUp).toBe(true) // with no conversation, it still goes along with an account switch
    expect(h.spawnPane).toHaveBeenCalledTimes(1)
  })

  it('rebuilt on its conversation while the handoff was being typed: not typed again, and said so', async () => {
    const h = await switchPane({ injects: 'hangs', queued: ['one'] })
    await h.pass(20_000)
    expect(h.order()).toEqual(['handoff'])
    h.restart(COMPOSER, { inWindow: 'resumed' })
    await h.pass(60_000)
    expect(h.order().filter((kind) => kind === 'handoff')).toEqual(['handoff'])
    expect(h.states.filter((s) => s.pane_id === 'again').map((s) => s.state)).toEqual(['unverified'])
    expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified'])
    expect(h.holdsSwitch('again')).toBe(false)
  })

  it('the same, with the "Switch CLI" dialog that asked: it went with the pane it was open on, so the window says it, once', async () => {
    const h = await switchPane({ injects: 'hangs', queued: ['one'], cliDialog: 'open' })
    await h.pass(20_000)
    h.dialogAsks('old', Promise.resolve(true))
    h.restart(COMPOSER, { inWindow: 'resumed' })
    await h.pass(60_000)
    expect(h.states.filter((s) => s.pane_id === 'again').map((s) => s.state)).toEqual(['unverified'])
    expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified'])
  })

  it('started afresh in this window while the handoff was being typed: typed once more, for the first is lost', async () => {
    const h = await switchPane({ injects: 'hangs' })
    await h.pass(20_000)
    h.opts.injects = true
    h.restart(COMPOSER, { inWindow: 'afresh' })
    h.typed.length = 0
    await h.pass(60_000)
    expect(h.order().filter((kind) => kind === 'handoff')).toEqual(['handoff'])
    expect(h.toasts).toEqual([])
  })

  it('restarted after a typing that did not take: typed once more', async () => {
    const h = await switchPane({ injects: false })
    await h.pass(8_000)
    expect(h.order()).toContain('handoff')
    h.opts.injects = true
    h.restart(COMPOSER)
    h.typed.length = 0
    await h.pass(60_000)
    expect(h.order()).toEqual(['handoff', 'message'])
  })

  it('goes back when the restart came too late for the handoff, and says so', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other') })
    await h.pass(60_000)
    vi.setSystemTime(Date.now() + 7 * 3_600_000)
    h.restart(COMPOSER)
    await h.pass(30_000)
    expect(h.spawnPane.mock.calls[1][0]).toMatchObject({ ...resumed, replacePaneId: 'again', formerPaneIds: ['again', 'new'] })
    expect(h.states.at(-1)).toMatchObject({ pane_id: 'back', state: 'undelivered' })
    expect(h.order()).toEqual(['message'])
  })

  describe('by itself after a restart, with the user at the keyboard', () => {
    /** Too late for the handoff: the pane would go back within seconds. */
    const late = async (roleKey = '', { roleIn = false, to = 'codex', moving = 0 } = {}) => {
      const h = await switchPane({ screen: roleIn ? COMPOSER : codexTrust('/Users/alex/other'), roleKey, to })
      if (roleIn) while (!h.typed.length) await h.pass(1_000)
      await h.pass(roleIn ? 2_000 : 60_000)
      expect(h.order()).toEqual(roleIn ? ['role'] : [])
      vi.setSystemTime(Date.now() + 7 * 3_600_000)
      h.restart(COMPOSER, { moving })
      h.pane().skipRoleInjection = true // its conversation is resumed
      h.typed.length = 0
      return h
    }
    const types = (h: Awaited<ReturnType<typeof switchPane>>, draft: string): void => {
      h.show(COMPOSER + draft, 'again')
      Object.assign(h.ref('again'), { hasDraft: !!draft, draftText: () => draft, lastUserKeyAt: Date.now() })
    }
    const enters = (h: Awaited<ReturnType<typeof switchPane>>, line: string): void => {
      types(h, '')
      const at = Date.now()
      Object.assign(h.ref('again'), { lastSubmittedPrompt: () => line, lastSubmittedAt: () => at })
    }

    it('waits as long as there is text in the box, and goes once it is empty', async () => {
      const h = await late()
      types(h, 'half a line of mine')
      await h.pass(50_000)
      h.ref('again').hasDraft = false // a minute on, it no longer counts as being typed
      await h.pass(5 * 60_000)
      expect(h.spawnPane).toHaveBeenCalledTimes(1)
      expect(h.ref('again').cleanBuffer).toContain('half a line of mine')
      types(h, '')
      await h.pass(3_000)
      expect(h.spawnPane).toHaveBeenCalledTimes(1) // the last key a moment ago
      await h.pass(30_000)
      expect(h.spawnPane.mock.calls[1][0]).toMatchObject({ ...resumed, replacePaneId: 'again', formerPaneIds: ['again', 'new'] })
      expect(h.states.at(-1)).toMatchObject({ pane_id: 'back', state: 'undelivered' })
    })

    const sends = async (h: Awaited<ReturnType<typeof switchPane>>, turn = true): Promise<void> => {
      types(h, 'do this instead')
      await h.pass(5_000)
      enters(h, 'do this instead')
      if (turn) h.turnStarts('again')
      await h.pass(60_000)
      expect(h.spawnPane).toHaveBeenCalledTimes(1)
      expect(h.pane()).toMatchObject({ id: 'again', agentKey: h.opts.to })
      expect(h.holdsSwitch('again')).toBe(false)
      expect(h.states.at(-1)).toMatchObject({ pane_id: 'again', state: 'failed' })
    }
    /** What went in, in order. */
    const wentIn = (h: Awaited<ReturnType<typeof switchPane>>) =>
      h.typed.map(([, text]) => ['ROLE PROMPT', HANDOFF, QUEUED].filter((part) => text.includes(part)))

    it('stays on the new CLI once they sent it something: the handoff goes first in the queue', async () => {
      const h = await late()
      await sends(h)
      expect(wentIn(h)).toEqual([[HANDOFF], [QUEUED]])
    })

    it('a pane with a role that stays gets its role prompt first, when it had not had it', async () => {
      const h = await late('reviewer')
      await sends(h)
      expect(wentIn(h)).toEqual([['ROLE PROMPT'], [HANDOFF], [QUEUED]])
    })

    it('not again when it had it before the restart', async () => {
      const h = await late('reviewer', { roleIn: true })
      await sends(h)
      expect(wentIn(h)).toEqual([[HANDOFF], [QUEUED]])
    })

    it('nor when the restore itself sends it to a new conversation, with no empty handoff after it', async () => {
      const h = await late('reviewer')
      types(h, 'half a line of mine')
      h.pane().skipRoleInjection = false
      h.app.scheduleInjection(h.pane())
      await h.pass(90_000)
      expect(wentIn(h)).toEqual([['ROLE PROMPT']])
      expect(h.pane().kickoffStatus).toBe('pending')
      await sends(h)
      expect(wentIn(h)).toEqual([['ROLE PROMPT'], [HANDOFF], [QUEUED]])
    })

    it.each(['/status', '1', 'y'])('stays whatever they sent (%s), with no turn seen', async (line) => {
      const h = await late()
      types(h, line)
      await h.pass(2_000)
      enters(h, line)
      await h.pass(90_000)
      expect(h.spawnPane).toHaveBeenCalledTimes(1)
      expect(wentIn(h)).toEqual([[HANDOFF], [QUEUED]])
    })

    it.each([2, 25])('goes when what they sent ended the new CLI, %i s later: what is queued goes along, nothing is lost', async (seconds) => {
      const h = await late()
      types(h, '/exit')
      await h.pass(2_000)
      enters(h, '/exit')
      await h.pass(seconds * 1_000)
      expect(h.typed).toEqual([])
      Object.assign(h.ref('again'), { status: 'exited', displayStatus: 'exited' })
      await h.pass(30_000)
      expect(h.spawnPane.mock.calls[1][0]).toMatchObject({ ...resumed, replacePaneId: 'again', formerPaneIds: ['again', 'new'] })
      expect(h.states.at(-1)).toMatchObject({ pane_id: 'back', state: 'undelivered' })
      expect(wentIn(h)).toEqual([[QUEUED]])
    })

    it.each([0, 10_000])('stays though Navide starts again before it was settled (restore of %i ms)', async (moving) => {
      const h = await late('', { moving })
      types(h, 'do this instead')
      await h.pass(2_000)
      enters(h, 'do this instead')
      await h.pass(5_000)
      expect(h.holdsSwitch('again')).toBe(true)
      h.restart(COMPOSER, { from: 'again', to: 'third' }) // a terminal of its own: nothing sent in it
      await h.pass(20_000)
      expect(h.typed).toEqual([])
      await h.pass(60_000)
      expect(h.spawnPane).toHaveBeenCalledTimes(1)
      expect(h.pane()).toMatchObject({ id: 'third', agentKey: 'codex' })
      expect(wentIn(h)).toEqual([[HANDOFF], [QUEUED]])
    })

    it('goes when the new CLI ends right after that start', async () => {
      const h = await late()
      types(h, 'do this instead')
      await h.pass(2_000)
      enters(h, 'do this instead')
      await h.pass(5_000)
      h.restart(COMPOSER, { from: 'again', to: 'third' })
      await h.pass(20_000)
      Object.assign(h.ref('third'), { status: 'exited', displayStatus: 'exited' })
      await h.pass(30_000)
      expect(h.spawnPane.mock.calls[1][0]).toMatchObject({ agentKey: resumed.agentKey, replacePaneId: 'third' })
      expect(wentIn(h)).toEqual([[QUEUED]])
    })

    it('stays half a minute after the first thing they sent, though they keep sending', async () => {
      const h = await late()
      for (let at = 0; at < 60; at += 10) {
        types(h, 'more')
        await h.pass(2_000)
        enters(h, 'more')
        await h.pass(8_000)
      }
      expect(h.spawnPane).toHaveBeenCalledTimes(1)
      expect(h.holdsSwitch('again')).toBe(false)
      expect(wentIn(h)[0]).toEqual([HANDOFF])
    })

    it('goes all the same when a turn they did not start goes on', async () => {
      const role = await late('reviewer')
      role.turnStarts('again')
      await role.pass(30_000)
      expect(role.spawnPane).toHaveBeenCalledTimes(2)
    })

    it('goes all the same when what they sent was before the restart, whatever turn goes on now', async () => {
      const h = await late()
      Object.assign(h.ref('again'), { lastSubmittedPrompt: () => 'an old line', lastSubmittedAt: () => 0 })
      types(h, 'half a line of mine')
      await h.pass(5_000)
      h.turnStarts('again')
      types(h, '')
      await h.pass(30_000)
      expect(h.spawnPane).toHaveBeenCalledTimes(2)
    })

    it('stays when they sent it before the restore was done with the pane, its turn seen then or later', async () => {
      for (const seenAfter of [0, 20_000]) {
        const h = await late()
        types(h, '')
        const at = Date.now() - 2_000
        Object.assign(h.ref('again'), { lastSubmittedPrompt: () => 'do this instead', lastSubmittedAt: () => at, lastUserKeyAt: at })
        if (seenAfter) await h.pass(seenAfter)
        h.turnStarts('again')
        await h.pass(60_000)
        expect(h.spawnPane).toHaveBeenCalledTimes(1)
        expect(wentIn(h)).toEqual([[HANDOFF], [QUEUED]])
      }
    })

    it('stays when a command follows what they sent, whose turn came during the restore', async () => {
      const h = await late('', { moving: 10_000 })
      types(h, 'do this instead')
      await h.pass(2_000)
      enters(h, 'do this instead')
      h.turnStarts('again')
      await h.pass(3_000)
      enters(h, '/status')
      await h.pass(90_000)
      expect(h.spawnPane).toHaveBeenCalledTimes(1)
      expect(wentIn(h)).toEqual([[HANDOFF], [QUEUED]])
    })

    it('stays when the turn of what they sent shows only 25 s later', async () => {
      const h = await late()
      types(h, 'do this instead')
      await h.pass(2_000)
      enters(h, 'do this instead')
      await h.pass(25_000)
      h.turnStarts('again')
      await h.pass(60_000)
      expect(h.spawnPane).toHaveBeenCalledTimes(1)
      expect(wentIn(h)).toEqual([[HANDOFF], [QUEUED]])
    })

    it.each(['mcode', 'devin', 'kiro'])('stays on %s, whose turns are not told, once they pressed Enter on a line of theirs', async (to) => {
      const h = await late('', { to })
      await sends(h, false)
      expect(wentIn(h)).toEqual([[HANDOFF], [QUEUED]])
    })
  })

  it('not before the restore is done with the pane: what is moved to its new id goes along', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other') })
    await h.pass(60_000)
    vi.setSystemTime(Date.now() + 7 * 3_600_000)
    h.restart(COMPOSER, { moving: 8_000 })
    await h.pass(6_000)
    expect(h.spawnPane).toHaveBeenCalledTimes(1)
    h.muted.add('again') // the last steps of the restore
    h.favorite.add('again')
    h.minimizedPanes.value = new Set(['again'])
    h.panes.value = [{ id: 'other' }, ...h.panes.value]
    await h.pass(30_000)
    expect(h.spawnPane).toHaveBeenCalledTimes(2)
    expect([h.muted.has('back'), h.favorite.has('back')]).toEqual([true, true])
    expect([...h.minimized]).toEqual(['back'])
    expect(h.panes.value.map((p) => p.id)).toEqual(['other', 'back'])
  })

  it('a pane with a role, restarted before it had the handoff: back at once, and said so', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other'), roleKey: 'reviewer', queued: ['one', 'two', 'three'] })
    await h.pass(20_000)
    h.restart(COMPOSER)
    await h.pass(30_000)
    expect(h.spawnPane.mock.calls[1][0]).toMatchObject({ ...resumed, replacePaneId: 'again', formerPaneIds: ['again', 'new'] })
    expect(h.states.at(-1)).toMatchObject({ pane_id: 'back', state: 'undelivered' })
    // What was queued goes to the old CLI, in order, each once.
    expect(h.order()).toEqual(['message', 'message', 'message'])
    expect(h.messages().map((m) => ['one', 'two', 'three'].find((word) => m.includes(word)))).toEqual(['one', 'two', 'three'])
  })

  it.each(['codex', 'antigravity'])('restarted while %s waits for its folder: once allowed, the handoff goes in first and alone', async (to) => {
    const h = await switchPane({ folder: 'waiting', to, queued: ['one', 'two'] })
    await h.pass(20_000)
    h.restart(COMPOSER)
    await h.pass(20_000)
    expect(h.typed).toEqual([])
    h.answerFolder(true)
    await h.pass(60_000)
    // Not the marker by itself as well: the handoff carries it.
    expect(h.order()).toEqual(['handoff', 'message', 'message'])
    expect(h.typed[0][1]).toContain('agent-team-session: at-pane:again')
  })

  it('started afresh while Codex waits for its folder: once allowed, the handoff goes in first and alone', async () => {
    const h = await switchPane({ folder: 'waiting' })
    await h.pass(20_000)
    const rebuilt = h.rebuild()
    await h.pass(20_000)
    expect(await rebuilt).toBe(true)
    expect(h.typed).toEqual([])
    h.answerFolder(true)
    await h.pass(60_000)
    expect(h.order()).toEqual(['handoff', 'message'])
    expect(h.typed[0][1]).toContain('agent-team-session: at-pane:back')
  })

  it.each(['null', 'throws'] as const)('started afresh without success (%s): back to the old CLI with what is queued, and said so', async (rebuildFails) => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other'), rebuildFails, queued: ['one', 'two'] })
    await h.pass(20_000)
    const rebuilt = h.rebuild().catch(() => 'threw')
    await h.pass(30_000)
    expect(await rebuilt).toBe(rebuildFails === 'throws' ? 'threw' : false)
    expect(h.spawnPane).toHaveBeenCalledTimes(3)
    expect(h.spawnPane.mock.calls[2][0]).toMatchObject(resumed)
    expect(h.states.at(-1)).toMatchObject({ pane_id: 'back', state: 'undelivered' })
    expect(h.order()).toEqual(['message', 'message'])
    expect(h.messages()[0]).toContain('one')
    expect(h.messages()[1]).toContain('two')
  })

  it.each(['null', 'throws'] as const)('started afresh without success (%s), the handoff in meanwhile: no way back, and who wrote hears that it was not sent', async (rebuildFails) => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other'), rebuildFails, spawnMs: 5_000 })
    await h.pass(20_000)
    const unregister = vi.spyOn(h.messaging, 'unregisterPane')
    const rebuilt = h.rebuild().catch(() => 'threw')
    await h.pass(2_000)
    h.settleSwitch()
    await h.pass(30_000)
    expect(await rebuilt).toBe(rebuildFails === 'throws' ? 'threw' : false)
    expect(unregister).toHaveBeenLastCalledWith('new', { key: 'delivery-failed' })
    expect(h.spawnPane).toHaveBeenCalledTimes(2) // the old CLI is not brought back
    if (rebuildFails === 'null') expect(h.panes.value).toEqual([])
  })

  it('started afresh without success, the handoff said to be in only then: the pane is not left without a CLI', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other'), rebuildFails: 'null' })
    await h.pass(20_000)
    expect(await h.rebuild()).toBe(false)
    h.settleSwitch()
    await h.pass(30_000)
    expect(h.spawnPane.mock.calls[2][0]).toMatchObject(resumed)
    expect(h.messages()[0]).toContain(QUEUED)
  })

  it.each(['by itself', 'asked', 'started afresh'])('neither CLI starts (%s): the pane closes on the conversation before the switch, and the chats hear of it', async (how) => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other'), noneStarts: true })
    await h.pass(20_000)
    if (how === 'by itself') h.exit()
    else if (how === 'asked') void h.setCli({ paneId: 'new', agentKey: 'claude', back: true })
    else void h.rebuild()
    await h.pass(30_000)
    expect(h.panes.value).toEqual([])
    // Codex's conversation goes from the record: a wake would resume that one otherwise.
    expect(h.records.at(-1)).toMatchObject({ pane_id: 'new', previous_pane_id: 'new', agent: 'claude', session_id: 'sess-1' })
    expect(h.closed).toEqual([{ id: 'new', paneName: 'worker', workspacePath: WORKSPACE, sessionId: 'sess-1', agent: 'claude', recorded: h.records.length, noticed: 1 }])
    expect(h.notices).toEqual([{ text: 'pane-check.title\nworkerpane-check.separatorpane-check.problem-exited', workspace_path: WORKSPACE, closed_pane_id: 'new' }])
    expect(h.messages()).toEqual([])
  })

  it.each([
    ['the account it ran on', { account: 'work' }, 'work'],
    ['its login, when none was named and new panes get a key', {}, 'login'],
    ['none, for a CLI with nothing but keys', { keyOnly: true }, ''],
  ] as const)('neither CLI starts: the record goes back to %s', async (_name, accounts, filed) => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other'), noneStarts: true, ...accounts })
    await h.pass(20_000)
    h.exit()
    await h.pass(30_000)
    expect(h.records.at(-1)).toMatchObject({ pane_id: 'new', agent: 'claude', profile_id: filed })
  })

  it.each(['', 'reviewer'])('given up on while the pane is being rebuilt, the handoff never reaches the old CLI (role: "%s")', async (roleKey) => {
    const plain = await switchPane({ injects: false, roleKey })
    let givenUpAt = 0
    while (plain.pane().kickoffStatus !== 'failed') {
      await vi.advanceTimersByTimeAsync(100)
      givenUpAt += 100
    }
    vi.clearAllTimers()
    _resetMessagingForTest()
    const h = await switchPane({ injects: false, roleKey, rebuildFails: 'null', killMs: 2_000 })
    await vi.advanceTimersByTimeAsync(givenUpAt - 500)
    const rebuilt = h.rebuild()
    await h.pass(60_000)
    expect(await rebuilt).toBe(false)
    expect(h.pane()).toMatchObject({ id: 'back', agentKey: 'claude' })
    expect(h.messages()).toEqual([expect.stringContaining(QUEUED)])
  })

  it('leaves starting a pane afresh as it was once the handoff is in', async () => {
    const h = await switchPane()
    await h.pass(60_000)
    expect(h.holdsSwitch('new')).toBe(false)
    h.busy()
    h.messaging.sendMessage('lead', 'worker', 'three')
    const [park, handOver] = [vi.spyOn(h.messaging, 'parkWhileEnding'), vi.spyOn(h.messaging, 'handOverQueue')]
    const rebuilt = h.rebuild()
    await h.pass(30_000)
    expect(await rebuilt).toBe(true)
    expect(park).not.toHaveBeenCalled()
    expect(handOver.mock.calls).toEqual([['new', 'back']]) // spawnPane's own
    expect(h.messages().some((m) => m.includes('three'))).toBe(false) // its sender is told, as before
  })

  it.each(['asked', 'by itself'])('not when the old CLI does not start either (%s): the new one is put back with the handoff first in its queue, and the chats hear of it', async (how) => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other'), oldFails: true })
    await h.pass(30_000)
    if (how === 'asked') {
      const back = h.setCli({ paneId: 'new', agentKey: 'claude', back: true })
      await h.pass(30_000)
      expect(await back).toMatchObject({ ok: false, error_code: 'switch-spawn-failed', restored: false, handoffQueued: true })
    } else {
      h.exit()
      await h.pass(30_000)
    }
    expect(h.pane()).toMatchObject({ id: 'back', agentKey: 'codex' })
    expect(h.states.filter((s) => s.pane_id === 'back')).toEqual([expect.objectContaining({ state: 'not-back', came_from: 'claude' })]) // once
    expect(h.messages()).toHaveLength(2)
    expect(h.messages()[0]).toContain(HANDOFF)
    expect(h.messages()[1]).toContain(QUEUED)
  })

  // Typed, read as not in, and a turn begun since: it may be in the conversation the pane is back on.
  it.each(['asked', 'by itself'])('nor is the handoff queued again when the new CLI, put back, may have it already (%s)', async (how) => {
    const h = await switchPane({ injects: false, oldFails: true })
    for (let second = 0; second < 120 && !h.order().includes('handoff'); second++) await h.pass(1_000)
    await h.pass(5_000)
    h.paneTurnStartedAt.set('new', Date.now())
    if (how === 'asked') {
      const back = h.setCli({ paneId: 'new', agentKey: 'claude', back: true })
      await h.pass(30_000)
      expect(await back).toMatchObject({ ok: false, restored: false, handoffQueued: true, handoffUnsure: true })
    } else {
      h.exit()
      await h.pass(30_000)
    }
    expect(h.pane()).toMatchObject({ id: 'back', agentKey: 'codex', kickoffStatus: 'unverified' })
    expect(h.states.filter((s) => s.pane_id === 'back')).toEqual([expect.objectContaining({ state: 'not-back-unsure', came_from: 'claude' })])
    expect(h.messages().some((text) => text.includes(HANDOFF))).toBe(false)
    expect(h.messages()).toEqual([expect.stringContaining(QUEUED)])
    expect(h.toasts).toEqual(['paneCliSwitch.handoff-unverified']) // at the computer too, once
  })

  it('the same, asked from the "Switch CLI" dialog: the dialog says it, not the window as well', async () => {
    const h = await switchPane({ injects: false, oldFails: true, cliDialog: 'open' })
    for (let second = 0; second < 120 && !h.order().includes('handoff'); second++) await h.pass(1_000)
    await h.pass(5_000)
    h.paneTurnStartedAt.set('new', Date.now())
    const back = h.setCli({ paneId: 'new', agentKey: 'claude', back: true })
    // What the dialog reads in that answer (backend: not_back with handoff_unsure).
    h.dialogAsks('new', back.then((r: Record<string, unknown>) => !!r.handoffQueued && !!r.handoffUnsure))
    await h.pass(30_000)
    expect(await back).toMatchObject({ ok: false, handoffQueued: true, handoffUnsure: true })
    expect(h.pane()).toMatchObject({ id: 'back', kickoffStatus: 'unverified' })
    expect(h.toasts).toEqual([])
  })

  it('the chats are not told twice when the one that asked reads it in its answer', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other'), oldFails: true })
    await h.pass(30_000)
    const back = h.setCli({ paneId: 'new', agentKey: 'claude', back: true, chatsTold: true })
    await h.pass(30_000)
    expect(await back).toMatchObject({ ok: false, handoffQueued: true })
    expect(h.states.filter((s) => s.pane_id === 'back')).toEqual([])
  })

  it('the chats are told once by the window when it was too late for that answer', async () => {
    const h = await switchPane({ screen: codexTrust('/Users/alex/other'), oldFails: true, killMs: 58_000 })
    await h.pass(30_000)
    const back = h.setCli({ paneId: 'new', agentKey: 'claude', back: true, chatsTold: true })
    await h.pass(90_000)
    expect(await back).toMatchObject({ ok: false, handoffQueued: true })
    expect(h.states.filter((s) => s.pane_id === 'back')).toEqual([expect.objectContaining({ state: 'not-back', came_from: 'claude' })])
  })

  it.each(['', 'reviewer'])('when the user refuses the folder, with nothing of the switch left behind (role: "%s")', async (roleKey) => {
    const h = await switchPane({ folder: 'waiting', roleKey })
    await h.pass(120_000) // the question has a card of its own: no second word of it
    expect(h.kickoffs).toEqual([roleKey ? 'with-role' : 'waiting'])
    expect(h.states).toEqual([])
    expect(h.typed).toEqual([])
    h.answerFolder(false)
    await h.pass(30_000)
    expect(h.spawnPane.mock.calls[1][0]).toMatchObject(resumed)
    expect(h.records.at(-1)).toMatchObject(record) // the conversation, and its scheduled jobs (succession)
    expect(h.states).toEqual([expect.objectContaining({ pane_id: 'back', state: 'restored' })])
    expect(h.order()).toEqual(['message']) // the old CLI gets what was queued, never the handoff
    expect(h.messages()[0]).toContain(QUEUED)
  })

  it('in the answer itself, when the folder had been refused before', async () => {
    const h = await switchPane({ folder: 'declined' })
    await h.pass(30_000)
    expect(await h.result).toEqual({ failure: 'spawn-failed', restored: true })
    expect(h.order()).toEqual(['message'])
  })

  it('the answer says that the handoff is still queued, when neither CLI started at first', async () => {
    const h = await switchPane({ folder: 'declined', oldFails: true, byCommand: true })
    await h.pass(30_000)
    expect(await h.result).toMatchObject({ ok: false, error_code: 'switch-spawn-failed', restored: false, handoffQueued: true })
    expect(h.pane()).toMatchObject({ id: 'back', agentKey: 'codex' })
    expect(h.messages()[0]).toContain(HANDOFF)
  })

  it('not when the user allows the folder: the handoff goes in first, once, then the queue', async () => {
    const h = await switchPane({ folder: 'waiting', queued: ['one', 'two'] })
    await h.pass(20_000)
    h.messaging.sendMessage('lead', 'worker', 'three')
    h.answerFolder(true)
    await h.pass(60_000)
    expect(h.spawnPane).toHaveBeenCalledTimes(1)
    expect(h.order()).toEqual(['handoff', 'message', 'message', 'message'])
    expect(h.states).toEqual([expect.objectContaining({ pane_id: 'new', state: 'sent' })])
  })

  it('not once the new CLI has the handoff, nor for a pane the user closed', async () => {
    const h = await switchPane()
    await h.pass(60_000)
    expect(await h.setCli({ paneId: 'new', agentKey: 'claude', back: true })).toMatchObject({ ok: false, error_code: 'no-way-back' })
    h.exit()
    await h.pass(30_000)
    expect(h.spawnPane).toHaveBeenCalledTimes(1)

    const closed = await switchPane({ screen: codexTrust('/Users/alex/other') })
    await closed.pass(30_000)
    void closed.close()
    await closed.pass(30_000)
    expect(closed.spawnPane).toHaveBeenCalledTimes(1)
  })
})

describe('a CLI that answers on a question before its first task', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(Date.UTC(2026, 11, 26))
  })
  afterEach(() => {
    _resetMessagingForTest()
    vi.restoreAllMocks()
    vi.useRealTimers()
  })
  const TASK = 'check the build script'
  const tasks = (h: Awaited<ReturnType<typeof switchPane>>): string[] => h.typed.filter(([, text]) => text.includes(TASK)).map(([kind]) => kind)

  it.each(['', 'reviewer'])('takes the handoff, then what was queued (role: "%s")', async (roleKey) => {
    const h = await switchPane({ to: 'antigravity', screen: agyBox(), roleKey, queued: ['one', 'two'], roleAnswer: [agyBox(), 'question'] })
    await h.pass(90_000)
    expect(h.order()).toEqual([...(roleKey ? ['role'] : []), 'handoff', 'message', 'message'])
    expect(h.messages()[0]).toContain('one')
    expect(h.messages()[1]).toContain('two')
    expect(h.states.filter((s) => s.state === 'stopped')).toEqual([])
  })

  it('does not get the handoff on a permission box its role led to', async () => {
    const h = await switchPane({ to: 'antigravity', screen: agyBox(), roleKey: 'reviewer', roleAnswer: [agyBox(), 'permission'] })
    await h.pass(90_000)
    expect(h.order()).toEqual(['role'])
    h.ask(agyBox()) // the user answered it
    await h.pass(60_000)
    expect(h.messages()[0]).toContain(HANDOFF)
    expect(h.messages()[1]).toContain(QUEUED)
  })

  it('takes the task it was opened with (the marker\'s turn raises no question: App.sessionMarkerTurn.test.ts)', async () => {
    const h = await switchPane()
    const kicked = h.open(agyBox(), 'idle', TASK)
    await h.pass(60_000)
    expect(await kicked).toBe(true)
    expect(tasks(h)).toEqual(['handoff'])
  })

  // The task is made up, as long as the one that did not go in.
  it('takes a long first task at once under the general question it opened with', async () => {
    const h = await switchPane()
    const task = `${TASK}\n${'You play the other side in a rehearsal. Wait until it is your turn, then answer in two short sentences.\n'.repeat(18)}`
    const kicked = h.open(AGY_OPENED, 'idle', task)
    await h.pass(60_000)
    expect(await kicked).toBe(true)
    expect(tasks(h)).toEqual(['handoff'])
    expect(h.typed.find(([, text]) => text.includes(TASK))![1]).toContain(task.trim())
    expect(h.messaging.queuedCountFor('fresh')).toBe(0)
  })

  it('takes the handoff within seconds of the question, though its screen is still being drawn', async () => {
    const h = await switchPane({ to: 'antigravity', screen: agyBox(), roleKey: 'reviewer', roleAnswer: [agyBox(), 'question'] })
    while (!h.order().includes('role')) await h.pass(1_000)
    h.ref('new').lastRawActivityAt = Date.now() + 60_000
    let waited = 0
    while (!h.order().includes('handoff') && waited < 90) { await h.pass(1_000); waited++ }
    expect(waited).toBeLessThan(30) // typed blind once the wait for its prompt runs out
  })

  it.each([
    ['a prompt nothing recognizes', '  Allow this command?\n  yes   no', 'question'],
    ['a menu above its box', `  1. Yes\n> 2. No\n${agyBox()}`, 'question'],
    ['the menu of a used-up quota', AGY_QUOTA, 'question'],
    ['a turn still going', agyBox('', 'esc to cancel   Gemini 3.8 Flash · medium'), 'question'],
    ['a permission box', agyBox(), 'permission'],
    ['no kind given', agyBox(), null],
  ])('is not typed into on %s; the task waits and goes in once that is gone', async (_name, screen, kind) => {
    const h = await switchPane()
    const kicked = h.open(screen, kind, TASK)
    await h.pass(660_000)
    expect(await kicked).toBe(true)
    expect(tasks(h)).toEqual([])
    expect(h.messaging.queuedCountFor('fresh')).toBe(1)
    await h.pass(60_000)
    expect(tasks(h)).toEqual([])
    h.ask(agyBox(), 'question', 'fresh')
    await h.pass(60_000)
    expect(tasks(h)).toEqual(['message'])
  })

  it('goes in later word for word as it would have at once, and only then counts as in', async () => {
    const h = await switchPane()
    void h.open('  Allow this command?\n  yes   no', 'question', TASK)
    await h.pass(660_000)
    const fresh = () => h.panes.value.find((p) => p.id === 'fresh')!.kickoffStatus
    expect(fresh()).toBe('none')
    h.ask(agyBox(), 'question', 'fresh')
    await h.pass(60_000)
    expect(h.messages().filter((text) => text.includes(TASK))).toEqual([renderSpawnKickoff(TASK, 'lead')])
    expect(fresh()).toBe('sent')
  })

  it('waits at once for a menu with a paid row, rather than being reported as failed', async () => {
    const h = await switchPane()
    const kicked = h.open(PAID_MENU, 'idle', TASK, 'codex')
    await h.pass(60_000)
    expect(await kicked).toBe(true)
    expect(tasks(h)).toEqual([])
    expect(h.messaging.openingWaits('fresh')).toBe(true)
  })

  it.each([['a menu with a paid row', PAID_MENU, 0], ['its input box', COMPOSER, 1]])('the handoff to a CLI that reads as idle on %s: what is typed there', async (_name, screen, least) => {
    const h = await switchPane({ screen, realTyping: true })
    await h.pass(120_000)
    const keys = h.typed.filter(([kind]) => kind === 'keys').length
    if (least) expect(keys).toBeGreaterThanOrEqual(least)
    else expect(h.typed).toEqual([])
  })

  describe('a menu with a paid row that comes up over the handoff', () => {
    const rule = '─'.repeat(60)
    const inBox = (text: string): string => [rule, ...text.split('\n').map((line, i) => `${i ? '  ' : '› '}${line}`), rule, '  ? for shortcuts'].join('\n')
    const onMenu = async (roleKey?: string) => {
      let pasted = ''
      const h = await switchPane({ realTyping: true, roleKey, screen: inBox(''), pasted: (text) => {
        if (pasted || !text.includes(HANDOFF)) return inBox(text)
        pasted = text
        return PAID_MENU
      } })
      await h.pass(90_000)
      const keys = () => h.typed.filter(([kind]) => kind === 'keys').map(([, data]) => data)
      return {
        h, keys, text: () => pasted, pastes: () => keys().filter((data) => data.includes(HANDOFF)).length, enters: () => keys().filter((data) => data === '\r').length,
        /** The user leaves the menu and presses Enter on the text. */
        sentByHand: () => { h.paneTurnStartedAt.set('new', Date.now()); h.show(`${pasted}\n${inBox('')}`) },
      }
    }

    it('is told, once, and nothing queued goes in before it', async () => {
      const p = await onMenu()
      expect([p.pastes(), p.enters(), p.h.left]).toEqual([1, 0, ['new']])
      expect([p.h.pane().kickoffStatus, p.h.holdsSwitch('new'), p.h.messaging.queuedCountFor('new')]).toEqual(['pending', true, 1])
      expect(p.h.states.map((s) => s.state)).toEqual(['stopped'])
      expect(p.h.kickoffs).toEqual(['waiting'])
    })

    it('goes in by one Enter once the menu is gone, then what was queued', async () => {
      const p = await onMenu()
      p.h.show(inBox(p.text()))
      await p.h.pass(60_000)
      expect([p.pastes(), p.enters(), p.h.holdsSwitch('new')]).toEqual([1, 2, false]) // its own, and the message's
      expect(p.h.messages()).toHaveLength(1)
      expect(p.h.messages()[0]).toContain(QUEUED)
      expect(p.h.states.at(-1)!.state).toBe('sent')
    })

    it('is not typed again when the user sends it', async () => {
      const p = await onMenu()
      p.sentByHand()
      await p.h.pass(60_000)
      expect([p.pastes(), p.enters(), p.h.holdsSwitch('new')]).toEqual([1, 1, false]) // the message's
      expect(p.h.messages()).toHaveLength(1)
    })

    it('nor when they do after it was given up on', async () => {
      const p = await onMenu()
      await p.h.pass(800_000)
      expect(p.h.pane().kickoffStatus).toBe('failed')
      expect(p.h.messages()).toEqual([])
      p.sentByHand()
      await p.h.pass(60_000)
      expect([p.pastes(), p.h.messages().length]).toEqual([1, 2])
    })

    it('of a pane with a role, which is typed another way: no Enter into the menu, and in once after it, first', async () => {
      const p = await onMenu('reviewer')
      expect([p.pastes(), p.enters(), p.h.left, p.h.messages()]).toEqual([1, 1, ['new'], []]) // the role's
      p.h.show(inBox(p.text()))
      await p.h.pass(60_000)
      // Taken out of the box and typed once more, from the head of the queue.
      expect(p.keys().filter((data) => data === CLEAR)).toHaveLength(1)
      expect([p.pastes(), p.enters(), p.h.holdsSwitch('new')]).toEqual([2, 3, false])
      expect(p.h.messages().map((m) => [HANDOFF, QUEUED].find((text) => m.includes(text)))).toEqual([HANDOFF, QUEUED])
    })

    it('of a pane with a role, sent by the user: not typed again', async () => {
      const p = await onMenu('reviewer')
      p.sentByHand()
      await p.h.pass(60_000)
      expect([p.pastes(), p.keys().includes(CLEAR)]).toEqual([1, false])
    })

    // The same menu over a text of Navide's in a pane that is there already.
    const over = async (what: string) => {
      let pasted = ''
      const h = await switchPane({ queued: [], pasted: (text) => {
        if (pasted || !text.includes(what)) return inBox(text)
        pasted = text
        return PAID_MENU
      } })
      await h.pass(90_000)
      expect(h.holdsSwitch('new')).toBe(false)
      h.opts.realTyping = true // the handoff is in
      h.show(inBox(''))
      const keys = () => h.typed.filter(([kind]) => kind === 'keys').map(([, data]) => data)
      const from = keys().length
      return {
        h, text: () => pasted, since: () => keys().slice(from),
        pastes: () => keys().filter((data) => data.includes(what)).length,
      }
    }

    it('a first task waits as its first message, goes in by one Enter once the menu is gone, and whoever gave it hears that', async () => {
      const p = await over(TASK)
      const kicked = p.h.open(inBox(''), 'idle', TASK, 'codex', 'request-1')
      await p.h.pass(60_000)
      expect(await kicked).toBe(true)
      expect(p.h.verdicts).toEqual([expect.objectContaining({ kickoff: 'blocked-by-prompt', reason: 'a menu only the user answers is on its screen' })])
      expect([p.pastes(), p.since().includes('\r'), p.h.messaging.openingWaits('fresh')]).toEqual([1, false, true])
      p.h.show(inBox(p.text()), 'fresh')
      await p.h.pass(60_000)
      expect([p.pastes(), p.since().filter((data) => data === '\r').length, p.since().includes(CLEAR), p.h.messaging.openingWaits('fresh')]).toEqual([1, 1, false, false])
    })

    it('a first task the user sends is not typed again', async () => {
      const p = await over(TASK)
      void p.h.open(inBox(''), 'idle', TASK, 'codex', 'request-1')
      await p.h.pass(60_000)
      p.h.paneTurnStartedAt.set('fresh', Date.now())
      p.h.show(`${p.text()}\n${inBox('')}`, 'fresh')
      await p.h.pass(60_000)
      expect([p.pastes(), p.since().includes('\r'), p.h.messaging.openingWaits('fresh')]).toEqual([1, false, false])
    })

    it('nor a short one given to a pane nobody opened', async () => {
      const task = 'commit and push'
      const p = await over(task)
      void p.h.open(inBox(''), 'idle', '', 'codex')
      const seen: Record<string, unknown> = {}
      p.h.ref('fresh').sessionId = 's-fresh'
      const typed = p.h.app.injectText('s-fresh', task, 'mcp-task', true, undefined, seen)
      await p.h.pass(60_000)
      expect([await typed, seen.limitMenu, p.h.app.queueOpeningTask('fresh', task)]).toEqual([false, true, true])
      p.h.paneTurnStartedAt.set('fresh', Date.now())
      p.h.show(`› ${task}\n\n• On it.\n${inBox('')}`, 'fresh')
      await p.h.pass(60_000)
      expect([p.pastes(), p.since().includes('\r'), p.h.messaging.openingWaits('fresh')]).toEqual([1, false, false])
    })

    const GO_ON = '[Navide] This pane is on another account now: carry on with what it was doing.'
    it.each([
      ['failover-continue', true, 1, 'pending'],
      ['quota-reset-continue', false, 0, 'none'], // tried again, or its button left, by whoever sends it
    ])('the carry-on message (%s) goes first in the queue only after an account switch', async (label, taken, waiting, told) => {
      const p = await over(GO_ON)
      const sent = p.h.app.injectUnlessDialog('new', GO_ON, label)
      await p.h.pass(60_000)
      expect(await sent).toBe(taken)
      expect([p.h.messaging.queuedCountFor('new'), p.h.app.paneContinueState('new')]).toEqual([waiting, told])
      expect([p.pastes(), p.since().includes('\r'), p.h.pane().handoffGivenUp]).toEqual([1, false, undefined])
    })

    it('that one goes in once the menu is gone, before what came later, and is told as sent only then', async () => {
      const p = await over(GO_ON)
      void p.h.app.injectUnlessDialog('new', GO_ON, 'failover-continue')
      await p.h.pass(60_000)
      p.h.messaging.sendMessage('lead', 'worker', QUEUED)
      const again = p.h.app.injectUnlessDialog('new', GO_ON, 'failover-continue')
      await p.h.pass(60_000)
      expect([await again, p.h.messaging.queuedCountFor('new')]).toEqual([true, 2]) // not queued twice
      p.h.show(inBox(p.text()))
      await p.h.pass(60_000)
      expect(p.since().filter((data) => data.length > 2).map((data) => (data.includes(GO_ON) ? GO_ON : QUEUED))).toEqual([GO_ON, GO_ON, QUEUED])
      expect([p.since().filter((data) => data === '\r').length, p.h.app.paneContinueState('new')]).toEqual([2, 'sent'])
    })

    it('nor is it typed again when the user sends it', async () => {
      const p = await over(GO_ON)
      void p.h.app.injectUnlessDialog('new', GO_ON, 'failover-continue')
      await p.h.pass(60_000)
      p.h.paneTurnStartedAt.set('new', Date.now())
      p.h.show(`${p.text()}\n${inBox('')}`)
      await p.h.pass(60_000)
      expect([p.pastes(), p.since().includes('\r'), p.h.messaging.queuedCountFor('new')]).toEqual([1, false, 0])
    })
  })

  it.each([['question', 'awaiting'], [null, 'idle']])("waits on a permission box no menu is read in, though the badge says otherwise (%s)", async (kind, badge) => {
    const box = readFileSync(resolve(process.cwd(), 'src/renderer/src/lib/__tests__/fixtures/cli-prompts/kilo-permission-narrow.txt'), 'utf8')
    expect([parseMenuOptions(box), screenShowsCursorMenu(box)]).toEqual([[], false])
    const h = await switchPane()
    void h.open(box, 'permission', TASK, 'kilo')
    await h.pass(660_000)
    h.ask(box, kind, 'fresh')
    h.ref('fresh').displayStatus = badge
    await h.pass(60_000)
    expect(tasks(h)).toEqual([])
    expect(h.messaging.openingWaits('fresh')).toBe(true)
    h.ask('  Which of the two shall I take?\n\n  type here', 'question', 'fresh')
    await h.pass(30_000)
    expect(tasks(h)).toEqual(['message'])
  })

  it('waits for a sign-in or payment dialog of Claude\'s, rather than being reported as failed', async () => {
    const h = await switchPane()
    h.dialog(true)
    const kicked = h.open(COMPOSER, 'idle', TASK, 'claude')
    await h.pass(60_000)
    expect(await kicked).toBe(true)
    expect(tasks(h)).toEqual([])
    expect(h.messaging.openingWaits('fresh')).toBe(true)
    h.dialog(false)
    await h.pass(60_000)
    expect(tasks(h)).toEqual(['message'])
  })

  it('goes in on a question where the input box cannot be read, as any message does', async () => {
    const h = await switchPane()
    void h.open('  Allow this command?', 'permission', TASK, 'copilot')
    await h.pass(660_000)
    expect(tasks(h)).toEqual([])
    h.ask('  1. Yes\n❯ 2. No', 'question', 'fresh')
    await h.pass(30_000)
    expect(tasks(h)).toEqual([])
    h.ask('  Which of the two shall I take?\n\n  type here', 'question', 'fresh')
    await h.pass(30_000)
    expect(tasks(h)).toEqual(['message'])
  })

  it.each(['another CLI', 'the same CLI afresh, as for another account', 'a pane put away and opened again'])('still waiting, goes along to %s: held there too, then in once, first', async (move) => {
    const allow = '  Allow this command?\n  yes   no'
    const h = await switchPane({ to: 'antigravity', screen: agyBox(), opening: TASK, handoffAnswer: allow, ...(move.startsWith('the same') ? { folder: 'waiting' as const } : {}) })
    let id = 'new'
    if (move.startsWith('the same')) {
      const rebuilt = h.rebuild()
      await h.pass(20_000)
      expect(await rebuilt).toBe(true)
      h.answerFolder(true)
      id = 'back'
    } else if (move.startsWith('a pane')) {
      h.restart(agyBox())
      id = 'again'
    }
    h.ref(id).cleanBuffer = agyBox()
    await h.pass(60_000)
    expect(h.order()).toEqual(['handoff'])
    expect(h.messaging.openingWaits(id)).toBe(true)
    h.ask(agyBox(), 'question', id)
    await h.pass(60_000)
    expect(h.messages()).toHaveLength(2)
    expect(h.messages()[0]).toBe(renderSpawnKickoff(TASK, 'lead'))
    expect(h.messages()[1]).toContain(QUEUED)
  })

  it("keeps the user's own line: the task waits in the queue at once and the line stays", async () => {
    const h = await switchPane()
    const kicked = h.open(agyBox('my own words'), 'idle', TASK, 'antigravity', 'r1')
    h.ref('fresh').hasDraft = true
    await h.pass(60_000)
    expect(await kicked).toBe(true)
    expect(h.verdicts).toHaveLength(1) // what holds it is said, and no prompt is offered to answer
    expect(h.verdicts[0]).toMatchObject({ kickoff: 'blocked-by-prompt', reason: expect.stringContaining('a line the user has not sent') })
    expect(h.verdicts[0].prompt).toBeUndefined()
    expect(tasks(h)).toEqual([])
    expect(h.ref('fresh').cleanBuffer).toContain('my own words')
    expect(h.messaging.queuedCountFor('fresh')).toBe(1)
    h.ref('fresh').hasDraft = false
    h.ask(agyBox(), 'question', 'fresh')
    await h.pass(60_000)
    expect(tasks(h)).toEqual(['message'])
  })

  const waitedOut = async () => {
    const h = await switchPane()
    void h.open('  Allow this command?\n  yes   no', 'question', TASK)
    await h.pass(660_000)
    expect(h.messaging.queuedCountFor('fresh')).toBe(1)
    return h
  }

  it('never gives a task twice: the pane is closed, and whoever opened it is told', async () => {
    const h = await waitedOut()
    h.messaging.unregisterPane('fresh')
    await h.pass(60_000)
    expect(tasks(h)).toEqual([])
    const told = h.messaging.messages.value.filter((m) => m.to === 'lead' && m.content.includes(TASK))
    expect(told).toHaveLength(1)
    expect(told[0].content).toContain('delivery failed')
  })

  it('never gives a task twice: it is in already', async () => {
    const h = await switchPane()
    void h.open(agyBox(), 'idle', TASK)
    await h.pass(700_000)
    expect(tasks(h)).toEqual(['handoff'])
    expect(h.messaging.queuedCountFor('fresh')).toBe(0)
  })

  it.each(['before', 'after'])('never gives a task twice: it was sent again %s the wait ended', async (when) => {
    const h = await switchPane()
    void h.open('  Allow this command?\n  yes   no', 'question', TASK)
    if (when === 'before') h.messaging.sendMessage('lead', 'helper', TASK)
    await h.pass(660_000)
    if (when === 'after') h.messaging.sendMessage('lead', 'helper', TASK)
    expect(h.messaging.queuedCountFor('fresh')).toBe(1)
    h.ask(agyBox(), 'question', 'fresh')
    await h.pass(60_000)
    expect(tasks(h)).toEqual(['message'])
  })

  it('goes in ahead of what was sent to the pane meanwhile', async () => {
    const h = await switchPane()
    void h.open('  Allow this command?\n  yes   no', 'question', TASK)
    h.messaging.sendMessage('lead', 'helper', 'and then this')
    await h.pass(660_000)
    h.ask(agyBox(), 'question', 'fresh')
    await h.pass(60_000)
    const got = h.messages().filter((text) => !text.includes(QUEUED))
    expect(got[0]).toContain(TASK)
    expect(got[1]).toContain('and then this')
  })
})

// 12-26: a switch was refused ("pane-busy") because the last thing the CLI said
// was a question, so nothing happened until somebody answered it.
describe('switching a CLI whose last turn ended on a question', () => {
  const claudeBox = (above: string, line = ''): string => [above, '', '─'.repeat(40), `❯ ${line}`, '─'.repeat(40), '  ? for shortcuts'].join('\n')
  const ASKS = '  The build is green. Shall I push it?'
  const swap = (asks: Asks, from?: string) => switchPane({ byCommand: true, asks, from })
  const refused = { ok: false, error_code: 'pane-busy', hold: 'awaiting' }
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(Date.UTC(2026, 11, 26))
  })
  afterEach(() => {
    _resetMessagingForTest()
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it.each([
    ['claude', claudeBox(ASKS)],
    ['claude', claudeBox('  Which one?\n  1. Push it\n  2. Wait')], // a list in its words is no menu
    ['copilot', `${ASKS}\n\n  some input box`], // a box Navide cannot read
  ])('%s: goes, and what was queued follows', async (from, screen) => {
    const h = await swap({ screen }, from)
    await h.pass(90_000)
    expect(await h.result).toMatchObject({ ok: true, paneId: 'new' })
    expect(h.order()).toEqual(['handoff', 'message'])
  })

  it.each<[string, Asks]>([
    ['a permission box', { screen: claudeBox(ASKS), kind: 'permission' }],
    ['a question box, as its CLI reported it', { screen: claudeBox(ASKS), inWords: false }],
    ['a question box in the middle of its turn', { screen: claudeBox(ASKS), midTurn: true }],
    ['a tool that holds the pane', { screen: claudeBox(ASKS), ref: { awaitingHeld: () => ({ since: 1, key: 'Bash' }) } }],
    ['a menu', { screen: `${ASKS}\n\n ❯ 1. Yes\n   2. No\n\n Enter to confirm` }],
    ['a numbered menu that draws no cursor', { screen: `${ASKS}\n\n  1. Yes\n  2. No` }],
    ['a menu without numbers', { screen: `${ASKS}\n\n ❯ Dark\n   Light\n\n Enter to confirm` }],
    ['the menu of a used-up quota', { screen: AGY_QUOTA }],
    ['its CLI\'s own box', { screen: claudeBox(ASKS), box: true }],
    ['a sign-in or payment dialog', { screen: claudeBox(ASKS), dialog: true }],
    ['the folder question', { screen: codexTrust(WORKSPACE) }],
    ['a line the user has not sent', { screen: claudeBox(ASKS, 'my own words'), ref: { hasDraft: true } }],
    ['a pipeline, which stops for the answer', { screen: claudeBox(ASKS), origin: 'pipeline' }],
    ['an ACP pane, which has no screen', { screen: claudeBox(ASKS), acp: true }],
  ])('not on %s: refused with the reason, and nothing is stopped', async (_what, asks) => {
    const h = await swap(asks, asks.screen === AGY_QUOTA ? 'antigravity' : asks.screen.includes('Trust this folder') ? 'codex' : undefined)
    const answer = await h.result
    expect(answer).toMatchObject(refused)
    expect(h.spawnPane).not.toHaveBeenCalled()
  })
})

describe('cliSwitchSend: what the "Switch CLI" dialog asked, kept for the window to read', () => {
  async function sendOf(reply: () => Promise<unknown>) {
    const start = appSource.indexOf('\nlet cliSwitchAsked') + 1
    const end = appSource.indexOf('\n}\n', appSource.indexOf('const cliSwitchSend')) + 2
    expect(start).toBeGreaterThan(0)
    const { code } = await transformWithEsbuild(`${appSource.slice(start, end)}\nreturn { send: cliSwitchSend, asked: () => cliSwitchAsked }`, 'CliSwitchSend.ts', { loader: 'ts' })
    const sent: string[] = []
    const scope = { backend: { send: (type: string) => { sent.push(type); return reply() } }, cliSwitchPane: { value: { id: 'p1' } } }
    const made = new Function(...Object.keys(scope), code)(...Object.values(scope)) as { send: (type: string, payload: unknown) => Promise<unknown>; asked: () => { paneId: string; unverified: Promise<boolean> } | null }
    return { ...made, sent }
  }

  it('keeps only the switch itself, for the pane the dialog is open on, with its answer', async () => {
    const d = await sendOf(async () => ({ ok: true, payload: { ok: true, kickoff_status: 'unverified' } }))
    await d.send('pane.switch_cli_options', {})
    expect(d.asked()).toBeNull()
    const reply = d.send('pane.switch_cli', {})
    const asked = d.asked()!
    expect(asked.paneId).toBe('p1')
    expect(await asked.unverified).toBe(true)
    await reply
    expect(d.asked()).toBe(asked) // the dialog goes on showing it
    expect(d.sent).toEqual(['pane.switch_cli_options', 'pane.switch_cli'])
  })

  it('reads "not back, and the handoff may be in" as the dialog saying it', async () => {
    const d = await sendOf(async () => ({ ok: true, payload: { ok: false, not_back: 'itself', handoff_unsure: true } }))
    void d.send('pane.switch_cli', {})
    expect(await d.asked()!.unverified).toBe(true)
  })

  it.each([
    ['another answer', async () => ({ ok: true, payload: { ok: true, kickoff_status: 'waiting' } })],
    ['"not back" alone', async () => ({ ok: true, payload: { ok: false, not_back: 'itself' } })],
    ['a refusal', async () => ({ ok: false, payload: { kickoff_status: 'unverified' } })],
    ['an error', async () => { throw new Error('gone') }],
  ])('reads %s as "the dialog will not say it"', async (_what, reply) => {
    const d = await sendOf(reply)
    void d.send('pane.switch_cli', {}).catch(() => {})
    expect(await d.asked()!.unverified).toBe(false)
  })
})
