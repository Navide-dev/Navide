// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { useNotify } from '@navide/plugin-ui/foundation'
import { judgeReading, quotaBackTime, quotaSemanticsFor, stuckBusyPaneNames, stuckHeldNotice, stuckPromptPaneName } from '../../lib/quotaFailover'
import { readingIsCurrent, hasHeadlineHeadroom, exhaustedWindow, type UsageSnapshot } from '../../composables/useUsage'
import { LIMIT_RESET_BUFFER_MS } from '../../lib/loopPrompt'
import { detectUsageLimit, limitWindowKind, QUOTA_READING_VETO, usageLimitDue, usageResumeAt } from '../../lib/cliUsageLimit'
vi.mock('@navide/plugin-ui/shared', () => ({ settingsGet: (_: string, fallback: unknown) => fallback, settingsSet: vi.fn(), onSettingsChanged: vi.fn() }))
import { loopBackoffMs, loopContinueReady, loopInjectFailures, loopSettleMs, loopStallVerdict, loopWaitingOnSubagents, LOOP_INJECT_FAIL_LIMIT } from '../../lib/completion'
import {
  failoverContinueText,
  LOOP_FAILOVER_RESUME_SETTING_KEY,
  LOOP_FAILOVER_RESUME_TIMEOUT_MS,
  loopFailoverResumeStep,
  promptSafeAccountName,
  shouldContinueAfterFailoverRestart,
  shouldResumeLoopAfterFailover,
} from '../../lib/loopFailoverResume'
import { leaveLimitMenuAndResume, paneParkedOnLimitMenu, screenShowsLimitMenu, screenShowsUserDialog, typeContinueWhenReady } from '../../lib/claudeLimitMenu'
import { screenShowsPaidMenu } from '../../lib/paneAnswerKeys'
import { loginPaneRestartable } from '../../lib/loginPaneLifecycle'
import { createRevivalHolds, spawnOrHandBack } from '../../lib/paneRevival'
import { createPaneContinueRegistry } from '../../lib/paneContinueRegistry'
import { accountUsageFor } from '../../composables/useUsage'
import { claudeComposerText } from '../../lib/claudeComposer'
import { activityShowsTurn, consumedDeliveryInFlight, INTERRUPT_ACTIVITY_DETAIL, quietTurnInFlight, VENDORS_WITHOUT_TURN_END } from '../../lib/agentMessaging'
import { asksQuestionMenu, asksUntouchedQuestion } from '../../lib/paneAnswerKeys'
import { reclaimDraftHeld } from '../../lib/idleReclaim'
import { resumeMenuAutoOption } from '../../lib/resumeMenuAuto'
import { readComposerLine } from '../../lib/richComposerReaders'
import { boxHoldsUnsent, createCarriedDrafts, draftOfPanes, readCarriedDraft, switchCarryText, withOwedCarry } from '../../lib/switchCarryOver'
import { leftoverStash } from '../../lib/leftoverStash'
import { reopenOnKey } from '../../composables/useApiKeyTakeover'
import { acquirePaneRebuildLock, paneBusyForRebuild } from '../../platform/plugin-shell/lib/resume-command'
import { createSwitchPendingPanes } from '../../lib/switchPendingPanes'
import { useQuotaFailover, type CommitEvent, type QuotaFailoverHooks } from '../../composables/useQuotaFailover'
import { accountLabel } from '../../lib/accountLabel'
import { richPaneState } from '../../lib/richPaneState'

// Execute the actual App functions, with IO replaced at their boundaries.
// Mounting App would start terminal/backend lifecycles; copying the functions
// would hide the timer/consumer regression these tests need to catch.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const names = [
  'fireLoopResume', 'fireLoopContinue', 'startLoopLimitWatcher',
  'clearPaneUsageLimit', 'clearPaneUsageLimits', 'dismissPaneUsageLimit',
  'resumeLoopNow', 'continueRestoredPane', 'paneUsageLimited',
  'resumeLoopAfterFailover', 'loopResumesAfterFailover', 'verifiedHotSwitchedPanes',
  'leaveLimitMenuAfterSwitch',
]
// App.vue names these helpers reach that the scopes below do not exercise
// (G4 pane check, G6 resume after the quota reset).
const appDefaults: Record<string, unknown> = {
  // What a restart takes along (rebuildCarrying): nothing unless a scope says so.
  draftOfPanes, readCarriedDraft, switchCarryText, withOwedCarry, leftoverStash, richPaneState, leftoverToast: () => ({ opts: {} }), TYPING_HOLD_MS: 4000,
  get unrestoredCarries() { return new Map() }, get switchCutBackground() { return new Map() },
  get carriedDrafts() { return createCarriedDrafts() }, carriedDraftTimer: null,
  get loopFailoverResumeArmed() { return new Map() }, get loopResumeSending() { return new Set() }, promptSafeAccountName: () => 'Account',
  // No CLI was stopped by its limit unless a scope says so.
  limitBackedByErroredTurn: () => false, paneLimitOnScreen: () => false, get foundLimitStopped() { return new Map() },
  // A pane nothing was said in: its own tests below.
  paneNeverUsed: () => false,
  newerLeftBehind: async () => false,
  paneCliEnded: () => false, paneStays: () => true, terminalTwins: () => [], joinedToTwin: () => false, leftByTwin: () => false,
  lookForNewerOnce: async () => {},
  // resumableOnce's own state and limits.
  resumeLook: undefined, RESUME_LOOK_MAX_MS: 20_000, RESUME_LOOK_KEEP_MS: 30_000,
  newerSessions: new Map(),
  schedulePaneRecoveryCheck: () => {},
  noteAccountSwitchStart: () => {},
  resumeAfterQuotaReset: async () => {},
  // Which turn ends back a limit: App.staleReadingLimit.behavior.
  reportErroredTurn: () => {},
  lightErroredTurnLimit: () => {},
  leaveLimitMenuOnly: async () => true,
  limitMenuShown: () => false,
  switchHoldsDraft: () => false,
  // The flagged poll asks a fixed pane's pin release again (12-21); a scope
  // that does not say otherwise has a following pane.
  paneAccountFixed: () => false,
  pinReleasable: () => false,
  // Tested in App.nowOnKeyNotice.
  tellReopenedOnKey: () => {},
  // No pane was left behind by a switch unless a scope says so.
  quotaFailover: { paneHeldBack: () => false },
  // Real implementations App.vue's continue and limit paths reach (12-12).
  accountUsageFor,
  typeContinueWhenReady,
  screenShowsLimitMenu, screenShowsUserDialog, asksQuestionMenu, asksUntouchedQuestion, AWAITING_SCREEN_LINES: 25,
  // No question was said to go along yet.
  get quotaQuestionSaidAt() { return new Map() },
  newPanesStartOnKey: () => false,
  // No turn is open unless a scope says so.
  quietTurnInFlight, consumedDeliveryInFlight, VENDORS_WITHOUT_TURN_END: new Set(), paneIsDead: () => false,
  get paneTurnActiveAt() { return new Map() }, get paneTurnCompleteAt() { return new Map() }, get paneTurnInterruptedAt() { return new Map() }, get paneRestoredTurnEnds() { return new Map() }, get paneInterruptStoppedNothing() { return new Map() },
  get paneLastActiveAt() { return new Map() }, get paneConsumedDelivery() { return new Map() }, get paneLoggedTurnEndAt() { return new Map() },
  // No dialog of the user's is up unless a scope shows one.
  paneScreenAgentKey: () => '', paneVisibleScreen: () => '',
  // Navide opened no pane itself unless a scope says so.
  resumeMenuAutoOption, get openedByNavide() { return new Set() }, noteAutoOpened: () => {},
  // Its own rules are tested in lib/paneReclaim; ref.hasDraft stands for a draft here.
  paneDraftHeldForReclaim: () => false,
  FOLLOW_SWITCH_AGENT: 'claude',
  // An earlier switch's own list of panes to move (App.switchFollow.behavior).
  accountSwitchQueue: { supersede: () => {} },
  switchPending: { drop: () => {}, movedElsewhere: () => {}, successor: () => undefined },
  readComposerLine, boxHoldsUnsent, paneNavideTypedLast: () => false,
  screenShowsPaidMenu,
  get switchedOnPaidMenu() { return new Set<string>() },
  get paneContinues() { return createPaneContinueRegistry() },
  get paneContinueTimer() { return { id: null } },
  get paneContinueTold() { return new Map() },
}
/** App helpers compiled alongside every selection unless a scope gives its own. */
const appHelpers = ['paneOnPaidLimitMenu', 'freePickedSession', 'conversationHolder', 'paneOwnReading', 'paneQuotaReading', 'resumableOnce', 'quotaRestartHeld', 'paneKeptForUser', 'paneInTurn', 'switchHoldsDraft', 'paneHasBackgroundTasks',
  'userDialogShown', 'switchAsksQuestion', 'injectUnlessDialog', 'paneContinueState', 'dropWaitingContinue', 'switchQuietTurn', 'paneQuietTurnInFlight',
  'quotaDraftGoes', 'writingInBox', 'partlySentFromBox', 'quotaPaneHold', 'quotaQuestionGoes', 'quotaAnswerBegun', 'quotaQuestionUntouched', 'limitStoppedCli', 'limitOnlyRead', 'paneLimitEndedAt', 'paneUserInterruptedAt', 'noteLimitStopped', 'parkedOnResumeMenu', 'switchStaysPut', 'switchDraft', 'unsentOnCli', 'switchTurnOpen', 'switchQuestionOpen',
  'panesOnCli', 'paneBackgroundTaskIds', 'rebuildCarrying', 'takeSwitchCarry', 'restoreSwitchCarry', 'paneTakesDraft', 'keepCarriedDraft']

function appFunctions(names: string[], scope: Record<string, unknown>) {
  const helpers = appHelpers.filter((name) => !names.includes(name) && !(name in scope))
  const selected = ast.statements.filter((node) => ts.isFunctionDeclaration(node) && (names.includes(node.name?.text ?? '') || helpers.includes(node.name?.text ?? '')))
  const missing = names.filter((name) => !selected.some((node) => (node as ts.FunctionDeclaration).name?.text === name))
  if (missing.some((name) => !['paneQuotaReading', 'verifiedHotSwitchedPanes'].includes(name))) throw new Error('Missing App quota/loop declaration')
  const js = ts.transpileModule(selected.map((node) => node.getText(ast)).join('\n'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  return new Function(...Object.keys({ ...appDefaults, ...scope }), `${js}\nreturn { ${names.filter((name) => !missing.includes(name)).join(',')} }`)(...Object.values({ ...appDefaults, ...scope })) as Record<string, (...args: any[]) => any>
}

function backendHandler(event: string, scope: Record<string, unknown>, nth = 0) {
  const registration = ast.statements.filter((node) => ts.isExpressionStatement(node) && ts.isCallExpression(node.expression) &&
    node.expression.expression.getText(ast) === 'backend.on' && node.expression.arguments[0]?.getText(ast) === `'${event}'`)[nth] as ts.ExpressionStatement
  const callback = (registration.expression as ts.CallExpression).arguments[1]
  const js = ts.transpileModule(`const handler = ${callback.getText(ast)}`, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  return new Function(...Object.keys({ ...appDefaults, ...scope }), `${js}\nreturn handler`)(...Object.values({ ...appDefaults, ...scope })) as (payload: unknown) => void
}

function quotaCommitHandler(scope: Record<string, unknown>) {
  const registration = ast.statements.find((node) => ts.isExpressionStatement(node) && ts.isCallExpression(node.expression) &&
    node.expression.expression.getText(ast) === 'quotaFailover.initQuotaFailover') as ts.ExpressionStatement
  const hooks = (registration.expression as ts.CallExpression).arguments[1] as ts.ObjectLiteralExpression
  const callback = (hooks.properties.find((node) => node.name?.getText(ast) === 'onSwitchCommitted') as ts.PropertyAssignment).initializer
  const js = ts.transpileModule(`const handler = ${callback.getText(ast)}`, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  return new Function(...Object.keys({ ...appDefaults, ...scope }), `${js}\nreturn handler`)(...Object.values({ ...appDefaults, ...scope })) as (payload: unknown) => void
}

/** Scope for loopResumesAfterFailover: the opt-in setting and the policy. */
function loopFailoverScope(enabled: boolean, mode = 'auto') {
  return {
    settingsGet: (key: string, fallback: unknown) => (key === LOOP_FAILOVER_RESUME_SETTING_KEY ? enabled : fallback),
    LOOP_FAILOVER_RESUME_SETTING_KEY, shouldResumeLoopAfterFailover, loopFailoverResumeStep,
    quotaFailover: { state: { value: { policy: { mode } } }, paneHeldBack: () => false },
  }
}

function harness(opts: { loopFailoverResume?: boolean } = {}) {
  const now = Date.now()
  const panes = ref([{
    id: 'p1', agentKey: 'claude', loopActive: true, loopWaitUntil: now + 5000 as number | null,
    usageLimitAt: now as number | null, usageLimitUntil: now + 5000 as number | null,
    quotaGateIncidentId: 'inc' as string | null, resumeContinueAvailable: false,
  }])
  const pane = panes.value[0]
  const watchers = new Map<string, Record<string, any>>()
  const acquire = vi.fn(async () => {})
  const inject = vi.fn(async (_id: string, _text: string, _label: string, _newlines: boolean, abort?: () => boolean) => {
    if (abort?.()) return false
    pane.resumeContinueAvailable = false
    return true
  })
  const scope = {
    panes, paneRefs: { p1: { displayStatus: 'idle', cleanBuffer: '' } },
    paneHealthWatchers: new Map(), paneCleanBytes: () => 0, usageFor: () => undefined,
    stopLoopLimitWatcher: vi.fn(), loopLimitWatchers: watchers, LOOP_LIMIT_POLL_MS: 5000,
    loopStallVerdict, loopContinueReady, loopSettleMs, loopWaitingOnSubagents, loopBackoffMs,
    loopInjectFailures, LOOP_INJECT_FAIL_LIMIT,
    stopLoopSpinning: vi.fn(), panePendingSubagents: new Map(),
    paneTurnCompleteAt: new Map([['p1', now - 10000]]), paneLastWorkingAt: new Map([['p1', now - 20000]]),
    VENDORS_WITHOUT_TURN_END: new Set(), TURN_COMPLETE_SETTLE_MS: 2000,
    loopGen: new Map([['p1', 1]]), acquireInjectionSlot: acquire, releaseInjectionSlot: vi.fn(),
    injectPane: inject, withLoopDoneInstruction: (s: string) => s, loopResumeTextFor: () => 'continue',
    setLoopEstimate: vi.fn(), armLoopTurn: vi.fn(), stopLoopComplete: vi.fn(),
    continueInFlight: new Set(), messagingHoldKey: () => null,
    LOOP_RESUME_SETTING_KEY: 'loop-resume', DEFAULT_LOOP_RESUME: 'continue',
    loopFailoverResumeArmed: new Map<string, number>(),
    leaveLimitMenuAndResume, AWAITING_SCREEN_LINES: 40,
    backend: { send: vi.fn(async () => ({})) },
    notifyRestore: { toast: vi.fn() }, i18n: { global: { t: (key: string) => key } },
    ...loopFailoverScope(!!opts.loopFailoverResume),
  }
  const fns = appFunctions(names, scope)
  fns.startLoopLimitWatcher('p1')
  watchers.get('p1')!.armedAt = now - 30000
  const commit = quotaCommitHandler({ ...scope, ...fns })
  return { pane, fns, watchers, acquire, inject, commit, armed: scope.loopFailoverResumeArmed, scope }
}

const hotCommit = { agentKey: 'claude', incidentId: 'inc', switchMode: 'hot', restartStrategy: 'none', state: 'committed', toSlotId: 'b', panes: [{ paneId: 'p1' }] }

describe('loop resume after an automatic failover switch (opt-in)', () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date('2026-09-21T10:01:00Z')) })
  afterEach(() => { vi.clearAllTimers(); vi.useRealTimers() })

  it('resumes the loop once the switch clears the flag, with no Continue button', async () => {
    const h = harness({ loopFailoverResume: true })
    h.commit(hotCommit)
    expect(h.pane.resumeContinueAvailable).toBe(false)
    h.fns.clearPaneUsageLimit(h.pane, 'account-switch', true, { resumeLoop: false })
    expect(h.pane.resumeContinueAvailable).toBe(false)
    await vi.advanceTimersByTimeAsync(5000)
    expect(h.inject).toHaveBeenCalledTimes(1)
    expect(h.inject.mock.calls[0][2]).toBe('loop-failover-resume')
    expect(h.pane.loopWaitUntil).toBeNull()
    expect(h.pane.resumeContinueAvailable).toBe(false)
    expect(h.armed.has('p1')).toBe(false)
  })

  it('says what the switch cut off in its own message, and keeps it when that did not go in', async () => {
    const h = harness({ loopFailoverResume: true })
    const paneContinues = createPaneContinueRegistry()
    const fns = appFunctions(['fireLoopResume', 'resumeLoopAfterFailover'], { ...h.scope, paneContinues })
    const cut = { draft: null, question: false, background: ['bash-1'], inTurn: false }
    paneContinues.arm('p1', 'bash-1 was stopped', 0)
    paneContinues.describe('p1', false, cut)
    h.inject.mockResolvedValueOnce(false)
    await fns.resumeLoopAfterFailover('p1')
    expect([paneContinues.text('p1'), paneContinues.carry('p1'), paneContinues.atLimit('p1')]).toEqual(['bash-1 was stopped', cut, false])
    await fns.resumeLoopAfterFailover('p1')
    expect(h.inject.mock.calls.map((call) => call[1])).toEqual(['bash-1 was stopped\ncontinue', 'bash-1 was stopped\ncontinue'])
    expect(paneContinues.has('p1')).toBe(false)
  })

  it.each([
    ['the loop is turned off', (h: ReturnType<typeof harness>) => { h.pane.loopActive = false }, 'p1'],
    ['the pane is restarted', (_h: ReturnType<typeof harness>, owed: ReturnType<typeof createPaneContinueRegistry>) => owed.rekey('p1', 'p2', 1), 'p2'],
  ])('what the switch cut off is still owed when %s before that message went in', async (_what, meanwhile, to) => {
    const h = harness({ loopFailoverResume: true })
    const paneContinues = createPaneContinueRegistry()
    const fns = appFunctions(['fireLoopResume', 'resumeLoopAfterFailover'], { ...h.scope, paneContinues })
    paneContinues.arm('p1', 'bash-1 was stopped', 0)
    h.inject.mockImplementationOnce(async () => { meanwhile(h, paneContinues); return false })
    await fns.resumeLoopAfterFailover('p1')
    expect(paneContinues.lend(to)?.text).toBe('bash-1 was stopped')
  })

  it('does not resume into a dialog that opened while it waited its turn, and offers Continue', async () => {
    const h = harness({ loopFailoverResume: true })
    let dialog = false
    const fns = appFunctions(['fireLoopResume', 'resumeLoopAfterFailover'], {
      ...h.scope, userDialogShown: () => dialog, acquireInjectionSlot: async () => { dialog = true },
    })
    await fns.resumeLoopAfterFailover('p1')
    expect(h.inject).not.toHaveBeenCalled()
    expect(h.pane.resumeContinueAvailable).toBe(true)
  })

  it('does not resume while the exhausted flag is still lit', async () => {
    const h = harness({ loopFailoverResume: true })
    h.commit(hotCommit)
    await vi.advanceTimersByTimeAsync(10000)
    expect(h.inject).not.toHaveBeenCalled()
    expect(h.armed.has('p1')).toBe(true)
  })

  it('falls back to the Continue button when the switch never settles', async () => {
    const h = harness({ loopFailoverResume: true })
    h.commit(hotCommit)
    await vi.advanceTimersByTimeAsync(LOOP_FAILOVER_RESUME_TIMEOUT_MS + 5000)
    expect(h.inject).not.toHaveBeenCalled()
    expect(h.pane.resumeContinueAvailable).toBe(true)
    expect(h.armed.has('p1')).toBe(false)
  })

  it('restores the parked wait and offers Continue when the resume cannot be typed', async () => {
    const h = harness({ loopFailoverResume: true })
    const parked = h.pane.loopWaitUntil
    h.inject.mockResolvedValueOnce(false)
    h.commit(hotCommit)
    h.fns.clearPaneUsageLimit(h.pane, 'account-switch', true, { resumeLoop: false })
    await vi.advanceTimersByTimeAsync(5000)
    expect(h.inject).toHaveBeenCalledTimes(1)
    expect(h.pane.loopWaitUntil).toBe(parked)
    expect(h.pane.resumeContinueAvailable).toBe(true)
  })

  it('keeps the existing Continue offer when the setting is off', async () => {
    const h = harness()
    h.commit(hotCommit)
    expect(h.pane.resumeContinueAvailable).toBe(true)
    h.fns.clearPaneUsageLimit(h.pane, 'account-switch', true, { resumeLoop: false })
    await vi.advanceTimersByTimeAsync(10000)
    expect(h.inject).not.toHaveBeenCalled()
    expect(h.armed.size).toBe(0)
  })
})

const LIMIT_MENU = [
  "You've hit your limit · resets 12pm (Asia/Taipei)",
  ' What do you want to do?',
  ' ❯ 1. Stop and wait for limit to reset',
  '   2. Wait here, then continue automatically at Oct 16 at 12pm',
  '   3. Switch to usage credits',
  ' Enter to confirm · Esc to cancel',
].join('\n')

/** A pane parked on Claude's limit menu; the menu goes once a key is written. */
function onLimitMenu(h: ReturnType<typeof harness>, loopActive: boolean) {
  Object.assign(h.pane, { realized: true, loopActive })
  let screen = LIMIT_MENU
  const send = h.scope.backend.send as ReturnType<typeof vi.fn>
  send.mockImplementation(async () => { screen = '> ' ; return {} })
  Object.assign(h.scope.paneRefs.p1, { sessionId: 'term-1', readScreenTail: () => screen })
  return send
}

describe('leaving the limit menu after a hot switch', () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date('2026-09-21T10:01:00Z')) })
  afterEach(() => { vi.clearAllTimers(); vi.useRealTimers() })

  it('leaves the menu with Esc and continues the task', async () => {
    const h = harness()
    const send = onLimitMenu(h, false)
    h.commit(hotCommit)
    await vi.advanceTimersByTimeAsync(2000)
    expect(send).toHaveBeenCalledWith('terminal.input', { terminal_session_id: 'term-1', data: '\x1b' })
    expect(h.inject).toHaveBeenCalledTimes(1)
    expect(h.inject.mock.calls[0].slice(1, 3)).toEqual(['continue', 'failover-continue'])
  })

  it('a loop pane only leaves the menu; its own resume carries on', async () => {
    const h = harness()
    const send = onLimitMenu(h, true)
    h.commit(hotCommit)
    await vi.advanceTimersByTimeAsync(2000)
    expect(send).toHaveBeenCalledTimes(1)
    expect(h.inject).not.toHaveBeenCalled()
  })

  it('leaves a pane alone when the account it moved to needs a sign-in', async () => {
    const h = harness()
    const send = onLimitMenu(h, false)
    h.commit({ ...hotCommit, needsLogin: true })
    await vi.advanceTimersByTimeAsync(2000)
    expect(send).not.toHaveBeenCalled()
    expect(h.inject).not.toHaveBeenCalled()
  })

  it('names each pane the swap could not reach', () => {
    const h = harness()
    Object.assign(h.pane, { realized: true, customName: 'env pane' })
    h.commit({ ...hotCommit, panes: [], overriddenPanes: ['p1'] })
    expect(h.scope.notifyRestore.toast).toHaveBeenCalledWith('announce.quota.pane-not-switched', { type: 'error' })
  })
})

describe('App quota failover loop consumers', () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date('2026-09-21T10:01:00Z')) })
  afterEach(() => { vi.clearAllTimers(); vi.useRealTimers() })

  it('keeps the old reset deadline parked after a failover clears the badge', async () => {
    const h = harness()
    h.fns.clearPaneUsageLimit(h.pane, 'account-switch', true, { resumeLoop: false })
    expect(h.pane.resumeContinueAvailable).toBe(true)
    await vi.advanceTimersByTimeAsync(10000)
    expect(h.inject).not.toHaveBeenCalled()
    expect(h.pane.loopWaitUntil).not.toBeNull()
  })

  it('keeps an unknown-reset loop parked after clearing its badge', async () => {
    const h = harness()
    h.pane.loopWaitUntil = null
    h.pane.usageLimitUntil = null
    h.fns.clearPaneUsageLimit(h.pane, 'account-switch', true, { resumeLoop: false })
    await vi.advanceTimersByTimeAsync(5000)
    expect(h.inject).not.toHaveBeenCalled()
    expect(h.pane.resumeContinueAvailable).toBe(true)
  })

  it('verification alone does not accept the manual continue offer', async () => {
    const h = harness()
    h.fns.clearPaneUsageLimit(h.pane, 'account-switch', true, { resumeLoop: false })
    h.pane.quotaGateIncidentId = null
    await vi.advanceTimersByTimeAsync(10000)
    expect(h.inject).not.toHaveBeenCalled()
  })

  it.each(['fireLoopResume', 'fireLoopContinue'])('%s guards its own injection entrypoint', async (name) => {
    const h = harness()
    await h.fns[name]('p1', 'loop-resume')
    expect(h.acquire).not.toHaveBeenCalled()
    expect(h.inject).not.toHaveBeenCalled()
  })

  it.each(['fireLoopResume', 'fireLoopContinue'])('%s rechecks a commit received while awaiting the injection slot', async (name) => {
    const h = harness()
    h.pane.quotaGateIncidentId = null
    let release!: () => void
    h.acquire.mockImplementationOnce(() => new Promise<void>((r) => { release = r }))
    const pending = h.fns[name]('p1', 'loop-resume')
    h.pane.quotaGateIncidentId = 'new-incident'
    h.pane.resumeContinueAvailable = true
    release()
    await pending
    expect(h.inject).not.toHaveBeenCalled()
  })

  it.each(['fireLoopResume', 'fireLoopContinue'])('%s cancels a delayed submit when a commit arrives during injection', async (name) => {
    const h = harness()
    h.pane.quotaGateIncidentId = null
    h.inject.mockImplementationOnce(async (_id, _text, _label, _newlines, abort) => {
      expect(abort?.()).toBe(false)
      h.pane.quotaGateIncidentId = 'new-incident'
      expect(abort?.()).toBe(true)
      return false
    })
    await h.fns[name]('p1', 'loop-resume')
    expect(h.inject).toHaveBeenCalledTimes(1)
  })

  it.each(['fireLoopResume', 'fireLoopContinue'])('%s still continues a normal loop with no failover hold', async (name) => {
    const h = harness()
    h.pane.quotaGateIncidentId = null
    await h.fns[name]('p1', 'loop-resume')
    expect(h.inject).toHaveBeenCalledTimes(1)
  })

  it('a user resume-now action can retry while recovery is still unverified', async () => {
    const h = harness()
    h.pane.resumeContinueAvailable = true
    h.fns.resumeLoopNow('p1')
    await Promise.resolve()
    expect(h.inject).toHaveBeenCalledTimes(1)
    expect(h.pane.quotaGateIncidentId).toBe('inc')
  })

  it('the manual continue button can retry while keeping the pipeline gate until proof', async () => {
    const h = harness()
    h.pane.resumeContinueAvailable = true
    await h.fns.continueRestoredPane('p1')
    expect(h.inject).toHaveBeenCalledWith('p1', 'continue', 'continue-button', true)
    expect(h.pane.quotaGateIncidentId).toBe('inc')
  })

  it('a manual account switch preserves its immediate loop resume', async () => {
    const h = harness()
    h.pane.resumeContinueAvailable = true
    h.fns.clearPaneUsageLimits('claude', 'other', { resumeLoop: true })
    await Promise.resolve()
    expect(h.inject).toHaveBeenCalledTimes(1)
  })

  it('explicit badge dismissal preserves its immediate loop resume', async () => {
    const h = harness()
    h.pane.resumeContinueAvailable = true
    h.fns.dismissPaneUsageLimit('p1')
    await Promise.resolve()
    expect(h.inject).toHaveBeenCalledTimes(1)
  })
})


describe('App quota reading consumers and gate authority', () => {
  const now = Date.parse('2026-09-21T12:00:00Z')
  function reading(agentKey = 'claude', windows = [
    { kind: 'session', usedPercent: 10, label: '5h', resetsAt: null },
    { kind: 'weekly', usedPercent: 20, label: '7d', resetsAt: null },
  ]): UsageSnapshot {
    return { provider: agentKey, status: 'ok', planType: null, error: null, fetchedAt: new Date(now).toISOString(), windows }
  }
  function consumer(snapshot: UsageSnapshot | undefined, profileId: string | null | undefined = 'slot-a') {
    const pane = { id: 'p1', agentKey: snapshot?.provider ?? 'claude', profileId: profileId as string | null | undefined, workspacePath: '/ws', usageLimitAt: null as number | null, quotaGateIncidentId: 'inc' as string | null }
    const report = vi.fn(async () => null)
    const clear = vi.fn()
    const release = vi.fn()
    const account = vi.fn((_agent: string, slot: string | null) => slot === 'slot-a' || slot === null || slot === '__default__' ? snapshot : undefined)
    const fns = appFunctions(['paneQuotaReading', 'raiseFromQuotaReading', 'checkPaneUsageLimit', 'releaseQuotaGate'], {
      panes: ref([pane]), accountUsageFor: account, usageFor: () => reading(),
      readingIsCurrent, judgeReading, quotaSemanticsFor, LIMIT_RESET_BUFFER_MS,
      hasHeadlineHeadroom, exhaustedWindow, usageResumeAt, cliProfilesApi: { defaultProfileId: () => 'slot-a' },
      isDismissedUsageLimit: () => false, quotaFailover: { report }, dropRepaintedLimit: vi.fn(),
      clearPaneUsageLimit: clear, usageLimitDue, unseenTail: (s: string) => s,
      detectUsageLimit, QUOTA_READING_VETO, PANE_HEALTH_TAIL_CHARS: 2000,
      releaseExhaustedPin: release,
    })
    return { pane, report, clear, account, release, fns }
  }
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(now) })
  afterEach(() => vi.useRealTimers())

  it.each([
    ['cursor', { kind: 'cycle', usedPercent: 100 }],
    ['kilo', { kind: 'credits', balance: 0 }],
    ['pi', { kind: 'credits', limit: 100, usage: 100 }],
  ])('reports %s exhaustion from its declared hard window with no text', (agentKey, window) => {
    const snap = reading(agentKey as string, [{ ...window, label: 'Quota', resetsAt: '2026-09-22T00:00:00Z' }] as never)
    const h = consumer(snap)
    h.fns.checkPaneUsageLimit(h.pane, '', 0, {})
    expect(h.report).toHaveBeenCalledWith(expect.objectContaining({ agentKey, source: 'usage-window', windowKind: window.kind }))
    expect(h.pane.usageLimitAt).toBe(now)
    // A pane fixed to the spent account is offered back to the live login.
    expect(h.release).toHaveBeenCalledWith(h.pane)
    expect(h.pane.quotaGateIncidentId).toBe('inc')
  })

  it.each([
    ['pi', { kind: 'credits', usage: 4, limit: 10 }],
    ['kilo', { kind: 'credits', balance: 3 }],
  ])('accepts current raw %s headroom only for a normal badge', (agentKey, window) => {
    const h = consumer(reading(agentKey as string, [{ ...window, label: 'Credits', resetsAt: null }] as never))
    h.pane.usageLimitAt = now
    h.fns.checkPaneUsageLimit(h.pane, '', 0, {})
    expect(h.clear).toHaveBeenCalledTimes(1)
    expect(h.pane.quotaGateIncidentId).toBe('inc')
  })

  it.each([
    { usage: Number.NaN, limit: 10 }, { usage: 10, limit: null }, { balance: Number.NaN },
    { usage: -1, limit: 10 }, { usedPercent: -1, limit: 10 },
  ])('unknown/nonfinite raw credits neither clear nor report: %s', (window) => {
    const h = consumer(reading('pi', [{ kind: 'credits', ...window, label: 'Credits', resetsAt: null }] as never))
    h.fns.checkPaneUsageLimit(h.pane, '', 0, {})
    expect(h.report).not.toHaveBeenCalled()
    h.pane.usageLimitAt = now
    h.fns.checkPaneUsageLimit(h.pane, '', 0, {})
    expect(h.clear).not.toHaveBeenCalled()
    expect(h.pane.quotaGateIncidentId).toBe('inc')
  })

  it.each(['missing-weekly', 'stale', 'refreshPending', 'expired-window', 'reset-passed', 'wrong-slot', 'unknown-slot', 'missing-slot'])('%s is not evidence to clear the badge or failover gate', (invalid) => {
    const snap = reading()
    if (invalid === 'missing-weekly') snap.windows.pop()
    if (invalid === 'stale') snap.stale = true
    if (invalid === 'refreshPending') snap.refreshPending = true
    if (invalid === 'expired-window') snap.windows[1].expired = true
    if (invalid === 'reset-passed') snap.windows[1].resetsAt = new Date(now - 1).toISOString()
    const h = consumer(invalid === 'missing-slot' ? undefined : snap, invalid === 'wrong-slot' ? 'old-slot' : 'slot-a')
    if (invalid === 'unknown-slot') h.pane.profileId = undefined
    h.pane.usageLimitAt = now
    h.fns.checkPaneUsageLimit(h.pane, '', 0, {})
    expect(h.clear).not.toHaveBeenCalled()
    expect(h.pane.quotaGateIncidentId).toBe('inc')
    expect(h.report).not.toHaveBeenCalled()
  })

  it.each([null, '__default__'])('addresses an explicit default slot %s without substituting the active account', (slot) => {
    const h = consumer(reading(), slot)
    h.pane.usageLimitAt = now
    h.fns.checkPaneUsageLimit(h.pane, '', 0, {})
    expect(h.account).toHaveBeenCalledWith('claude', slot)
    expect(h.clear).toHaveBeenCalledWith(h.pane, 'quota-back', false)
  })

  it('complete current headroom clears a normal badge, while only validated ready releases the failover gate', () => {
    const h = consumer(reading())
    h.pane.usageLimitAt = now
    h.fns.checkPaneUsageLimit(h.pane, '', 0, {})
    expect(h.clear).toHaveBeenCalledWith(h.pane, 'quota-back', false)
    expect(h.pane.quotaGateIncidentId).toBe('inc')
    h.fns.releaseQuotaGate('unrelated-incident')
    expect(h.pane.quotaGateIncidentId).toBe('inc')
    h.fns.releaseQuotaGate('inc')
    // release uses reactive pane references; the actual consumer shares them.
    expect(h.pane.quotaGateIncidentId).toBeNull()
    h.pane.usageLimitAt = null
    h.fns.checkPaneUsageLimit(h.pane, '', 0, {})
    expect(h.report).not.toHaveBeenCalled()
  })

  it.each(['network error ECONNRESET', 'context window exceeded', 'please run /login', 'payment required', 'rate limit exceeded'])('does not report non-quota failure: %s', (text) => {
    const h = consumer(undefined)
    h.pane.quotaGateIncidentId = null
    h.fns.checkPaneUsageLimit(h.pane, text, text.length, { limitBaseline: 0 })
    expect(h.report).not.toHaveBeenCalled()
    expect(h.pane.usageLimitAt).toBeNull()
  })

  it('a retained old pane cannot borrow the new conversation account reading', () => {
    const snap = reading('cursor', [{ kind: 'cycle', usedPercent: 100, label: 'Cycle', resetsAt: null }])
    const retained = consumer(snap, 'old-slot')
    retained.fns.checkPaneUsageLimit(retained.pane, '', 0, {})
    expect(retained.report).not.toHaveBeenCalled()
    const fresh = consumer(snap, 'slot-a')
    fresh.fns.checkPaneUsageLimit(fresh.pane, '', 0, {})
    expect(fresh.report).toHaveBeenCalledTimes(1)
  })
})


function restartScope(interrupted: Array<[string, string]> = []) {
  return {
    failoverInterruptedPanes: new Map(interrupted),
    shouldContinueAfterFailoverRestart,
    armFailoverContinue: vi.fn(),
    carryLimitDismissal: vi.fn(),
    sendUnreadReplies: vi.fn(async () => {}),
    paneHealthWatchers: new Map<string, { dismissedLimitUntil: number | null }>(),
    accountFollow: { has: () => false },
  }
}

const LIMIT_MENU_SCREEN = [
  "  ⎿  You've hit your weekly limit · resets Dec 5 at 9pm (Asia/Taipei)",
  ' What do you want to do?',
  ' ❯ 1. Stop and wait for limit to reset',
  '   2. Wait here, then continue automatically at Dec 5 at 9pm',
  '   3. Switch to usage credits',
  ' Enter to confirm · Esc to cancel',
].join('\n')
const PERMISSION_SCREEN = [
  ' Do you want to make this edit to app.ts?',
  ' ❯ 1. Yes',
  '   2. No, and tell Claude what to do differently (esc)',
].join('\n')

describe('App quota readiness on the limit menu', () => {
  function readiness(screen: string, opts: { status: string, hold: string | null, limitAt: number | null, onDisk?: boolean, gone?: string, seenAt?: number | null, readingLit?: boolean, errored?: boolean, erroredLongAgo?: boolean, erroredAt?: number, restored?: { limitEndedAt: number, interruptedAt: number }, activeAt?: number, endedAt?: number, interruptedAt?: number }) {
    const pane = { id: 'p1', realized: true, agentKey: 'claude', workspacePath: '/ws', usageLimitAt: opts.limitAt, usageLimitSeenAt: opts.seenAt ?? null }
    const scope = {
      panes: ref([pane]),
      paneRefs: { p1: { displayStatus: opts.status, readScreenTail: () => screen } },
      AWAITING_SCREEN_LINES: 25,
      paneParkedOnLimitMenu,
      failoverInterruptedPanes: new Map<string, string>(),
      messagingHoldKey: () => opts.hold,
      paneResumeSessionId: () => 'sess-1',
      agentPaneName: () => 'Review',
      agentSpecs: [{ agentKey: 'claude', resumeArgs: ['--resume'] }],
      paneCanRebuild: () => true,
      canResumeSession: async (_agent: string, _ws: string, sid: string) => sid !== opts.gone && (opts.onDisk ?? true),
      // As raiseFromQuotaReading leaves it: the flag lit by the account's reading.
      paneHealthWatchers: new Map(opts.readingLit ? [['p1', { readingLitAt: opts.limitAt,
        erroredTurn: opts.erroredLongAgo || opts.erroredAt ? { at: opts.erroredAt ?? (opts.limitAt ?? 0) - 3_600_000, slot: 'acct-old', text: '' } : null }]] : []),
      // What a relaunched window read back from the pane's record.
      paneRestoredTurnEnds: new Map(opts.restored ? [['p1', opts.restored]] : []),
      checkPaneUsageLimit: vi.fn(),
      paneCleanBytes: () => 0,
      limitMenuShown: () => screenShowsLimitMenu(screen),
      limitBackedByErroredTurn: () => opts.errored === true,
      paneLastActiveAt: new Map(opts.activeAt ? [['p1', opts.activeAt]] : []),
      paneTurnCompleteAt: new Map(opts.endedAt ? [['p1', opts.endedAt]] : []),
      paneTurnInterruptedAt: new Map(opts.interruptedAt ? [['p1', opts.interruptedAt]] : []),
    }
    const fns = appFunctions(['quotaPaneReadiness', 'judgeQuotaPaneReadiness', 'freePickedSession', 'conversationHolder', 'forgetFailoverInterrupted', 'checkUsageLimitOnce'], scope)
    return {
      run: (tx = 'tx-1') => fns.quotaPaneReadiness('p1', { needsResume: true, transactionId: tx }),
      forget: (tx: string) => fns.forgetFailoverInterrupted(tx),
      interrupted: scope.failoverInterruptedPanes,
      pane,
      panes: scope.panes,
    }
  }

  it('a pane parked on the limit menu is ready for a restart, and is noted as interrupted', async () => {
    const r = readiness(LIMIT_MENU_SCREEN, { status: 'running', hold: 'mid-turn', limitAt: Date.now() })
    expect(await r.run()).toEqual({ ready: true, sessionId: 'sess-1', resumable: true })
    expect(r.interrupted.get('p1')).toBe('tx-1')
  })

  it('names the conversation the user picked: the restart goes there', async () => {
    const r = readiness(LIMIT_MENU_SCREEN, { status: 'running', hold: 'mid-turn', limitAt: Date.now() })
    Object.assign(r.pane, { chosenSessionId: 'picked' })
    expect(await r.run()).toEqual({ ready: true, sessionId: 'picked', resumable: true })
    // Opened in another pane meanwhile: the restart stays on the pane's own.
    r.panes.value.push({ ...r.pane, id: 'p2' })
    expect(await r.run()).toEqual({ ready: true, sessionId: 'sess-1', resumable: true })
  })

  it('is not ready when the picked conversation is gone from disk, though its own is there', async () => {
    const r = readiness(LIMIT_MENU_SCREEN, { status: 'running', hold: 'mid-turn', limitAt: Date.now(), gone: 'picked' })
    Object.assign(r.pane, { chosenSessionId: 'picked' })
    expect(await r.run()).toEqual({ ready: false, reason: 'session-drifted' })
  })

  it('a limit hit long ago (flag no longer lit) leaves no mark, whatever usageLimitSeenAt says', async () => {
    const r = readiness('', { status: 'idle', hold: null, limitAt: null, seenAt: Date.now() - 86_400_000 })
    expect((await r.run()).ready).toBe(true)
    expect(r.interrupted.size).toBe(0)
  })

  describe('a flag only the account\'s reading lit', () => {
    it('leaves no mark on a pane that was idle: it is not told to carry on', async () => {
      const r = readiness('', { status: 'idle', hold: null, limitAt: Date.now(), readingLit: true })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.size).toBe(0)
    })

    it('leaves no mark on one whose last turn had ended before the flag was lit', async () => {
      const lit = Date.now()
      const r = readiness('', { status: 'idle', hold: null, limitAt: lit, readingLit: true, activeAt: lit - 60_000, endedAt: lit - 50_000 })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.size).toBe(0)
    })

    it.each([['before', -5_000], ['after', 5_000]])('leaves no mark on a pane whose turn the user interrupted %s the flag was lit', async (_when, at) => {
      const lit = Date.now()
      const r = readiness('', { status: 'idle', hold: null, limitAt: lit, readingLit: true, activeAt: lit + at, interruptedAt: lit + at })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.size).toBe(0)
    })

    it('still marks a pane that went on after the user interrupted it', async () => {
      const lit = Date.now()
      const r = readiness('', { status: 'idle', hold: null, limitAt: lit, readingLit: true, activeAt: lit + 5_000, interruptedAt: lit - 5_000 })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.get('p1')).toBe('tx-1')
    })

    it('still marks a pane whose last turn a limit ended an hour before, on another account, and that did nothing since', async () => {
      const lit = Date.now()
      const r = readiness('', { status: 'idle', hold: null, limitAt: lit, readingLit: true, erroredLongAgo: true, activeAt: lit - 3_700_000, endedAt: lit - 3_600_000 })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.get('p1')).toBe('tx-1')
    })

    // The one exception goes first: what the user stopped by hand is not
    // started again, a turn begun after the limit included (12-28).
    it.each([['its log still says so', true], ['its log is too old to say so', false]])('leaves no mark on a pane the limit stopped, whose later turn the user interrupted (%s)', async (_what, errored) => {
      const lit = Date.now()
      const r = readiness('', { status: 'idle', hold: null, limitAt: lit, readingLit: true, errored, erroredAt: lit - 600_000, activeAt: lit - 60_000, interruptedAt: lit - 60_000 })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.size).toBe(0)
    })

    it('still marks a pane the user interrupted before the limit ended a later turn of it', async () => {
      const lit = Date.now()
      const r = readiness('', { status: 'idle', hold: null, limitAt: lit, readingLit: true, erroredAt: lit - 60_000, activeAt: lit - 600_000, interruptedAt: lit - 600_000 })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.get('p1')).toBe('tx-1')
    })

    it('still marks that pane when it is on the limit menu now', async () => {
      const lit = Date.now()
      const r = readiness(LIMIT_MENU_SCREEN, { status: 'running', hold: 'mid-turn', limitAt: lit, readingLit: true, erroredAt: lit - 600_000, activeAt: lit - 60_000, interruptedAt: lit - 60_000 })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.get('p1')).toBe('tx-1')
    })

    // A relaunched or reloaded window: its clocks and its record of the limit
    // start empty, and the pane's record says how its last turn ended.
    it('still marks a pane whose record says a limit ended its last turn before the window came back', async () => {
      const lit = Date.now()
      const r = readiness('', { status: 'idle', hold: null, limitAt: lit, readingLit: true, restored: { limitEndedAt: lit - 7_200_000, interruptedAt: 0 } })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.get('p1')).toBe('tx-1')
    })

    it.each([
      ['had finished', { limitEndedAt: 0, interruptedAt: 0 }],
      ['was stopped by the user', { limitEndedAt: 0, interruptedAt: -7_200_000 }],
      ['was stopped by the user after the limit ended an earlier turn', { limitEndedAt: -7_200_000, interruptedAt: -3_600_000 }],
    ])('leaves no mark on a pane whose record says it %s', async (_what, at) => {
      const lit = Date.now()
      const r = readiness('', { status: 'idle', hold: null, limitAt: lit, readingLit: true,
        restored: { limitEndedAt: at.limitEndedAt && lit + at.limitEndedAt, interruptedAt: at.interruptedAt && lit + at.interruptedAt } })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.size).toBe(0)
    })

    it('still marks a pane the record says the user stopped, that has gone on since', async () => {
      const lit = Date.now()
      const r = readiness('', { status: 'idle', hold: null, limitAt: lit, readingLit: true, activeAt: lit - 5_000, restored: { limitEndedAt: 0, interruptedAt: lit - 7_200_000 } })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.get('p1')).toBe('tx-1')
    })

    // Nothing left to read of the limit that stopped them: not its turn's end,
    // not its words on screen, not its menu. They are still told to carry on.
    it.each([
      ['was in a turn when the flag was lit', { activeAt: -5_000, endedAt: -60_000 }],
      ['was in a turn that never had an end', { activeAt: -5_000 }],
      ['was at work after the flag was lit', { activeAt: 5_000, endedAt: -60_000 }],
      ['ended a turn after the flag was lit', { activeAt: 5_000, endedAt: 6_000 }],
    ] as Array<[string, { activeAt: number; endedAt?: number }]>)('still marks a pane that %s', async (_what, at) => {
      const lit = Date.now()
      const r = readiness('', { status: 'idle', hold: null, limitAt: lit, readingLit: true, activeAt: lit + at.activeAt, ...(at.endedAt ? { endedAt: lit + at.endedAt } : {}) })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.get('p1')).toBe('tx-1')
    })

    it('still marks a pane on the limit menu', async () => {
      const r = readiness(LIMIT_MENU_SCREEN, { status: 'running', hold: 'mid-turn', limitAt: Date.now(), readingLit: true })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.get('p1')).toBe('tx-1')
    })

    it('still marks a pane whose turn the limit ended', async () => {
      const r = readiness('', { status: 'idle', hold: null, limitAt: Date.now(), readingLit: true, errored: true })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.get('p1')).toBe('tx-1')
    })

    it('a flag the pane\'s own words lit marks it as before, whatever its screen shows now', async () => {
      const r = readiness('', { status: 'idle', hold: null, limitAt: Date.now() })
      expect((await r.run()).ready).toBe(true)
      expect(r.interrupted.get('p1')).toBe('tx-1')
    })
  })

  it('a pane that is not ready leaves no mark, and clears an older one', async () => {
    const r = readiness(LIMIT_MENU_SCREEN, { status: 'running', hold: 'mid-turn', limitAt: Date.now(), onDisk: false })
    r.interrupted.set('p1', 'tx-0')
    expect(await r.run()).toEqual({ ready: false, reason: 'session-drifted' }) // left behind, the others switch
    expect(r.interrupted.size).toBe(0)
  })

  it('the mark goes when its transaction ends, committed or withdrawn', async () => {
    const r = readiness(LIMIT_MENU_SCREEN, { status: 'running', hold: 'mid-turn', limitAt: Date.now() })
    await r.run('tx-1')
    r.forget('tx-other')
    expect(r.interrupted.get('p1')).toBe('tx-1')
    r.forget('tx-1')
    expect(r.interrupted.size).toBe(0)
  })

  it('a permission prompt under a lit limit badge is never taken for the menu', async () => {
    // The answer is unchanged, its effect is not: 12-20 five-hour stall;
    // design B decided by the CEO (Navide指揮) under the user's authority
    // (12-20 12:24) (fix/failover-stall-0259 →
    // feat/failover-per-pane-0259). 'permission-pending' holds only this pane
    // on its account while the others switch; it follows once answered
    // (useQuotaFailover held panes).
    const r = readiness(PERMISSION_SCREEN, { status: 'awaiting', hold: 'mid-turn', limitAt: Date.now() })
    expect(await r.run()).toEqual({ ready: false, reason: 'permission-pending' })
    expect(r.interrupted.has('p1')).toBe(false)
  })

  // hasDraft is over a minute after the last key; what was typed is not.
  describe('text typed long ago and never sent', () => {
    const RULE = '─'.repeat(40)
    const TEN_MINUTES_AGO = Date.now() - 600_000
    function app(o: { hold: string | null, box: string | null, draft?: string, sent?: string, tracked?: string, keyAt?: number, agentKey?: string, needsResume?: boolean }) {
      const agentKey = o.agentKey ?? 'claude'
      const fns = appFunctions(['judgeQuotaPaneReadiness', 'switchHoldsDraft', 'paneDraftHeldForReclaim', 'switchDraft', 'unsentOnCli'], {
        panes: ref([{ id: 'p1', realized: true, agentKey, workspacePath: '/ws', usageLimitAt: null }]),
        paneRefs: { p1: { displayStatus: 'idle', hasDraft: false, draftText: () => o.draft ?? '', unsentPrompt: () => o.tracked ?? '', lastSubmittedPrompt: () => o.sent ?? '', lastUserKeyAt: o.keyAt ?? TEN_MINUTES_AGO } },
        AWAITING_SCREEN_LINES: 25, paneParkedOnLimitMenu,
        messagingHoldKey: (_id: string, how?: { ignoreTyping?: boolean }) => (o.hold === 'typing' && how?.ignoreTyping ? null : o.hold),
        paneScreenAgentKey: () => agentKey, paneNavideTypedLast: () => false,
        paneVisibleScreen: () => (o.box === null ? 'nothing of a box' : `${RULE}\n❯ ${o.box}\n${RULE}`),
        claudeComposerText, reclaimDraftHeld, readComposerLine, boxHoldsUnsent,
        paneResumeSessionId: () => 'sess-1', paneCanRebuild: () => true, canResumeSession: async () => true,
        agentSpecs: [{ agentKey, resumeArgs: ['--resume'] }],
      })
      return {
        judge: () => fns.judgeQuotaPaneReadiness('p1', { needsResume: o.needsResume ?? true, transactionId: 'tx-1' }),
        carried: () => fns.switchDraft('p1'),
      }
    }
    const judge = (o: Parameters<typeof app>[0]) => app(o).judge()
    const LEFT = { ready: false, reason: 'input-pending' }
    const READY = { ready: true, sessionId: 'sess-1', resumable: true }

    it('goes along where it can all be read, however long ago it was typed, and keeps only that pane back where it cannot', async () => {
      const typed = app({ hold: 'typing', box: 'half a line', draft: 'half a line', tracked: 'half a line' })
      expect(await typed.judge()).toEqual(READY)
      expect(typed.carried()).toEqual({ text: 'half a line', exact: true })
      expect(await judge({ hold: 'typing', box: '[Pasted text #1 +12 lines]' })).toEqual(LEFT)
    })

    it('does not take a box that cannot be read for an empty one', async () => {
      expect(await judge({ hold: null, box: null, draft: 'half a line' })).toEqual(LEFT)
    })

    it('takes the prompt an interrupt put back along, and does not take a suggestion of the CLI for it', async () => {
      const back = app({ hold: null, box: 'fix the login\n  page', sent: 'fix the login page' })
      expect(await back.judge()).toEqual(READY)
      expect(back.carried()).toEqual({ text: 'fix the login page', exact: true })
      const suggested = app({ hold: null, box: 'run the tests', sent: 'fix the login page' })
      expect(await suggested.judge()).toEqual(READY)
      expect(suggested.carried()).toBe('none')
    })

    it('goes on where nothing is typed, and never cancels a switch over another CLI or one that restarts nothing', async () => {
      expect(await judge({ hold: null, box: '' })).toEqual(READY)
      expect(await judge({ hold: null, box: null, draft: 'half a line', agentKey: 'codex' })).toEqual(READY)
      expect(await judge({ hold: null, box: null, draft: 'half a line', needsResume: false })).toEqual(READY)
    })
  })

  it('the menu on screen without the limit flag is not enough', async () => {
    const r = readiness(LIMIT_MENU_SCREEN, { status: 'running', hold: 'mid-turn', limitAt: null })
    expect(await r.run()).toEqual({ ready: false, reason: 'busy' })
  })
})

// A menu with a paid row reads as awaiting (the user has to see it), and a pane
// out of quota on one must still be moved by an account switch: the switch
// restarts the CLI or swaps its account, and presses none of the rows.
describe('App account switch on a pane stopped at a menu with a paid row', () => {
  const PAID_LIMIT_SCREEN = [
    '  You have reached your usage limit.',
    '',
    '› 1. Wait for the limit to reset',
    '  2. Upgrade your plan',
    '  3. Buy more credits',
    '',
    '  Press enter to confirm or esc to go back',
  ].join('\n')

  function scopeFor(screen: string, opts: { limitAt: number | null, status?: string, hold?: string }) {
    const paneRefs = { p1: { displayStatus: opts.status ?? 'awaiting', readScreenTail: () => screen, readVisibleScreen: () => screen } }
    return {
      panes: ref([{ id: 'p1', realized: true, agentKey: 'codex', workspacePath: '/ws', usageLimitAt: opts.limitAt }]),
      paneRefs,
      paneVisibleScreen: () => paneRefs.p1.readVisibleScreen(),
      AWAITING_SCREEN_LINES: 25,
      paneParkedOnLimitMenu,
      failoverInterruptedPanes: new Map<string, string>(),
      messagingHoldKey: () => opts.hold ?? 'not-ready',
      paneResumeSessionId: () => 'sess-1',
      agentSpecs: [{ agentKey: 'codex', resumeArgs: ['resume'] }],
      paneCanRebuild: () => true,
      canResumeSession: async () => true,
      paneHealthWatchers: new Map(),
      checkPaneUsageLimit: vi.fn(),
      paneCleanBytes: () => 0,
      paneBusyForRebuild: () => false,
      backend: { send: vi.fn(async () => ({})) },
    }
  }
  const ready = (scope: Record<string, unknown>, needsResume: boolean) =>
    appFunctions(['quotaPaneReadiness', 'judgeQuotaPaneReadiness', 'checkUsageLimitOnce'], scope)
      .quotaPaneReadiness('p1', { needsResume, transactionId: 'tx-1' })
  const busy = (scope: Record<string, unknown>) => appFunctions(['followPaneBusy'], scope).followPaneBusy('p1')

  it.each([true, false])('is ready once its limit is lit, so the switch takes it along (restart=%s)', async (needsResume) => {
    const scope = scopeFor(PAID_LIMIT_SCREEN, { limitAt: Date.now() })
    expect(await ready(scope, needsResume)).toEqual({ ready: true, sessionId: 'sess-1', resumable: true })
    // A restarted one is told to carry on, like one on Claude's own limit menu.
    expect(scope.failoverInterruptedPanes.has('p1')).toBe(needsResume)
  })

  // Known only by the question: every row but a refusal counts as paid there.
  it.each([true, false])('is ready on a paid question whose rows name no charge (restart=%s)', async (needsResume) => {
    const screen = ['  You have reached your usage limit.', '  Turn on extra usage?', '› 1. Sounds good', '  2. Not now', '', '  Press enter to confirm or esc to go back'].join('\n')
    const scope = scopeFor(screen, { limitAt: Date.now() })
    expect(await ready(scope, needsResume)).toEqual({ ready: true, sessionId: 'sess-1', resumable: true })
    expect(busy(scope)).toBe(false)
  })

  // Claude's own limit menu, as it is and with a question that names the charge.
  it.each([
    ['its own question', LIMIT_MENU_SCREEN],
    ['a paid question', LIMIT_MENU_SCREEN.replace('What do you want to do?', 'Turn on extra usage?')],
  ])('is ready on the limit menu under %s, restarted or not', async (_name, screen) => {
    expect(screenShowsPaidMenu(screen)).toBe(true)
    for (const needsResume of [true, false]) {
      const scope = scopeFor(screen, { limitAt: Date.now() })
      expect(await ready(scope, needsResume)).toEqual({ ready: true, sessionId: 'sess-1', resumable: true })
      expect(busy(scope)).toBe(false)
    }
  })

  it('is not busy to a switch the user asked its panes to follow', () => {
    expect(busy(scopeFor(PAID_LIMIT_SCREEN, { limitAt: Date.now() }))).toBe(false)
  })

  // The switch itself clears the flag before the panes it takes along are asked.
  it('is still taken along once the switch cleared its flag, until the menu goes', async () => {
    let screen = PAID_LIMIT_SCREEN
    const switchedOnPaidMenu = new Set<string>()
    const scope = { ...scopeFor(screen, { limitAt: Date.now() }), switchedOnPaidMenu, clearPaneUsageLimit: (p: { usageLimitAt: number | null }) => { p.usageLimitAt = null } }
    scope.paneRefs.p1.readVisibleScreen = () => screen
    appFunctions(['clearPaneUsageLimits'], scope).clearPaneUsageLimits('codex', 'b')
    expect(scope.panes.value[0].usageLimitAt).toBeNull()
    expect(busy(scope)).toBe(false)
    for (const needsResume of [true, false]) expect(await ready(scope, needsResume)).toMatchObject({ ready: true })
    screen = PERMISSION_SCREEN
    expect(busy(scope)).toBe(true)
    expect(switchedOnPaidMenu.size).toBe(0)
    screen = PAID_LIMIT_SCREEN
    expect(busy(scope)).toBe(true)
  })

  it('leaves no mark on a pane the switch finds on another box', () => {
    const switchedOnPaidMenu = new Set<string>()
    appFunctions(['clearPaneUsageLimits'], { ...scopeFor(PERMISSION_SCREEN, { limitAt: Date.now() }), switchedOnPaidMenu, clearPaneUsageLimit: () => {} }).clearPaneUsageLimits('codex', 'b')
    expect(switchedOnPaidMenu.size).toBe(0)
  })

  it('is not busy when the menu reads as a question', () => {
    const scope = { ...scopeFor(PAID_LIMIT_SCREEN, { limitAt: Date.now() }), messagingHoldKey: () => null }
    expect(busy(scope)).toBe(false)
    expect(busy({ ...scope, panes: ref([{ id: 'p1', agentKey: 'codex', usageLimitAt: null }]) })).toBe(true)
  })

  it.each([true, false])('waits as before when no limit is lit (restart=%s)', async (needsResume) => {
    const scope = scopeFor(PAID_LIMIT_SCREEN, { limitAt: null })
    expect(await ready(scope, needsResume)).toEqual({ ready: false, reason: 'permission-pending' })
    expect(busy(scope)).toBe(true)
  })

  it.each([true, false])('waits on a permission box under a lit limit (restart=%s)', async (needsResume) => {
    const scope = scopeFor(PERMISSION_SCREEN, { limitAt: Date.now() })
    expect(await ready(scope, needsResume)).toEqual({ ready: false, reason: 'permission-pending' })
    expect(busy(scope)).toBe(true)
  })

  // The whole way: found ready, the commit clears the flag, then the restart
  // itself, whose own last check before the kill must let the menu pass too.
  function restart(scope: ReturnType<typeof scopeFor>) {
    const spawnPane = vi.fn(async () => {
      scope.panes.value.push({ id: 'p1-new', realized: true, agentKey: 'codex', workspacePath: '/ws', usageLimitAt: null })
      return 'p1-new'
    })
    const onKill = vi.fn(async () => {})
    const fns = appFunctions(['quotaPaneReadiness', 'judgeQuotaPaneReadiness', 'checkUsageLimitOnce', 'quotaRestartPane', 'loopResumesAfterFailover', 'rebuildPaneViaResume'], {
      ...restartScope(), ...loopFailoverScope(false), loopFailoverResumeArmed: new Map(), ...scope,
      quotaFailover: { state: { value: { policy: { mode: 'auto' } } }, commitStands: async () => true, paneHeldBack: () => false },
      acp: { owns: () => false }, loginPaneRestartable, rebuildPaneClean: vi.fn(),
      notifyRestore: { toast: vi.fn(), confirm: vi.fn() }, i18n: { global: { t: (key: string) => key } },
      acquirePaneRebuildLock: () => () => {}, rebuildingPanes: new Set(), cancelStalePendingCreate: async () => {},
      pipelineLog: vi.fn(), skipFlagFor: () => '', buildResumeCommand: () => 'codex resume sess-1',
      stagesApi: { stages: ref([]) }, isPaneMuted: () => false, isPaneFavorite: () => false,
      accountFollow: { has: () => false, remove: vi.fn() }, messaging: { handOverQueue: vi.fn(), unregisterPane: vi.fn(), parkWhileEnding: (_id: string, _hold: string, end: () => Promise<void>) => end() },
      revivalHolds: createRevivalHolds(), spawnOrHandBack, onKill, spawnPane,
      accountSpawnPin: (id: string) => id, FOLLOW_SWITCH_AGENT: 'claude', noteAccountPicked: vi.fn(), followDirSignedIn: () => true,
      rekeyLineage: vi.fn(), setPaneMuted: vi.fn(), setPaneFavorite: vi.fn(), persistPaneFavorite: vi.fn(), persistPaneMuted: vi.fn(),
      sendQuiet: vi.fn(async () => null), paneOrderSwaps: { begin: vi.fn(), end: () => null, cancel: vi.fn() }, persistPaneOrder: vi.fn(),
    })
    const ev = { transactionId: 'tx-1', agentKey: 'codex', fromSlotId: 'a', toSlotId: 'b', state: 'committed', switchMode: 'restart', restartStrategy: 'resume' }
    return {
      onKill,
      /** `meanwhile`: what happens in the pane before its restart. */
      run: async (meanwhile?: () => void) => {
        const asked = await fns.quotaPaneReadiness('p1', { needsResume: true, transactionId: 'tx-1' })
        scope.panes.value[0].usageLimitAt = null
        meanwhile?.()
        return [asked.ready, await fns.quotaRestartPane({ paneId: 'p1' }, ev)]
      },
    }
  }

  it('is really restarted on the new account, the flag already cleared by the commit', async () => {
    const scope = scopeFor(PAID_LIMIT_SCREEN, { limitAt: Date.now() })
    const r = restart(scope)
    expect(await r.run()).toEqual([true, expect.objectContaining({ outcome: 'resumed', paneId: 'p1-new' })])
    expect(r.onKill).toHaveBeenCalledTimes(1)
    // None of its rows was pressed.
    expect(scope.backend.send).not.toHaveBeenCalledWith('terminal.input', expect.anything())
  })

  it('is really restarted when an earlier switch cleared its flag and the menu is still up', async () => {
    const r = restart({ ...scopeFor(PAID_LIMIT_SCREEN, { limitAt: null }), switchedOnPaidMenu: new Set(['p1']) } as ReturnType<typeof scopeFor>)
    expect(await r.run()).toEqual([true, expect.objectContaining({ outcome: 'resumed', paneId: 'p1-new' })])
    expect(r.onKill).toHaveBeenCalledTimes(1)
  })

  it('is really restarted on the limit menu under a paid question', async () => {
    const r = restart(scopeFor(LIMIT_MENU_SCREEN.replace('What do you want to do?', 'Turn on extra usage?'), { limitAt: Date.now() }))
    expect(await r.run()).toEqual([true, expect.objectContaining({ outcome: 'resumed', paneId: 'p1-new' })])
    expect(r.onKill).toHaveBeenCalledTimes(1)
  })

  it.each(['typing', 'mid-turn'])('is not stopped when it became %s before the restart', async (hold) => {
    const scope = scopeFor(PAID_LIMIT_SCREEN, { limitAt: Date.now() })
    let now = 'not-ready'
    scope.messagingHoldKey = () => now
    const r = restart(scope)
    expect(await r.run(() => {
      now = hold
      // At work again, the menu is gone.
      if (hold === 'mid-turn') Object.assign(scope.paneRefs.p1, { displayStatus: 'running', readScreenTail: () => 'Working (3s)', readVisibleScreen: () => 'Working (3s)' })
    })).toEqual([true, { outcome: 'failed', reason: 'busy' }])
    expect(r.onKill).not.toHaveBeenCalled()
  })

  it('is not stopped on a permission box that took the menu\'s place', async () => {
    const scope = scopeFor(PAID_LIMIT_SCREEN, { limitAt: Date.now() })
    const r = restart(scope)
    expect(await r.run(() => {
      scope.paneRefs.p1.readScreenTail = scope.paneRefs.p1.readVisibleScreen = () => PERMISSION_SCREEN
    })).toEqual([true, { outcome: 'failed', reason: 'permission-pending' }])
    expect(r.onKill).not.toHaveBeenCalled()
  })

  // Claude shows a paid menu as one of the user's dialogs; so does a sign-in.
  it.each([
    ['a menu with a paid row', PAID_LIMIT_SCREEN, { ready: true, sessionId: 'sess-1', resumable: true }],
    ['a sign-in dialog', '  Select login method:\n› 1. Account\n  2. API key', { ready: false, reason: 'permission-pending' }],
  ])('under a lit limit, a dialog that is %s', async (_what, screen, answer) => {
    expect(await ready({ ...scopeFor(screen, { limitAt: Date.now() }), userDialogShown: () => true }, true)).toEqual(answer)
  })

  it('leaves input someone is typing alone', async () => {
    const scope = scopeFor(PAID_LIMIT_SCREEN, { limitAt: Date.now(), hold: 'composer' })
    expect(await ready(scope, true)).toEqual({ ready: false, reason: 'input-pending' })
    expect(busy(scope)).toBe(true)
  })
})

// 12-20 drill (fix/failover-continue-race-0259): four panes ran out together
// and the backend asked for readiness 0.4s later, inside one 5s health poll.
// Only the pane the poll had already read was told to carry on after the
// resume; the other three sat waiting.
describe('App quota readiness reads a limit the health poll has not reached yet', () => {
  function drill() {
    const now = Date.now()
    const ids = ['d1', 'd2', 'd3', 'd4']
    // d4 was read by the poll; d1-d3 printed the limit after its last tick.
    const panes = ref(ids.map((id) => ({
      id, realized: true, agentKey: 'claude', workspacePath: `/ws-${id}`,
      usageLimitAt: id === 'd4' ? now : null as number | null, usageLimitSeenAt: null,
    })))
    const watchers = new Map(ids.map((id) => [id, { warmedUp: true, limitBaseline: 0 }]))
    const scope = {
      panes,
      paneRefs: Object.fromEntries(ids.map((id) => [id, {
        displayStatus: 'running', readScreenTail: () => LIMIT_MENU_SCREEN, cleanBuffer: LIMIT_MENU_SCREEN,
      }])),
      AWAITING_SCREEN_LINES: 25,
      paneParkedOnLimitMenu,
      failoverInterruptedPanes: new Map<string, string>(),
      messagingHoldKey: () => 'mid-turn',
      paneResumeSessionId: () => 'sess-1',
      agentSpecs: [{ agentKey: 'claude', resumeArgs: ['--resume'] }],
      paneCanRebuild: () => true,
      canResumeSession: async () => true,
      paneHealthWatchers: watchers,
      paneCleanBytes: () => LIMIT_MENU_SCREEN.length,
      // The health poll's own detector: lights the flag on the limit sentence.
      checkPaneUsageLimit: vi.fn((pane: { usageLimitAt: number | null }, buf: string, bytes: number, w: { limitBaseline: number }) => {
        if (buf.slice(w.limitBaseline).includes('hit your weekly limit')) pane.usageLimitAt = Date.now()
        w.limitBaseline = bytes
      }),
    }
    const fns = appFunctions(['quotaPaneReadiness', 'judgeQuotaPaneReadiness', 'freePickedSession', 'checkUsageLimitOnce'], scope)
    return { scope, fns, ids }
  }

  it('all four panes are ready and noted as interrupted, so all four are told to carry on', async () => {
    const { scope, fns, ids } = drill()
    for (const id of ids) {
      expect(await fns.quotaPaneReadiness(id, { needsResume: true, transactionId: 'tx-1' })).toEqual({ ready: true, sessionId: 'sess-1', resumable: true })
    }
    expect([...scope.failoverInterruptedPanes]).toEqual(ids.map((id) => [id, 'tx-1']))
    // d4 was already flagged: the on-demand read leaves it to the poll's own state.
    expect(scope.checkPaneUsageLimit).toHaveBeenCalledTimes(3)
  })

  it('a hot switch (no resume) does not read the pane early', async () => {
    const { scope, fns } = drill()
    await fns.quotaPaneReadiness('d1', { needsResume: false, transactionId: 'tx-1' })
    expect(scope.checkPaneUsageLimit).not.toHaveBeenCalled()
  })
})

describe('App quota spawn hooks', () => {
  it('passes the committed transaction into native resume while preserving scrollback and conversation', async () => {
    const rebuild = vi.fn(async (_id: string, opts: any) => { opts.onReplaced('new-pane') })
    const fns = appFunctions(['quotaRestartPane'], {
      ...restartScope(),
      rebuildPaneViaResume: rebuild, panes: ref([{ id: 'new-pane' }]),
      paneRefs: { 'new-pane': { sessionId: 'new-term' } }, paneResumeSessionId: () => 'expected-session',
    })
    const ev = { transactionId: 'tx-1', toSlotId: 'slot-b' }
    expect(await fns.quotaRestartPane({ paneId: 'old-pane' }, ev)).toEqual({ outcome: 'resumed', paneId: 'new-pane', termId: 'new-term', sessionId: 'expected-session' })
    expect(rebuild).toHaveBeenCalledWith('old-pane', expect.objectContaining({ quotaCommit: ev, preserveScrollback: true, offerContinue: true }))
  })

  it('sends what the pane last said to other panes before it is stopped', async () => {
    const order: string[] = []
    const fns = appFunctions(['quotaRestartPane'], {
      ...restartScope(),
      sendUnreadReplies: async (id: string) => { order.push(`replies of ${id}`) },
      rebuildPaneViaResume: async () => { order.push('rebuild'); return 'busy' },
      panes: ref([]), paneRefs: {}, paneResumeSessionId: () => '',
    })
    await fns.quotaRestartPane({ paneId: 'old-pane' }, { transactionId: 'tx-1', toSlotId: 'slot-b' })
    expect(order).toEqual(['replies of old-pane', 'rebuild'])
  })

  it.each([[true, 'claude', true], [false, 'claude', false], [true, 'codex', true]])('is not stopped with text typed since it answered (%s, %s)', async (typed, agentKey, held) => {
    const rebuild = vi.fn(async (_id: string, opts: any) => (opts.heldBeforeKill() ? 'busy' : undefined))
    const fns = appFunctions(['quotaRestartPane'], {
      ...restartScope(), loopResumesAfterFailover: () => false,
      rebuildPaneViaResume: rebuild, panes: ref([{ id: 'old-pane', agentKey }]), paneRefs: {}, paneResumeSessionId: () => 's',
      switchHoldsDraft: () => typed, paneInTurn: () => false,
    })
    const done = await fns.quotaRestartPane({ paneId: 'old-pane' }, { transactionId: 'tx-1', toSlotId: 'slot-b' })
    expect(done).toMatchObject(held ? { outcome: 'failed', reason: 'input-pending' } : { outcome: 'resumed' })
  })

  it.each([[true, 'busy'], [false, undefined]])('a pane moved to an API key is not stopped with unsent text either (%s)', async (typed, answer) => {
    const call = ast.statements.find((node) => ts.isExpressionStatement(node) && ts.isCallExpression(node.expression) &&
      node.expression.expression.getText(ast) === 'useApiKeyTakeover') as ts.ExpressionStatement
    const deps = (call.expression as ts.CallExpression).arguments[1] as ts.ObjectLiteralExpression
    const reopen = (deps.properties.find((node) => node.name?.getText(ast) === 'reopen') as ts.PropertyAssignment).initializer
    const js = ts.transpileModule(`const reopen = ${reopen.getText(ast)}`, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
    const scope = {
      reopenOnKey, quotaPaneReadiness: async () => ({ ready: true }), switchHoldsDraft: () => typed,
      paneKeptForUser: () => null, paneOnLimitMenu: () => false, paneInTurn: () => false, quotaRestartHeld: () => typed,
      checkUsageLimitOnce: () => {},
      rebuildPaneViaResume: async (_id: string, opts: any) => (opts.heldBeforeKill() ? 'busy' : undefined),
    }
    expect(await new Function(...Object.keys(scope), `${js}\nreturn reopen`)(...Object.values(scope))('p1', 'key')).toBe(answer)
  })

  it.each([true, false])('carries an opted-in loop onto the restarted pane and arms it (enabled=%s)', async (enabled) => {
    const rebuild = vi.fn(async (_id: string, opts: any) => { opts.onReplaced('new-pane') })
    const panes = ref<Record<string, any>[]>([
      { id: 'old-pane', loopActive: true, loopSkillId: 'skill', loopTurnCount: 3, loopMaxTurns: 10 },
      { id: 'new-pane', resumeContinueAvailable: true },
    ])
    const armed = new Map<string, number>()
    const startLoopLimitWatcher = vi.fn()
    const fns = appFunctions(['quotaRestartPane', 'loopResumesAfterFailover'], {
      rebuildPaneViaResume: rebuild, panes, paneRefs: { 'new-pane': { sessionId: 'new-term' } },
      ...restartScope(),
      paneResumeSessionId: () => 's', bumpLoopGen: vi.fn(), startLoopLimitWatcher,
      loopFailoverResumeArmed: armed, ...loopFailoverScope(enabled),
    })
    const ev = { transactionId: 'tx-1', toSlotId: 'slot-b', state: 'committed', switchMode: 'restart', restartStrategy: 'resume' }
    await fns.quotaRestartPane({ paneId: 'old-pane' }, ev)
    const revived = panes.value[1]
    if (enabled) {
      expect(revived).toMatchObject({ loopActive: true, loopSkillId: 'skill', loopTurnCount: 3, loopMaxTurns: 10, resumeContinueAvailable: false })
      expect(startLoopLimitWatcher).toHaveBeenCalledWith('new-pane')
      expect(armed.has('new-pane')).toBe(true)
    } else {
      expect(revived.loopActive).toBeUndefined()
      expect(revived.resumeContinueAvailable).toBe(true)
      expect(armed.size).toBe(0)
    }
  })

  it.each([
    ['the quota stopped it in this transaction', [['old-pane', 'tx-1']], true],
    ['it was noted by another transaction', [['old-pane', 'tx-0']], false],
    ['the user stopped it (never noted as interrupted)', [], false],
  ])('a restarted pane is told to carry on only when %s', async (_label, interrupted, armed) => {
    const rebuild = vi.fn(async (_id: string, opts: any) => { opts.onReplaced('new-pane') })
    const scope = restartScope(interrupted as Array<[string, string]>)
    const fns = appFunctions(['quotaRestartPane', 'loopResumesAfterFailover'], {
      ...scope,
      rebuildPaneViaResume: rebuild, panes: ref([{ id: 'old-pane' }, { id: 'new-pane' }]),
      paneRefs: { 'new-pane': { sessionId: 'new-term' } }, paneResumeSessionId: () => 's',
      loopFailoverResumeArmed: new Map(), ...loopFailoverScope(false),
    })
    const ev = { transactionId: 'tx-1', fromSlotId: 'a12', toSlotId: 'a10', state: 'committed', switchMode: 'restart', restartStrategy: 'resume' }
    await fns.quotaRestartPane({ paneId: 'old-pane' }, ev)
    if (armed) expect(scope.armFailoverContinue).toHaveBeenCalledWith('new-pane', ev, 'old-pane')
    else expect(scope.armFailoverContinue).not.toHaveBeenCalled()
    expect(scope.failoverInterruptedPanes.size).toBe(0)
  })

  it('a pane held on a prompt and moved by a follow-up is told to carry on when the quota stopped it', async () => {
    // 12-20 five-hour stall; design B decided by the CEO (Navide指揮) under
    // the user's authority (12-20 12:24): the
    // readiness that found it free was asked under the switch that left it
    // behind; the follow-up commit names that switch.
    const rebuild = vi.fn(async (_id: string, opts: any) => { opts.onReplaced('new-pane') })
    const scope = restartScope([['old-pane', 'tx-1']])
    const fns = appFunctions(['quotaRestartPane', 'loopResumesAfterFailover'], {
      ...scope,
      rebuildPaneViaResume: rebuild, panes: ref([{ id: 'old-pane' }, { id: 'new-pane' }]),
      paneRefs: { 'new-pane': { sessionId: 'new-term' } }, paneResumeSessionId: () => 's',
      loopFailoverResumeArmed: new Map(), ...loopFailoverScope(false),
    })
    const ev = { transactionId: 'tx-f', followsTransactionId: 'tx-1', fromSlotId: 'a12', toSlotId: 'a10', state: 'committed', switchMode: 'restart', restartStrategy: 'resume' }
    await fns.quotaRestartPane({ paneId: 'old-pane' }, ev)
    expect(scope.armFailoverContinue).toHaveBeenCalledWith('new-pane', ev, 'old-pane')
  })

  it('12-20 reproduction: of 33 panes the 32 switch and carry on; the one on a prompt later switches alone and carries on', async () => {
    // 12-20 five-hour stall; design B decided by the CEO (Navide指揮) under
    // the user's authority (12-20 12:24).
    const ids = Array.from({ length: 33 }, (_, i) => `p${i}`)
    const now = Date.now()
    const panes = ref<Record<string, any>[]>(ids.map((id) => ({ id, realized: true, agentKey: 'claude', workspacePath: '/ws', usageLimitAt: now, usageLimitSeenAt: null })))
    const screen: Record<string, string> = Object.fromEntries(ids.map((id) => [id, id === 'p11' ? PERMISSION_SCREEN : LIMIT_MENU_SCREEN]))
    const status: Record<string, string> = Object.fromEntries(ids.map((id) => [id, id === 'p11' ? 'awaiting' : 'running']))
    const paneRefs: Record<string, any> = {}
    for (const id of ids) paneRefs[id] = { get displayStatus() { return status[id] }, readScreenTail: () => screen[id] }
    const scope = {
      ...restartScope(),
      panes, paneRefs, AWAITING_SCREEN_LINES: 25, paneParkedOnLimitMenu,
      messagingHoldKey: () => 'mid-turn', paneResumeSessionId: () => 's',
      agentSpecs: [{ agentKey: 'claude', resumeArgs: ['--resume'] }], paneCanRebuild: () => true, canResumeSession: async () => true,
      rebuildPaneViaResume: vi.fn(async (id: string, opts: any) => {
        const next = `${id}-new`
        panes.value.push({ id: next })
        paneRefs[next] = { sessionId: `${next}-term` }
        opts.onReplaced(next)
      }),
      loopFailoverResumeArmed: new Map(), ...loopFailoverScope(false),
      // The on-demand limit read before readiness (fix/failover-continue-race-0259):
      // no warmed-up watcher here, so it reads nothing.
      checkPaneUsageLimit: vi.fn(), paneCleanBytes: () => 0,
    }
    const fns = appFunctions(['quotaPaneReadiness', 'judgeQuotaPaneReadiness', 'freePickedSession', 'checkUsageLimitOnce', 'quotaRestartPane', 'loopResumesAfterFailover'], scope)
    const asked = await Promise.all(ids.map((id) => fns.quotaPaneReadiness(id, { needsResume: true, transactionId: 'tx-1' })))
    expect(asked[11]).toEqual({ ready: false, reason: 'permission-pending' })
    expect(asked.filter((r) => r.ready)).toHaveLength(32)
    const switched = { transactionId: 'tx-1', fromSlotId: 'a12', toSlotId: 'a10', state: 'committed', switchMode: 'restart', restartStrategy: 'resume' }
    for (const id of ids.filter((x) => x !== 'p11')) await fns.quotaRestartPane({ paneId: id }, switched)
    expect(scope.armFailoverContinue).toHaveBeenCalledTimes(32)
    expect(scope.armFailoverContinue).not.toHaveBeenCalledWith('p11-new', expect.anything(), 'p11')
    // Answered: its turn runs into the spent account's limit menu, and it is ready.
    screen.p11 = LIMIT_MENU_SCREEN
    status.p11 = 'running'
    expect(await fns.quotaPaneReadiness('p11', { needsResume: true, transactionId: 'tx-1' })).toMatchObject({ ready: true })
    const follow = { ...switched, transactionId: 'tx-f', followsTransactionId: 'tx-1' }
    expect(await fns.quotaRestartPane({ paneId: 'p11' }, follow)).toMatchObject({ outcome: 'resumed', paneId: 'p11-new' })
    expect(scope.armFailoverContinue).toHaveBeenCalledTimes(33)
    expect(scope.armFailoverContinue).toHaveBeenLastCalledWith('p11-new', follow, 'p11')
    expect(scope.failoverInterruptedPanes.size).toBe(0)
  })

  it('hands the limit the old pane sat at to its replacement, so the resumed repaint is not a new hit', async () => {
    const rebuild = vi.fn(async (_id: string, opts: any) => { opts.onReplaced('new-pane') })
    const scope = restartScope()
    const fns = appFunctions(['quotaRestartPane', 'loopResumesAfterFailover'], {
      ...scope,
      rebuildPaneViaResume: rebuild, panes: ref([{ id: 'old-pane', usageLimitUntil: 1234 }, { id: 'new-pane' }]),
      paneRefs: { 'new-pane': { sessionId: 'new-term' } }, paneResumeSessionId: () => 's',
      loopFailoverResumeArmed: new Map(), ...loopFailoverScope(false),
    })
    await fns.quotaRestartPane({ paneId: 'old-pane' }, { transactionId: 'tx-1', state: 'committed', switchMode: 'restart', restartStrategy: 'resume' })
    expect(scope.carryLimitDismissal).toHaveBeenCalledWith(1234, 'new-pane')
  })

  it('still hands the reset over when the commit broadcast cleared the flag first', async () => {
    const rebuild = vi.fn(async (_id: string, opts: any) => { opts.onReplaced('new-pane') })
    const scope = restartScope()
    // clearPaneUsageLimits ran on cli_profiles.changed: the flag is gone and
    // the reset sits on the old pane's watcher.
    scope.paneHealthWatchers.set('old-pane', { dismissedLimitUntil: 1234 })
    const fns = appFunctions(['quotaRestartPane', 'loopResumesAfterFailover'], {
      ...scope,
      rebuildPaneViaResume: rebuild, panes: ref([{ id: 'old-pane', usageLimitUntil: null }, { id: 'new-pane' }]),
      paneRefs: { 'new-pane': { sessionId: 'new-term' } }, paneResumeSessionId: () => 's',
      loopFailoverResumeArmed: new Map(), ...loopFailoverScope(false),
    })
    await fns.quotaRestartPane({ paneId: 'old-pane' }, { transactionId: 'tx-1', state: 'committed', switchMode: 'restart', restartStrategy: 'resume' })
    expect(scope.carryLimitDismissal).toHaveBeenCalledWith(1234, 'new-pane')
  })

  it('the carry-on message goes in once, when the resumed CLI is free and no limit is lit', async () => {
    vi.useFakeTimers()
    try {
      const pane: Record<string, any> = { id: 'new-pane', usageLimitAt: null, resumeContinueAvailable: true }
      const inject = vi.fn(async () => true)
      let status = 'running'
      const sendQuiet = vi.fn(async () => {})
      const fns = appFunctions(['armFailoverContinue', 'armPaneContinue', 'announceResumedFromLimit'], {
        sendQuiet,
        panes: ref([pane]),
        paneRefs: { 'new-pane': { get displayStatus() { return status } } },
        // Both accounts are named after their email: the text must not carry it.
        cliProfilesApi: {
          identityFor: () => ({ email: 'someone@example.com' }),
          findProfile: (id: string | null) => ({ name: id === 'a12' ? 'Account 12' : 'someone@example.com' }),
          aliasFor: () => undefined,
        },
        failoverContinueText, loopFailoverResumeStep, promptSafeAccountName, i18n: { global: { t: (key: string) => key } },
        messagingHoldKey: () => null,
        acquireInjectionSlot: async () => {}, releaseInjectionSlot: () => {},
        injectPane: inject, LOOP_LIMIT_POLL_MS: 5000,
      })
      fns.armFailoverContinue('new-pane', { agentKey: 'claude', fromSlotId: 'a12', toSlotId: 'a10' }, 'old-pane')
      await vi.advanceTimersByTimeAsync(5000)
      expect(inject).not.toHaveBeenCalled()
      status = 'idle'
      await vi.advanceTimersByTimeAsync(5000)
      await vi.advanceTimersByTimeAsync(15000)
      expect(inject).toHaveBeenCalledTimes(1)
      expect(inject).toHaveBeenCalledWith('new-pane', failoverContinueText('Account 12', 'Account a10', (key) => key), 'failover-continue', true, expect.any(Function), {})
      expect(String((inject.mock.calls[0] as unknown[])[1])).not.toContain('@')
      expect(pane.resumeContinueAvailable).toBe(false)
      // Whoever opened the pane hears it is back (switch_resume_notice).
      expect(sendQuiet).toHaveBeenCalledWith('cli_profiles.switch_resumed', expect.objectContaining({
        pane_id: 'new-pane', previous_pane_id: 'old-pane', agent_key: 'claude', profile_id: 'a10',
      }))
    } finally {
      vi.useRealTimers()
    }
  })

  it('what a loop pane is still to be told waits for the loop, which says it itself', async () => {
    vi.useFakeTimers()
    try {
      const armed = new Map([['p', 1]])
      const inject = vi.fn(async () => true)
      const fns = appFunctions(['armPaneContinue'], {
        panes: ref([{ id: 'p', usageLimitAt: null }]), paneRefs: { p: { displayStatus: 'idle' } }, loopFailoverResumeArmed: armed,
        messagingHoldKey: () => null, acquireInjectionSlot: async () => {}, releaseInjectionSlot: () => {},
        injectPane: inject, LOOP_LIMIT_POLL_MS: 5000,
      })
      fns.armPaneContinue('p', 'bash-1 was stopped')
      await vi.advanceTimersByTimeAsync(20_000)
      expect(inject).not.toHaveBeenCalled()
      armed.clear()
      await vi.advanceTimersByTimeAsync(5_000)
      expect(inject).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it.each([
    ['is up when the pane comes back', ''],
    ['opens while the message waits its turn to be typed', 'slot'],
    ['opens once it is typed, before its Enter', 'typed'],
  ])('the carry-on message never goes into a dialog that %s', async (_what, late) => {
    vi.useFakeTimers()
    try {
      let dialog = !late
      const pane: Record<string, any> = { id: 'p', usageLimitAt: null, resumeContinueAvailable: false }
      const enter = vi.fn()
      const inject = vi.fn(async (_id: string, _text: string, _label: string, _newlines: boolean, abort?: () => boolean, _sent?: { enters?: number }) => {
        if (late === 'typed') dialog = true
        if (abort?.()) return false
        enter()
        return true
      })
      const fns = appFunctions(['armPaneContinue'], {
        panes: ref([pane]), paneRefs: { p: { displayStatus: 'idle' } },
        messagingHoldKey: () => null, userDialogShown: () => dialog,
        acquireInjectionSlot: async () => { if (late === 'slot') dialog = true }, releaseInjectionSlot: () => {},
        injectPane: inject, LOOP_LIMIT_POLL_MS: 5000,
      })
      fns.armPaneContinue('p', 'carry on')
      await vi.advanceTimersByTimeAsync(20_000)
      expect(enter).not.toHaveBeenCalled()
      dialog = false
      await vi.advanceTimersByTimeAsync(20_000)
      // Closed in time, it goes in; found right at the typing, the Continue button is left.
      expect(enter).toHaveBeenCalledTimes(late ? 0 : 1)
      expect(pane.resumeContinueAvailable).toBe(!!late)
    } finally {
      vi.useRealTimers()
    }
  })

  it.each([
    ['is up when the quota is back', ''],
    ['opens while the message waits its turn', 'slot'],
    ['opens once it is typed, before its Enter', 'typed'],
  ])('the message after a quota reset never goes into a dialog that %s', async (_what, late) => {
    let dialog = !late
    const pane: Record<string, any> = { id: 'p', agentKey: 'codex', realized: true, resumeContinueAvailable: false }
    const enter = vi.fn()
    const { resumeAfterQuotaReset } = appFunctions(['resumeAfterQuotaReset'], {
      panes: ref([pane]), paneRefs: { p: { sessionId: 'term' } }, continueInFlight: new Set(), quotaResetResumedFor: new Map(),
      shouldResumeAfterQuotaReset: () => true, quotaResetAlreadyResumed: () => false, QUOTA_RESET_RESUME_SETTING_KEY: 'k',
      settingsGet: (_key: string, fallback: unknown) => fallback, LOOP_RESUME_SETTING_KEY: 'loop-resume', DEFAULT_LOOP_RESUME: 'continue',
      messagingHoldKey: () => null, userDialogShown: () => dialog, leaveLimitMenuAndResume: vi.fn(), backend: { send: vi.fn() },
      acquireInjectionSlot: async () => { if (late === 'slot') dialog = true }, releaseInjectionSlot: () => {}, pipelineLog: () => {},
      injectPane: async (_id: string, _text: string, _label: string, _newlines: boolean, abort?: () => boolean) => {
        if (late === 'typed') dialog = true
        if (abort?.()) return false
        enter()
        return true
      },
    })
    await resumeAfterQuotaReset('p', null)
    expect(enter).not.toHaveBeenCalled()
    expect(pane.resumeContinueAvailable).toBe(true)
  })

  it.each([
    ['is up when the app is back', ''],
    ['opens while the message waits its turn', 'slot'],
    ['opens once it is typed, before its Enter', 'typed'],
  ])('the message after an update never goes into a dialog that %s', async (_what, late) => {
    let dialog = !late
    const pane: Record<string, any> = { id: 'p', resumeContinueAvailable: true }
    const enter = vi.fn()
    const { continueAfterUpdate } = appFunctions(['continueAfterUpdate'], {
      panes: ref([pane]), messagingHoldKey: () => null, userDialogShown: () => dialog,
      // The wait is over at once: what it asks for is there, or never comes.
      waitUntil: async (check: () => boolean) => check(), UPDATE_RESTART_CONTINUE_WAIT_MS: 1,
      acquireInjectionSlot: async () => { if (late === 'slot') dialog = true }, releaseInjectionSlot: () => {},
      i18n: { global: { t: (key: string) => key } },
      injectPane: async (_id: string, _text: string, _label: string, _newlines: boolean, abort?: () => boolean) => {
        if (late === 'typed') dialog = true
        if (abort?.()) return false
        enter()
        return true
      },
    })
    await continueAfterUpdate('p')
    expect(enter).not.toHaveBeenCalled()
    expect(pane.resumeContinueAvailable).toBe(true) // the Continue button is left
    late = ''
    dialog = false
    await continueAfterUpdate('p')
    expect(enter).toHaveBeenCalledTimes(1)
    expect(pane.resumeContinueAvailable).toBe(false)
  })

  it('a dialog that follows its first Enter takes no second one, and the message counts as sent', async () => {
    let dialog = false
    const { injectUnlessDialog } = appFunctions(['injectUnlessDialog'], {
      userDialogShown: () => dialog,
      injectPane: async (_id: string, _text: string, _label: string, _newlines: boolean, abort: () => boolean, sent: { enters?: number }) => {
        if (abort()) return false
        sent.enters = 1
        dialog = true
        return !abort()
      },
    })
    expect(await injectUnlessDialog('p', 'carry on', 'failover-continue')).toBe(true)
    // Stopped for another reason it still counts as not sent.
    dialog = false
    expect(await injectUnlessDialog('p', 'carry on', 'failover-continue', () => true)).toBe(false)
  })

  it('new conversation preserves the old pane and carries only model/effort plus transaction lineage', async () => {
    const old = { id: 'old-pane', model: 'model', effort: 'high', roleKey: 'worker', stageId: 'stage', kickoffPrompt: 'private task' }
    const panes = ref([old])
    const spawn = vi.fn(async () => 'new-pane')
    const fns = appFunctions(['quotaOpenNewConversation'], {
      onManualSpawn: spawn, panes, paneRefs: { 'new-pane': { sessionId: 'new-term' } }, currentWorkspace: ref('/ws'),
    })
    expect(await fns.quotaOpenNewConversation({ paneId: 'old-pane', agentKey: 'aider', workspacePath: '/ws' }, { transactionId: 'tx-1' })).toEqual({ outcome: 'new-conversation', paneId: 'new-pane', termId: 'new-term' })
    expect(spawn).toHaveBeenCalledWith({ agentKey: 'aider', roleKey: '', stageId: '', model: 'model', effort: 'high', workspacePath: '/ws' }, { transactionId: 'tx-1', originalPaneId: 'old-pane' })
    expect(panes.value).toEqual([old])
  })
})


describe('a stopped switch, told in the window', () => {
  function told(ev: Record<string, unknown>, follows = true, notify: Record<string, unknown> = {}) {
    const toast = vi.fn()
    backendHandler('quota_failover.stuck', {
      panes: ref([{ id: 'p1', realized: true, customName: 'builder' }]),
      agentSpecs: [{ agentKey: 'claude', label: 'Claude' }],
      accountLabel: (_source: unknown, _agent: string, id: string) => `Account ${id}`, cliProfilesApi: {},
      stuckPromptPaneName, stuckHeldNotice, stuckBusyPaneNames, quotaBackTime, accountFollow: { has: () => follows },
      notifyRestore: { toast, ...notify }, DEFAULT_SLOT_ID: '__default__',
      i18n: { global: {
        t: (key: string, params: Record<string, unknown>) => `${key} ${JSON.stringify(params)}`,
        te: (key: string) => key === 'announce.quota.reason.swap-failed', locale: { value: 'zh-TW' },
      } },
    })({ agentKey: 'claude', paneIds: ['p1'], targetSlotId: 'b', currentSlotId: 'c', final: false, ...ev })
    return toast.mock.calls.map((c) => c[0])
  }

  it('gives the reason in words, naming the account still in use, or none', () => {
    const reason = 'announce.quota.reason.swap-failed {"agent":"Claude","target":"Account b","source":"Account c"}'
    expect(told({ reason: 'swap-failed' })).toEqual([`announce.quota.stuck ${JSON.stringify({ agent: 'Claude', reason })}`])
    expect(told({ reason: 'some-new-code' })).toEqual(['announce.quota.stuck-plain {"agent":"Claude"}'])
  })

  it('says every account ran out only when the backend knows it', () => {
    expect(told({ reason: 'no-candidate', allSpent: true })).toEqual(['announce.quota.all-spent {"agent":"Claude"}'])
    const back = new Date(Date.now() + 5 * 86_400_000).toISOString()
    expect(told({ reason: 'no-candidate', allSpent: true, backAt: back })[0]).toMatch(/^announce\.quota\.all-spent-until .*\d+\/\d+\s\d\d:\d\d/)
  })

  it('names the account whose unread quota kept the API key from being used', () => {
    const said = (key: string, id: string) => {
      const reason = `announce.quota.${key} ${JSON.stringify({ account: `Account ${id}` })}`
      return [`announce.quota.stuck ${JSON.stringify({ agent: 'Claude', reason })}`]
    }
    expect(told({ reason: 'no-candidate', heldSlotIds: ['b'] })).toEqual(said('key-held', 'b'))
    // The built-in account cannot be removed: named last, in its own words.
    expect(told({ reason: 'no-candidate', heldSlotIds: ['__default__', 'b'] })).toEqual(said('key-held', 'b'))
    expect(told({ reason: 'no-candidate', heldSlotIds: ['__default__'] })).toEqual(said('key-held-default', '__default__'))
    // Why it kept the key out has a sentence of its own.
    expect(told({ reason: 'no-candidate', heldSlotIds: ['b'], heldWhy: '' })).toEqual(said('key-held', 'b'))
    for (const id of ['b', '__default__']) {
      expect(told({ reason: 'no-candidate', heldSlotIds: [id], heldWhy: 'signing-in' })).toEqual(said('key-held-signing-in', id))
      expect(told({ reason: 'no-candidate', heldSlotIds: [id], heldWhy: 'reads-off' })).toEqual(said('key-held-reads-off', id))
    }
    expect(told({ reason: 'no-candidate', heldSlotIds: ['b'], heldWhy: 'signed-out' })).toEqual(said('key-held-signed-out', 'b'))
    expect(told({ reason: 'no-candidate', heldSlotIds: ['__default__'], heldWhy: 'signed-out' }))
      .toEqual(said('key-held-signed-out-default', '__default__'))
    expect(told({ reason: 'no-candidate', heldSlotIds: [] })).toEqual(['announce.quota.stuck-plain {"agent":"Claude"}'])
  })

  describe('how long it stays', () => {
    const notify = useNotify()
    const shown = () => notify.toasts.value.map((t) => t.message)
    const tell = (ev: Record<string, unknown>) => told(ev, true, { toast: notify.toast })
    const heldOut = { reason: 'no-candidate', heldSlotIds: ['b'] }

    beforeEach(() => { vi.useFakeTimers() })
    afterEach(() => {
      for (const t of [...notify.toasts.value]) notify.dismissToast(t.id)
      vi.useRealTimers()
    })

    it.each(['', 'signing-in', 'signed-out', 'reads-off'])('waits for the user when an account keeps the key out (%s)', (heldWhy) => {
      tell({ ...heldOut, heldWhy })
      vi.advanceTimersByTime(3_600_000)
      expect(shown()).toHaveLength(1)
      notify.dismissToast(notify.toasts.value[0].id)
      expect(shown()).toEqual([])
    })

    it.each([
      { reason: 'swap-failed' },
      { reason: 'no-candidate', heldSlotIds: [] },
      { ...heldOut, allSpent: true },
      { ...heldOut, final: true },
    ])('goes by itself after four seconds otherwise: %o', (ev) => {
      tell(ev)
      vi.advanceTimersByTime(3_900)
      expect(shown()).toHaveLength(1)
      vi.advanceTimersByTime(200)
      expect(shown()).toEqual([])
    })

    it('is one notice per CLI, however often it is told', () => {
      tell({ ...heldOut, heldWhy: 'signed-out' })
      tell({ ...heldOut, heldWhy: 'signing-in' })
      expect(shown()).toEqual([expect.stringContaining('key-held-signing-in')])
      tell({ ...heldOut, agentKey: 'codex' })
      expect(shown()).toHaveLength(2)
    })

    it('is taken away once the account was switched or a key took over, for that CLI only', () => {
      const { dropKeyHeldNotice } = appFunctions(['dropKeyHeldNotice'], { notifyRestore: notify })
      const changed = backendHandler('cli_profiles.changed', { dropKeyHeldNotice }, 1)
      const takeover = backendHandler('quota_failover.api_key_takeover', { dropKeyHeldNotice })

      tell(heldOut)
      changed({ reason: 'rename', agent_key: 'claude' })
      changed({ reason: 'set_default', agent_key: 'codex' })
      takeover({ agentKey: 'codex' })
      expect(shown()).toHaveLength(1)
      changed({ reason: 'set_default', agent_key: 'claude' })
      expect(shown()).toEqual([])

      tell(heldOut)
      takeover({ agentKey: 'claude' })
      expect(shown()).toEqual([])
    })
  })

  it('a pane left behind has its own notice, never the one for the whole run', () => {
    const held = (end: string, paneId = 'p1') => ({ final: true, reason: 'x', heldPane: { paneId, workspacePath: '', end } })
    expect(told(held('unanswered'))).toEqual(['builder — cli-account.pending-needs-user {"account":"Account c"}'])
    expect(told(held('unanswered'), false)).toEqual(['announce.quota.held-unanswered {"pane":"builder"}'])
    expect(told(held('busy'))).toEqual([])
    expect(told(held('failed', 'gone'))).toEqual([])
    expect(told({ final: true, reason: 'no-candidate' })).toEqual(['announce.quota.stuck-expired {"agent":"Claude"}'])
  })
})

// 12-25: the readiness and the restart judged a pane by different rules, and
// the tests above replace the rebuild, so none of them saw it. Here the real
// rebuildPaneViaResume runs; only the kill and the spawn are replaced.
describe('App quota restart through the real rebuild', () => {
  function realRestart(over: { pending?: ReturnType<typeof createSwitchPendingPanes>; locks?: Set<string>; replacedBy?: string; locked?: boolean; openedByNavide?: boolean; status?: string; hold?: () => string | null; screen?: () => string; limitAt?: number | null; background?: boolean; quiet?: boolean; draft?: boolean; box?: boolean; onDisk?: boolean | null; startFails?: boolean; stands?: boolean | null; live?: string; held?: boolean; pane?: Record<string, unknown>; turned?: boolean; boxEmpty?: () => boolean; sent?: string; injected?: boolean; shown?: string; turnAt?: number; limitSeenAt?: number; newPanesOnKey?: boolean; typed?: string; box_?: string; keyAt?: number; turnEndAt?: number; kind?: string; asks?: string; askedAt?: number; refused?: boolean; errored?: boolean; loop?: boolean } = {}) {
    const panes = ref<Record<string, any>[]>([{
      id: 'p1', realized: true, agentKey: 'claude', agentLabel: 'Claude', workspacePath: '/ws', origin: 'manual',
      pinnedSessionId: 'sess-1', sessionOnDisk: true, profileId: 'acct-a', usageLimitAt: over.limitAt ?? null, usageLimitSeenAt: over.limitSeenAt ?? null, loopActive: over.loop === true, ...over.pane,
    }])
    const inserted: string[] = []
    const paneRefs: Record<string, any> = {
      p1: {
        sessionId: 'term-1', status: 'running', displayStatus: over.status ?? 'idle',
        readScreenTail: () => over.screen?.() ?? '', hasLiveBackgroundTasks: () => over.background === true && !over.quiet, hasTrackedBackgroundTasks: () => over.background === true, hasDraft: over.draft === true,
        awaitingKind: over.kind ?? null, awaitingHeld: () => ({ key: over.asks ?? null, since: over.askedAt ?? 0 }), trackedBackgroundTaskIds: () => (over.background ? ['bash-1'] : []),
        lastUserKeyAt: over.keyAt ?? 0, unsentPrompt: () => over.typed ?? '',
        serializeScrollback: async () => 'history', inputKnownEmpty: () => over.boxEmpty?.() ?? true, lastSubmittedPrompt: () => over.sent ?? '',
      },
    }
    const onKill = vi.fn(async (_id: string) => {})
    const spawnPane = vi.fn(async (opts: Record<string, any>): Promise<string | null> => {
      // The backend refuses a restart claimed for a switch that is over.
      if (opts.quotaTransactionId && over.stands === false) return null
      panes.value = [{ id: 'p1-new', pinnedSessionId: opts.resumeSessionId ?? 'sess-new', profileId: 'acct-b' }]
      // The real one names the pane even when its CLI did not start.
      paneRefs['p1-new'] = over.startFails ? { sessionId: null, status: 'error' }
        : { sessionId: 'term-new', status: 'running', displayStatus: 'idle', draftText: () => '', insertText: (text: string) => { inserted.push(text); return true } }
      return 'p1-new'
    })
    const scope = {
      ...restartScope(), panes, paneRefs, AWAITING_SCREEN_LINES: 25, paneParkedOnLimitMenu, paneBusyForRebuild,
      loopFailoverResumeArmed: new Map(), loopResumeSending: new Set<string>(), ...loopFailoverScope(over.loop === true), bumpLoopGen: vi.fn(), startLoopLimitWatcher: vi.fn(),
      quotaFailover: { state: { value: { policy: { mode: 'auto' } } }, commitStands: vi.fn(async () => over.stands ?? (over.stands === null ? null : true)), paneHeldBack: () => over.held === true },
      cliProfilesApi: { defaultProfileId: () => over.live ?? 'acct-b' },
      messagingHoldKey: (id: string, o?: { ignoreTyping?: boolean }) => {
        const hold = id === 'p1' ? over.hold?.() ?? null : null
        return hold === 'typing' && o?.ignoreTyping ? null : hold
      },
      limitMenuShown: () => screenShowsLimitMenu(over.screen?.() ?? ''), paneLimitOnScreen: () => over.refused === true, limitBackedByErroredTurn: () => over.errored === true,
      paneLastActiveAt: new Map<string, number>(), paneConsumedDelivery: new Map<string, { recordAt: number; receivedAt: number }>(), paneContinues: createPaneContinueRegistry(), armPaneContinue: vi.fn(),
      paneDraftHeldForReclaim: () => over.box === true, openedByNavide: new Set(over.openedByNavide ? ['p1'] : []),
      paneResumeSessionId: (p: any) => p.pinnedSessionId ?? '',
      agentSpecs: [{ agentKey: 'claude', resumeArgs: ['--resume'] }], paneCanRebuild: (p: any) => p.sessionOnDisk === true, canResumeSession: async () => (over.onDisk === undefined ? true : over.onDisk),
      checkPaneUsageLimit: vi.fn(), paneCleanBytes: () => 0, paneTurnStartedAt: new Map(over.turned ? [['p1', 1]] : []),
      paneInjectedAt: new Map(over.injected ? [['p1', 1]] : []), paneBoxFilledAt: new Map(),
      paneTurnActiveAt: new Map(over.turnAt ? [['p1', over.turnAt]] : []), paneTurnCompleteAt: new Map<string, number>(over.turnEndAt ? [['p1', over.turnEndAt]] : []),
      acp: { owns: () => false }, loginPaneRestartable, rebuildPaneClean: vi.fn(), paneAlive: () => true, paneScreenAgentKey: () => (over.shown === undefined && over.typed === undefined ? '' : 'claude'),
      paneVisibleScreen: () => over.shown ?? (over.typed === undefined ? '' : `${'─'.repeat(20)}\n❯ ${over.box_ ?? over.typed}\n${'─'.repeat(20)}`),
      notifyRestore: { toast: vi.fn(), confirm: vi.fn() }, i18n: { global: { t: (key: string) => key } },
      acquirePaneRebuildLock: over.locks ? acquirePaneRebuildLock : () => (over.locked ? null : () => {}), rebuildingPanes: over.locks ?? new Set<string>(), cancelStalePendingCreate: async () => {},
      switchPending: over.pending ?? { drop: () => {}, movedElsewhere: vi.fn(), successor: () => over.replacedBy },
      sleep: (ms: number) => new Promise<void>((done) => setTimeout(done, ms)),
      pipelineLog: vi.fn(), skipFlagFor: () => '', buildResumeCommand: (_agent: string, sid: string) => `claude --resume ${sid}`,
      stagesApi: { stages: ref([]) }, isPaneMuted: () => false, isPaneFavorite: () => false,
      accountFollow: { has: () => true, remove: vi.fn() }, FOLLOW_SWITCH_AGENT: 'claude',
      messaging: { handOverQueue: vi.fn(), queuedCountFor: () => 0, unregisterPane: vi.fn(), parkWhileEnding: (_id: string, _hold: string, end: () => Promise<void>) => end() }, spawnOrHandBack, onKill, spawnPane,
      accountSpawnPin: () => undefined, noteAccountPicked: vi.fn(), followDirSignedIn: () => true,
      rekeyLineage: vi.fn(), setPaneMuted: vi.fn(), setPaneFavorite: vi.fn(), persistPaneMuted: vi.fn(), persistPaneFavorite: vi.fn(),
      sendQuiet: vi.fn(async () => null), paneOrderSwaps: { begin: vi.fn(), end: () => null, cancel: vi.fn() }, persistPaneOrder: vi.fn(),
      schedulePaneRecoveryCheck: vi.fn(), newPanesStartOnKey: () => over.newPanesOnKey === true,
      backend: { send: vi.fn(async () => ({})) },
    }
    const fns = appFunctions(['quotaPaneReadiness', 'judgeQuotaPaneReadiness', 'checkUsageLimitOnce', 'quotaRestartPane', 'loopResumesAfterFailover', 'rebuildPaneViaResume', 'switchHoldsDraft', 'paneKeptForUser', 'paneNeverUsed', 'paneBoxKnownEmpty'], scope)
    const ev = { transactionId: 'tx-1', agentKey: 'claude', epoch: 8, fromSlotId: 'acct-a', toSlotId: 'acct-b', state: 'committed', switchMode: 'restart', restartStrategy: 'resume' }
    return {
      scope, onKill, spawnPane, ev, inserted,
      ask: () => fns.quotaPaneReadiness('p1', { needsResume: true, transactionId: 'tx-1' }),
      restart: (fresh?: boolean) => fns.quotaRestartPane({ paneId: 'p1', agentKey: 'claude', ...(fresh ? { fresh } : {}) }, ev),
      moveToKey: () => {
        const call = ast.statements.find((n) => ts.isExpressionStatement(n) && n.getText(ast).startsWith('useApiKeyTakeover(')) as ts.ExpressionStatement
        const deps = (call.expression as ts.CallExpression).arguments[1] as ts.ObjectLiteralExpression
        const reopen = deps.properties.find((n) => n.name?.getText(ast) === 'reopen') as ts.PropertyAssignment
        const all: Record<string, unknown> = { ...appDefaults, ...scope, ...fns, reopenOnKey }
        const js = ts.transpileModule(`const reopen = ${reopen.initializer.getText(ast)}`, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
        return new Function(...Object.keys(all), `${js}\nreturn reopen`)(...Object.values(all))('p1', 'key-1') as Promise<unknown>
      },
    }
  }
  const resumed = { outcome: 'resumed', paneId: 'p1-new', termId: 'term-new', sessionId: 'sess-1' }

  it.each([
    ['background work quiet for over 30 minutes', { background: true, quiet: true }, 'background-work'],
    ['text typed over a minute ago', { box: true, hold: () => 'typing' }, 'input-pending'],
  ])('%s keeps the pane from a move to an API key or to the account in use', async (_what, over, reason) => {
    const r = realRestart(over)
    expect(await r.moveToKey()).toBe(reason)
    expect(r.onKill).not.toHaveBeenCalled()
  })

  // No automatic restart may take these from a pane.
  it.each([
    ['background work left by a turn that ended', { status: 'running', background: true }, 'background-work'],
    // The badge stops counting it after 30 minutes without output; it still runs.
    ['background work quiet for over 30 minutes', { background: true, quiet: true }, 'background-work'],
    ['text being typed', { draft: true, hold: (): string => 'typing' }, 'input-pending'],
    // hasDraft drops a minute after the last key; the box on screen still has the line.
    ['text typed over a minute ago', { box: true, hold: (): string => 'typing' }, 'input-pending'],
    ['a question', { status: 'awaiting' }, 'permission-pending'],
    ['typed text, on the limit menu', { draft: true, screen: () => LIMIT_MENU_SCREEN, limitAt: 1 }, 'input-pending'],
  ])('%s keeps the pane where it is, asked or not', async (_what, over, reason) => {
    const r = realRestart(over)
    expect(await r.ask()).toEqual({ ready: false, reason })
    expect(await r.restart()).toEqual({ outcome: 'failed', reason })
    expect(r.onKill).not.toHaveBeenCalled()
  })

  const MINUTE = 60_000
  it('a turn that has printed nothing for minutes is not cut off; the pane goes once it ends', async () => {
    const r = realRestart({ turnAt: Date.now() - 5 * MINUTE })
    expect(await r.ask()).toEqual({ ready: false, reason: 'busy' })
    expect(await r.restart()).toEqual({ outcome: 'failed', reason: 'busy' })
    expect(r.onKill).not.toHaveBeenCalled()
    r.scope.paneTurnCompleteAt.set('p1', Date.now())
    expect(await r.ask()).toMatchObject({ ready: true })
    expect(await r.restart()).toEqual(resumed)
  })

  it('a pane whose screen moves is at work before its CLI has written anything of the turn', async () => {
    const r = realRestart({ status: 'running' })
    expect(await r.ask()).toEqual({ ready: false, reason: 'busy' })
    expect(await r.restart()).toEqual({ outcome: 'failed', reason: 'busy' })
    expect(r.onKill).not.toHaveBeenCalled()
  })

  it('a turn quiet for over 30 minutes is no longer waited for', async () => {
    const r = realRestart({ turnAt: Date.now() - 31 * MINUTE })
    expect(await r.ask()).toMatchObject({ ready: true })
    expect(await r.restart()).toEqual(resumed)
  })

  // No turn end is reported for a turn the limit ended.
  it('a pane its limit stopped without a turn end goes at once; one at work again since does not', async () => {
    const now = Date.now()
    const over = { turnAt: now - 5 * MINUTE, limitSeenAt: now - 4 * MINUTE }
    expect(await realRestart(over).ask()).toMatchObject({ ready: true })
    expect(await realRestart(over).restart()).toEqual(resumed)
    expect(await realRestart({ ...over, turnAt: now - 3 * MINUTE }).ask()).toEqual({ ready: false, reason: 'busy' })
  })

  // The badge knows none of these: the pane reads idle.
  const DIALOGS: Array<[string, string]> = [
    ['a payment to confirm', ' Buy more for this month?\n\n ❯ 1. Go ahead\n   2. Not now\n\n Enter to confirm · Esc to cancel\n'],
    ['a choice of how to sign in', ' How do you want to sign in?\n\n ❯ 1. With a plan\n   2. With a key\n'],
    ['a sign-in code to paste', ' Open the page in your browser.\n\n Paste the code here >\n'],
  ]
  it.each(DIALOGS)('%s on screen is left to the user', async (_what, shown) => {
    const r = realRestart({ shown })
    expect(await r.ask()).toEqual({ ready: false, reason: 'permission-pending' })
    expect(await r.restart()).toEqual({ outcome: 'failed', reason: 'permission-pending' })
    expect(r.onKill).not.toHaveBeenCalled()
  })

  it('a dialog that opens right before the pane is closed is left to the user too', async () => {
    const over: { shown?: string } = {}
    const r = realRestart(over)
    r.scope.paneRefs.p1.serializeScrollback = async () => { over.shown = DIALOGS[1][1]; return 'history' }
    expect(await r.ask()).toMatchObject({ ready: true })
    expect(await r.restart()).toEqual({ outcome: 'failed', reason: 'permission-pending' })
    expect(r.onKill).not.toHaveBeenCalled()
  })

  it('a pane too short for the whole limit menu still moves', async () => {
    const r = realRestart({ limitAt: 1, screen: () => LIMIT_MENU_SCREEN, shown: LIMIT_MENU_SCREEN.split('\n').slice(-5).join('\n') })
    expect(await r.ask()).toMatchObject({ ready: true })
    expect(await r.restart()).toEqual(resumed)
  })

  it('a pane whose conversation could not be looked up is asked again, not given up', async () => {
    expect(await realRestart({ onDisk: null }).ask()).toEqual({ ready: false, reason: 'resume-unknown' })
    // Something was said in it and nothing is there: it stays behind alone.
    expect(await realRestart({ onDisk: false }).ask()).toEqual({ ready: false, reason: 'session-drifted' })
  })

  describe('a pane in which nothing was ever said', () => {
    const NEW = { sessionOnDisk: false, kickoffStatus: 'none' }

    it('moves with the others, as a new conversation', async () => {
      const r = realRestart({ onDisk: false, pane: NEW })
      expect(await r.ask()).toEqual({ ready: true, sessionId: null, resumable: false, fresh: true })
      expect(await r.restart(true)).toEqual({ ...resumed, sessionId: null })
      expect(r.spawnPane.mock.calls[0][0]).toMatchObject({ commandOverride: '', isResume: false, resumeSessionId: undefined, quotaTransactionId: 'tx-1' })
    })

    // 0.2.59 left it where it was.
    it('goes to the login, not to the key new panes start on', async () => {
      const r = realRestart({ onDisk: false, pane: NEW, newPanesOnKey: true })
      expect(await r.restart(true)).toMatchObject({ outcome: 'resumed' })
      expect(r.spawnPane.mock.calls[0][0]).toMatchObject({ followLogin: true, profileId: undefined })
    })

    it('is resumed when it has a conversation by its turn', async () => {
      const r = realRestart({ pane: NEW })
      expect(await r.restart(true)).toEqual(resumed)
      expect(r.spawnPane.mock.calls[0][0]).toMatchObject({ isResume: true, resumeSessionId: 'sess-1' })
    })

    it.each([
      ['its conversation was seen before', { pane: { ...NEW, sessionOnDisk: true } }],
      ['a turn began in it', { pane: NEW, turned: true }],
      ['its task went in', { pane: { ...NEW, kickoffStatus: 'sent' } }],
      ['its task may have gone in', { pane: { ...NEW, kickoffStatus: 'unverified' } }],
      ['it ran into a limit', { pane: NEW, limitAt: 1 }],
      ['the user sent something in it', { pane: NEW, sent: 'hi' }],
      ['Navide typed into it', { pane: NEW, injected: true }],
    ])('is not taken for one when %s', async (_what, over) => {
      const r = realRestart({ onDisk: false, ...over })
      expect(await r.ask()).toMatchObject({ ready: false })
    })

    it('stays, and is asked again, while its input box is not known to be empty', async () => {
      expect(await realRestart({ onDisk: false, pane: NEW, boxEmpty: () => false }).ask()).toEqual({ ready: false, reason: 'resume-unknown' })
      expect(await realRestart({ onDisk: false, pane: NEW, box: true }).ask()).toEqual({ ready: false, reason: 'input-pending' })
    })

    it('is not closed when something may be in its box by its turn', async () => {
      const r = realRestart({ onDisk: false, pane: NEW, boxEmpty: () => false })
      expect(await r.restart(true)).toMatchObject({ outcome: 'failed' })
      expect(r.onKill).not.toHaveBeenCalled()
    })

    it('is not closed when something was sent in it while the switch was looked up, though it is on the limit menu', async () => {
      const over: Parameters<typeof realRestart>[0] = { onDisk: false, pane: NEW }
      const r = realRestart(over)
      r.scope.quotaFailover.commitStands.mockImplementation(async () => {
        Object.assign(over, { sent: 'hi', screen: () => LIMIT_MENU_SCREEN })
        return true
      })
      expect(await r.restart(true)).toMatchObject({ outcome: 'failed' })
      expect(r.onKill).not.toHaveBeenCalled()
    })

    it('is not closed when only this window says so, or a turn began since', async () => {
      const unmarked = realRestart({ onDisk: false, pane: NEW })
      expect(await unmarked.restart()).toEqual({ outcome: 'failed', reason: 'not-resumable' })
      const since = realRestart({ onDisk: false, pane: NEW, turned: true })
      expect(await since.restart(true)).toEqual({ outcome: 'failed', reason: 'not-resumable' })
      for (const r of [unmarked, since]) expect(r.onKill).not.toHaveBeenCalled()
    })
  })

  // 12-25: it was opened as a new pane, so it ran on the API key the user
  // chose for new panes though the account switched to had quota.
  it('goes to the account switched to, not to the key chosen for new panes', async () => {
    const r = realRestart()
    expect(await r.restart()).toEqual(resumed)
    expect(r.spawnPane.mock.calls[0][0]).toMatchObject({ profileId: undefined, reopenedFrom: 'acct-a', quotaTransactionId: 'tx-1' })
  })

  it('one the switch left behind that follows later goes to the login, not to the key new panes start on', async () => {
    const late = realRestart({ newPanesOnKey: true })
    Object.assign(late.ev, { transactionId: 'tx-f', followsTransactionId: 'tx-1' })
    expect(await late.restart()).toEqual(resumed)
    expect(late.spawnPane.mock.calls[0][0]).toMatchObject({ followLogin: true, profileId: undefined, resumeSessionId: 'sess-1', quotaTransactionId: 'tx-f' })
    // With the others at the switch: as in 0.2.59, and a fixed one is not let loose.
    const atOnce = realRestart({ newPanesOnKey: true })
    expect(await atOnce.restart()).toEqual(resumed)
    expect(atOnce.spawnPane.mock.calls[0][0].followLogin).toBe(false)
    const fixed = realRestart({ newPanesOnKey: true })
    fixed.scope.accountFollow.has = () => false
    Object.assign(fixed.ev, { followsTransactionId: 'tx-1' })
    expect(await fixed.restart()).toEqual(resumed)
    expect(fixed.spawnPane.mock.calls[0][0]).toMatchObject({ followLogin: false, profileId: 'acct-b' })
  })

  it('a pane fixed to its account names the account switched to', async () => {
    const r = realRestart()
    r.scope.accountFollow.has = () => false
    expect(await r.restart()).toEqual(resumed)
    expect(r.spawnPane.mock.calls[0][0]).toMatchObject({ profileId: 'acct-b', reopenedFrom: 'acct-a' })
  })

  // The user's own switch restarts the same panes, each in its turn (12-28:
  // "3 of 5 not restarted" and a switch left partial, with every pane back).
  describe('a pane the user\'s own switch restarts too', () => {
    // Reported as the restart itself: the pane now in its place, with its terminal.
    // `elsewhere`: refused by the backend, it is said as restarted elsewhere instead (useQuotaFailover).
    const back = (id: string) => ({ outcome: 'resumed', paneId: id, termId: `term-${id}`, sessionId: 'sess-1', elsewhere: true })
    const put = (r: ReturnType<typeof realRestart>, id: string, keep = false): void => {
      r.scope.panes.value = [...(keep ? r.scope.panes.value : []), { id, pinnedSessionId: 'sess-1', profileId: 'acct-b' }]
      r.scope.paneRefs[id] = { sessionId: `term-${id}`, status: 'running' }
    }
    const replaced = (r: ReturnType<typeof realRestart>): void => put(r, 'p1-new')

    it('is not a failed restart once that switch has put a new pane in its place', async () => {
      const r = realRestart({ replacedBy: 'p1-new' })
      replaced(r)
      expect(await r.restart()).toEqual(back('p1-new'))
      expect(r.onKill).not.toHaveBeenCalled()
      expect(r.spawnPane).not.toHaveBeenCalled()
    })

    it('waits for the terminal of the pane put in its place, and without one says only that it is elsewhere', async () => {
      const r = realRestart({ replacedBy: 'p1-new' })
      r.scope.panes.value = [{ id: 'p1-new', pinnedSessionId: 'sess-1', profileId: 'acct-b' }]
      r.scope.paneRefs['p1-new'] = { sessionId: null, status: 'starting' }
      setTimeout(() => { r.scope.paneRefs['p1-new'].sessionId = 'term-p1-new' }, 300)
      expect(await r.restart()).toEqual(back('p1-new'))
      // Closed again before its CLI came up.
      const gone = realRestart({ replacedBy: 'p1-new' })
      gone.scope.panes.value = [{ id: 'p1-new', pinnedSessionId: 'sess-1', profileId: 'acct-b' }]
      setTimeout(() => { gone.scope.panes.value = [] }, 300)
      expect(await gone.restart()).toEqual({ outcome: 'failed', reason: 'restarted-elsewhere' })
    })

    it('is not a failed restart when that switch was restarting it and has finished', async () => {
      const r = realRestart({ replacedBy: 'p1-new', locked: true })
      put(r, 'p1-new', true)
      expect(await r.restart()).toEqual(back('p1-new'))
      expect(r.onKill).not.toHaveBeenCalled()
    })

    it('is still a failed restart when nothing took its place', async () => {
      const gone = realRestart({})
      gone.scope.panes.value = []
      expect(await gone.restart()).toEqual({ outcome: 'failed', reason: 'missing-pane' })
      expect(await realRestart({ locked: true }).restart()).toEqual({ outcome: 'failed', reason: 'locked' })
      // The pane named as its replacement is gone as well.
      const both = realRestart({ replacedBy: 'p1-new' })
      both.scope.panes.value = []
      expect(await both.restart()).toEqual({ outcome: 'failed', reason: 'missing-pane' })
    })

    // Both at once, on the real list of the user's switch and the real lock.
    const listed = (): ReturnType<typeof createSwitchPendingPanes> => {
      const pending = createSwitchPendingPanes({ log: () => {}, attention: () => {} })
      pending.track('p1', { agentKey: 'claude', workspace: '/ws', target: 'acct-b' })
      return pending
    }
    const seen = { needsUser: false, stoppedBackground: false }

    it('restarted by the automatic switch first: the user\'s switch, reaching it later, counts no failure', async () => {
      const pending = listed()
      const r = realRestart({ pending })
      expect(await r.restart()).toEqual(resumed)
      // The user's switch comes to p1 in its turn: it is gone, p1-new is in its place.
      expect(r.scope.panes.value.some((p) => p.id === 'p1')).toBe(false)
      expect(pending.finish('p1', 'missing-pane', 'acct-b', seen)).toEqual({ failed: false })
      expect(pending.has('p1')).toBe(false)
    })

    it('the pane it reports back, refused as opened before the switch was recorded: the backend is told restarted elsewhere', async () => {
      const pending = listed()
      const locks = new Set<string>()
      const r = realRestart({ pending, locks })
      const release = acquirePaneRebuildLock(locks, ['p1', 'sess-1'])!
      // The real restart above, behind the real reporting of it, on a backend that refuses the pane.
      const settles: Record<string, unknown>[] = []
      const handlers = new Map<string, (payload: unknown) => void>()
      const status = ref('connected')
      const backend = {
        status,
        send: async (type: string, payload: Record<string, unknown>) => {
          if (type !== 'quota_failover.settle') return { ok: true, payload: type === 'quota_failover.get_state' ? { policy: { mode: 'ask', updatedAt: '' }, incidents: [], transactions: [], recentIncidents: [], recentTransactions: [], epochs: {}, unreconciled: {} } : {}, error: null }
          settles.push(payload)
          return payload.outcome === 'resumed'
            ? { ok: false, payload: null, error: { code: 'BAD_RESTART_PROOF', message: 'refused', details: { reason: 'started-before-commit' } } }
            : { ok: true, payload: { transaction: { id: 'tx-1', panes: [] } }, error: null }
        },
        on: (type: string, cb: (payload: unknown) => void) => { handlers.set(type, cb); return () => handlers.delete(type) },
      }
      const failover = useQuotaFailover()
      failover.__resetQuotaFailoverForTest()
      failover.initQuotaFailover(backend as never, {
        ownsPane: (id: string) => id === 'p1' || id === 'p1-user', paneTermId: (id: string) => (id === 'p1' ? 'term-1' : `term-${id}`), paneSessionId: () => 'sess-1',
        paneReadiness: () => ({ ready: true, sessionId: 'sess-1', resumable: true }), restartPane: () => r.restart(), openNewConversation: vi.fn(),
        confirmNewConversation: vi.fn(), confirmLiveIsCurrent: vi.fn(), agentLabel: () => 'Claude', slotLabel: () => 'B',
        onSwitchCommitted: vi.fn(), onIncidentReady: vi.fn(), onSwitchRefused: vi.fn(),
      } as unknown as QuotaFailoverHooks)
      try {
        handlers.get('quota_failover.commit')!({
          transactionId: 'tx-1', incidentId: 'inc-1', agentKey: 'claude', authScope: 'claude', fromSlotId: 'acct-a', toSlotId: 'acct-b',
          epoch: 8, switchMode: 'restart', restartStrategy: 'resume', state: 'committed', needsLogin: false, needsLoginReason: null,
          panes: [{ paneId: 'p1', termId: 'term-1', agentKey: 'claude', workspacePath: '/ws' }],
        } satisfies CommitEvent)
        await new Promise((done) => setTimeout(done, 300))
        put(r, 'p1-user')
        pending.replaced('p1', 'p1-user')
        release()
        await new Promise((done) => setTimeout(done, 600))
        expect(settles).toEqual([
          { transaction_id: 'tx-1', pane_id: 'p1', outcome: 'resumed', new_pane_id: 'p1-user', term_id: 'term-p1-user', session_id: 'sess-1' },
          { transaction_id: 'tx-1', pane_id: 'p1', outcome: 'failed', reason: 'restarted-elsewhere' },
        ])
        expect(r.onKill).not.toHaveBeenCalled()
      } finally {
        failover.__resetQuotaFailoverForTest()
      }
    })

    it('being restarted by the user\'s switch when the automatic one arrives: that one waits, then reports it back', async () => {
      const pending = listed()
      const locks = new Set<string>()
      const r = realRestart({ pending, locks })
      // The user's switch is in the middle of p1: it holds the lock, the new pane is not in yet.
      const release = acquirePaneRebuildLock(locks, ['p1', 'sess-1'])!
      let answer: unknown
      const automatic = r.restart().then((outcome: unknown) => { answer = outcome })
      await new Promise((done) => setTimeout(done, 600))
      expect(answer).toBeUndefined()
      // It finishes: the new pane is in, the list names it, the lock is free.
      put(r, 'p1-user')
      pending.replaced('p1', 'p1-user')
      release()
      await automatic
      expect(answer).toEqual(back('p1-user'))
      expect(r.onKill).not.toHaveBeenCalled()
      expect(r.spawnPane).not.toHaveBeenCalled()
      // The user's own restart of it went through: no failure on that side either.
      expect(pending.finish('p1', undefined, 'acct-b', seen)).toEqual({ failed: false })
    })

    it('restarted twice by the user\'s switches before the automatic one arrives: the last pane is the one back', async () => {
      const pending = listed()
      const r = realRestart({ pending })
      pending.replaced('p1', 'p1-user')
      pending.replaced('p1-user', 'p1-again')
      put(r, 'p1-again')
      // The list is tidied between restarts; the pane in between is closed.
      pending.prune(new Set(['p1-again']))
      expect(await r.restart()).toEqual(back('p1-again'))
      expect(r.spawnPane).not.toHaveBeenCalled()
    })

    it('being restarted by the user\'s switch, which then leaves it as it was: restarted once more, the lock being free', async () => {
      const locks = new Set<string>()
      const r = realRestart({ pending: listed(), locks })
      const release = acquirePaneRebuildLock(locks, ['p1', 'sess-1'])!
      const automatic = r.restart()
      setTimeout(release, 300)
      expect(await automatic).toEqual(resumed)
      expect(r.spawnPane).toHaveBeenCalledTimes(1)
    })

    it('locked again at that one more try: a failed restart, and no third try', async () => {
      const locks = new Set<string>()
      const r = realRestart({ pending: listed(), locks })
      const release = acquirePaneRebuildLock(locks, ['p1', 'sess-1'])!
      const automatic = r.restart()
      // Free of the pane's own lock for a moment, then its conversation is taken again.
      setTimeout(() => { release(); acquirePaneRebuildLock(locks, ['sess-1']) }, 300)
      expect(await automatic).toEqual({ outcome: 'failed', reason: 'locked' })
      expect(r.spawnPane).not.toHaveBeenCalled()
      expect(r.onKill).not.toHaveBeenCalled()
    })

    it('names its own replacement for a switch of the user that reaches the old pane later', async () => {
      const r = realRestart({})
      expect(await r.restart()).toEqual(resumed)
      expect(r.scope.switchPending.movedElsewhere).toHaveBeenCalledWith('p1', 'p1-new')
    })
  })

  it('a replacement whose CLI did not start is a failed restart, not a resumed one', async () => {
    expect(await realRestart({ startFails: true }).restart()).toEqual({ outcome: 'failed', reason: 'spawn-failed' })
  })

  it('is ready and restarted once the background work and the typed text are gone', async () => {
    const over = { status: 'idle', background: true, draft: true }
    const r = realRestart(over)
    expect(await r.ask()).toEqual({ ready: false, reason: 'input-pending' })
    r.scope.paneRefs.p1.hasDraft = false
    expect(await r.ask()).toEqual({ ready: false, reason: 'background-work' })
    over.background = false
    expect(await r.ask()).toMatchObject({ ready: true })
    expect(await r.restart()).toEqual(resumed)
  })

  // Review 12-25: the switch clears the flag of the pane it left behind too,
  // which then waited for hours and was not told to carry on.
  it('a pane left on the limit menu for its typed text follows once that is gone, and is told to carry on', async () => {
    const over = { draft: true, held: false, status: 'running', hold: () => 'mid-turn', screen: () => LIMIT_MENU_SCREEN, limitAt: Date.now() }
    const r = realRestart(over)
    expect(await r.ask()).toEqual({ ready: false, reason: 'input-pending' })
    over.held = true
    r.scope.panes.value[0].usageLimitAt = null
    expect(await r.ask()).toMatchObject({ ready: false })
    r.scope.paneRefs.p1.hasDraft = false
    expect(await r.ask()).toMatchObject({ ready: true })
    expect(await r.restart()).toEqual(resumed)
    expect(r.scope.armFailoverContinue).toHaveBeenCalledTimes(1)
  })

  describe('typed text that can all be read', () => {
    beforeEach(() => { vi.useFakeTimers(); leftoverStash.reset() })
    afterEach(() => { vi.clearAllTimers(); vi.useRealTimers() })
    const TYPED = 'half a line'

    it('goes along: the pane is restarted, and the text is back in the box, not sent', async () => {
      const r = realRestart({ draft: true, typed: TYPED, hold: () => 'typing' })
      expect(await r.ask()).toMatchObject({ ready: true })
      expect(await r.restart()).toEqual(resumed)
      await vi.advanceTimersByTimeAsync(3_000)
      expect(r.inserted).toEqual([TYPED])
      expect(r.scope.armPaneContinue).not.toHaveBeenCalled()
    })

    it('waits for the word to carry on to go in first, so it is not sent with it', async () => {
      const r = realRestart({ draft: true, typed: TYPED, hold: () => 'typing', limitAt: Date.now() })
      expect(await r.ask()).toMatchObject({ ready: true })
      r.scope.armFailoverContinue.mockImplementation((id: string) => r.scope.paneContinues.arm(id, 'carry on', Date.now()))
      expect(await r.restart()).toEqual(resumed)
      await vi.advanceTimersByTimeAsync(5_000)
      expect(r.inserted).toEqual([])
      r.scope.paneContinues.drop('p1-new')
      await vi.advanceTimersByTimeAsync(2_000)
      expect(r.inserted).toEqual([TYPED])
    })

    it.each([
      ['with something to say of what was cut off', { background: true, errored: true, limitAt: 1, turnAt: 1_000, turnEndAt: 2_000 }],
      ['with nothing to say', {}],
    ])('waits for the whole of the loop\'s message, %s', async (_what, more) => {
      const r = realRestart({ draft: true, typed: TYPED, hold: () => 'typing', loop: true, ...more })
      r.scope.armPaneContinue.mockImplementation((id: string, text: string) => r.scope.paneContinues.arm(id, text, 0))
      expect(await r.restart()).toEqual(resumed)
      await vi.advanceTimersByTimeAsync(3_000)
      expect(r.inserted).toEqual([])
      // What startLoopLimitWatcher does once the pane is back at its prompt.
      const pane = r.scope.panes.value[0]
      let typed = false
      const { resumeLoopAfterFailover } = appFunctions(['resumeLoopAfterFailover'], {
        ...r.scope,
        fireLoopResume: async () => {
          await new Promise((done) => setTimeout(done, 3_000))
          typed = true
          pane.loopWaitUntil = null
          return true
        },
      })
      r.scope.loopFailoverResumeArmed.delete('p1-new')
      const sent = resumeLoopAfterFailover('p1-new')
      await vi.advanceTimersByTimeAsync(2_500)
      expect([typed, r.inserted]).toEqual([false, []])
      await vi.advanceTimersByTimeAsync(2_500)
      await sent
      expect([typed, r.inserted]).toEqual([true, [TYPED]])
    })

    it.each([
      ['it is being typed right now', { typed: TYPED }, 1_000],
      ['the box shows only the summary of a paste nobody kept', { typed: '', box_: '[Pasted text #1 +20 lines]' }, 60_000],
    ])('stays while %s', async (_why, more, ago) => {
      const r = realRestart({ draft: true, hold: () => 'typing', ...more, keyAt: Date.now() - ago })
      expect(await r.ask()).toEqual({ ready: false, reason: 'input-pending' })
      expect(await r.restart()).toEqual({ outcome: 'failed', reason: 'input-pending' })
      expect(r.onKill).not.toHaveBeenCalled()
    })

    it('stays when it is typed in again right before the pane is closed', async () => {
      const r = realRestart({ draft: true, typed: TYPED, hold: () => 'typing' })
      r.scope.paneRefs.p1.serializeScrollback = async () => { r.scope.paneRefs.p1.lastUserKeyAt = Date.now(); return 'history' }
      expect(await r.ask()).toMatchObject({ ready: true })
      expect(await r.restart()).toEqual({ outcome: 'failed', reason: 'input-pending' })
      expect(r.onKill).not.toHaveBeenCalled()
    })

    it('does not take background work or a permission prompt with it', async () => {
      const typed = { draft: true, typed: TYPED, hold: () => 'typing' }
      expect(await realRestart({ ...typed, background: true }).ask()).toEqual({ ready: false, reason: 'background-work' })
      expect(await realRestart({ ...typed, status: 'awaiting' }).ask()).toEqual({ ready: false, reason: 'permission-pending' })
    })
  })

  // Its account being spent, or the limit menu without that, does not say its CLI was stopped.
  it.each([
    ['the account it runs on is spent', { limitAt: 1 }],
    ['the limit menu is up, but nothing says its account ran out', { screen: () => LIMIT_MENU_SCREEN }],
  ])('background work is waited for while only %s', async (_what, over) => {
    const r = realRestart({ background: true, ...over })
    expect(await r.ask()).toEqual({ ready: false, reason: 'background-work' })
    expect(await r.restart()).toEqual({ outcome: 'failed', reason: 'background-work' })
    expect(r.onKill).not.toHaveBeenCalled()
  })

  it.each([
    ['on the limit menu', { screen: () => LIMIT_MENU_SCREEN, limitAt: 1 }],
    ['on the limit menu, left behind before', { screen: () => LIMIT_MENU_SCREEN, held: true }],
    ['at the limit sentence, the badge still running for the work', { status: 'running', refused: true, limitAt: 1, turnAt: 1_000, limitSeenAt: 2_000 }],
    ['by the log of the turn the limit ended', { status: 'running', errored: true, limitAt: 1, turnAt: 1_000, turnEndAt: 2_000 }],
  ])('a CLI its limit stopped goes on at once, and is told which background work ended: %s', async (_what, row: Record<string, any>) => {
    const over: NonNullable<Parameters<typeof realRestart>[0]> = { background: true, ...row }
    const r = realRestart(over)
    r.scope.armPaneContinue.mockImplementation((id: string, text: string) => r.scope.paneContinues.arm(id, text, 0))
    expect(await r.ask()).toMatchObject({ ready: true })
    // The switch clears its flag, and it is judged by the new account from here on.
    r.scope.panes.value[0].usageLimitAt = null
    over.refused = over.errored = over.held = false
    expect(await r.restart()).toEqual(resumed)
    expect(r.scope.armFailoverContinue).toHaveBeenCalledTimes(1)
    expect(r.scope.paneContinues.carry('p1-new')).toMatchObject({ background: ['bash-1'] })
    expect(r.scope.paneContinues.text('p1-new')).toContain('cli-account.carry-background')
  })

  it('background work is waited for again once a CLI its limit had stopped went on', async () => {
    const r = realRestart({ background: true, limitAt: 1, screen: () => LIMIT_MENU_SCREEN })
    expect(await r.ask()).toMatchObject({ ready: true })
    r.scope.panes.value[0].usageLimitAt = null
    r.scope.paneRefs.p1.readScreenTail = () => ''
    r.scope.paneTurnActiveAt.set('p1', Date.now() + 1_000)
    r.scope.paneTurnCompleteAt.set('p1', Date.now() + 2_000)
    expect(await r.restart()).toEqual({ outcome: 'failed', reason: 'background-work' })
    expect(r.onKill).not.toHaveBeenCalled()
  })

  it('a CLI its limit stopped that just took in a message is not cut off', async () => {
    const r = realRestart({ status: 'running', background: true, errored: true, limitAt: 1, turnAt: 1_000, turnEndAt: 2_000 })
    r.scope.paneConsumedDelivery.set('p1', { recordAt: Date.now(), receivedAt: Date.now() })
    expect(await r.ask()).toEqual({ ready: false, reason: 'busy' })
  })

  it('a CLI at work again since its limit stopped a turn is not cut off', async () => {
    const r = realRestart({ status: 'running', background: true, errored: true, turnAt: Date.now() })
    expect(await r.ask()).toEqual({ ready: false, reason: 'busy' })
  })

  it.each([
    ['put as text', { kind: 'question' }],
    ['put as a menu', { kind: 'permission', asks: 'AskUserQuestion' }],
    ['only the screen tells', { kind: 'permission', shown: ' Which one?\n\n ❯ 1. This\n   2. That\n   3. Type something.\n' }],
  ])('a question goes along and is asked again: %s', async (_what, more) => {
    const r = realRestart({ status: 'awaiting', ...more })
    r.scope.paneLastActiveAt.set('p1', 1)
    expect(await r.ask()).toMatchObject({ ready: true })
    expect(await r.restart()).toEqual(resumed)
    expect(r.scope.armPaneContinue).toHaveBeenCalledTimes(1)
    expect(r.scope.armPaneContinue).toHaveBeenCalledWith('p1-new', expect.stringContaining('cli-account.carry-question'))
  })

  // 12-26: the backend reads the open turn as work and held every pane of the
  // user's own switch for it, until it was cancelled after 30 minutes.
  const QUESTION = ' Which one?\n\n ❯ 1. This\n   2. That\n   3. Type something.\n'
  const askedAt = Date.now() - 10 * MINUTE
  const onQuestion = (more = {}) => {
    const r = realRestart({ status: 'awaiting', kind: 'permission', asks: 'AskUserQuestion', askedAt, shown: QUESTION, ...more })
    r.scope.paneLastActiveAt.set('p1', 1)
    return r
  }
  it('says that its agent is on a question, which is asked again after the restart', async () => {
    const r = onQuestion()
    expect(await r.ask()).toEqual({ ready: true, sessionId: 'sess-1', resumable: true, asks: true })
    expect(await r.restart()).toEqual(resumed)
    expect(r.scope.armPaneContinue).toHaveBeenCalledWith('p1-new', expect.stringContaining('cli-account.carry-question'))
  })

  it.each([
    ['a key was pressed on it', { keyAt: askedAt + MINUTE }],
    ['a row of it is ticked', { shown: ' Which ones?\n\n ❯ 1. [✔] This\n   2. [ ] That\n   3. [ ] Type something\n' }],
    ['an answer is being written in its last row', { shown: ' Which one?\n\n   1. This\n   2. That\n ❯ 3. the blue\n   4. Chat about this\n' }],
    ['it is not known since when it is up', { askedAt: 0 }],
    ['it is not on screen', { shown: '' }],
    ['the box is a permission one', { asks: 'Bash:1234', shown: ' Run this?\n\n ❯ 1. Yes\n   2. No\n' }],
    ['the box is a permission one, with a question quoted above it', { asks: 'Bash:1234' }],
    ["the box is the CLI's folder trust", { asks: undefined, shown: ' Do you trust the files in this folder?\n\n ❯ 1. Yes, proceed\n   2. No, exit\n' }],
    ['the limit menu is up', { screen: () => LIMIT_MENU_SCREEN, limitAt: 1 }],
    ['it is at work', { status: 'running', kind: undefined }],
    ['it is idle', { status: 'idle', kind: undefined }],
  ])('does not say so when %s', async (_what, more) => {
    expect(await onQuestion(more).ask()).not.toHaveProperty('asks')
  })

  it('does not say so when nothing would ask the question again', async () => {
    const r = onQuestion()
    r.scope.paneLastActiveAt.clear()
    expect(await r.ask()).not.toHaveProperty('asks')
  })

  it('an answer begun after it said so is neither lost nor sent: the pane waits for the user', async () => {
    const r = onQuestion()
    expect(await r.ask()).toMatchObject({ ready: true, asks: true })
    r.scope.paneRefs.p1.lastUserKeyAt = askedAt + MINUTE
    expect(await r.restart()).toMatchObject({ outcome: 'failed' })
    expect(r.onKill).not.toHaveBeenCalled()
    expect(await r.ask()).toMatchObject({ ready: false })
    // Answered, and that turn ended on a question put as text: nothing holds it any more.
    Object.assign(r.scope.paneRefs.p1, { awaitingKind: 'question', awaitingHeld: () => ({ key: '', since: 0 }) })
    r.scope.paneTurnCompleteAt.set('p1', Date.now() + 1)
    expect(await r.ask()).toEqual({ ready: true, sessionId: 'sess-1', resumable: true })
  })

  // Told to carry on, its agent would take that for the answer.
  it('a pane whose turn ended on a question comes back with nothing said, its account spent or not', async () => {
    const r = realRestart({ status: 'awaiting', kind: 'question', limitAt: Date.now(), turnAt: 1_000, turnEndAt: 2_000 })
    r.scope.paneLastActiveAt.set('p1', 1_000)
    expect(await r.ask()).toMatchObject({ ready: true })
    expect(await r.restart()).toEqual(resumed)
    expect(r.scope.armFailoverContinue).not.toHaveBeenCalled()
    expect(r.scope.armPaneContinue).not.toHaveBeenCalled()
  })

  const RESUME_MENU = [
    ' This session is 12h 3m old and 354.4k tokens.',
    ' Resuming the full session uses a lot of your usage limits. Resuming from a summary uses less.',
    ' ❯ 1. Resume from summary (instant, recommended)',
    '   2. Resume full session as-is',
    "   3. Don't ask me again",
    ' Enter to confirm · Esc to cancel',
  ].join('\n')
  it('a pane Navide opened that is still on the resume menu goes along, with nothing said', async () => {
    const r = realRestart({ status: 'awaiting', shown: RESUME_MENU, openedByNavide: true })
    r.scope.paneLastActiveAt.set('p1', 1)
    expect(await r.ask()).toMatchObject({ ready: true })
    expect(await r.restart()).toEqual(resumed)
    expect(r.scope.armPaneContinue).not.toHaveBeenCalled()
  })

  // Its limit's, though it reads as a dialog of the user's: no row is pressed, nothing is asked again.
  it('a menu with a paid row goes along at the limit, and is left to the user without one', async () => {
    const PAID = ' You have reached your usage limit.\n\n ❯ 1. Wait for the limit to reset\n   2. Buy more credits\n\n Enter to confirm · Esc to cancel'
    const over = { status: 'awaiting', shown: PAID, screen: () => PAID }
    const r = realRestart({ ...over, limitAt: Date.now() })
    r.scope.paneLastActiveAt.set('p1', 1)
    expect(await r.ask()).toMatchObject({ ready: true })
    expect(await r.restart()).toEqual(resumed)
    expect(r.scope.backend.send).not.toHaveBeenCalledWith('terminal.input', expect.anything())
    expect(r.scope.armPaneContinue).not.toHaveBeenCalledWith('p1-new', expect.stringContaining('cli-account.carry-question'))
    const kept = realRestart(over)
    expect(await kept.ask()).toEqual({ ready: false, reason: 'permission-pending' })
    expect(await kept.restart()).toMatchObject({ outcome: 'failed' })
    expect(kept.onKill).not.toHaveBeenCalled()
  })

  // Both name a charge, and a pane left behind by a switch is asked about again.
  const NAMES_A_CHARGE = [['its limit lit', { limitAt: 1 }], ['left behind by a switch', { held: true }]] as const
  const PAID_BOX = ' Bash command\n\n   Switch to extra usage\n Do you want to proceed?\n ❯ 1. Yes\n   2. No, and tell Claude what to do differently (esc)'
  it.each(NAMES_A_CHARGE)('a permission box that names a charge is left to the user: %s', async (_what, more) => {
    const r = realRestart({ status: 'awaiting', shown: PAID_BOX, screen: () => PAID_BOX, asks: 'Bash:1', ...more })
    expect(await r.ask()).toEqual({ ready: false, reason: 'permission-pending' })
    expect(await r.restart()).toMatchObject({ outcome: 'failed' })
    expect(r.onKill).not.toHaveBeenCalled()
  })

  it.each(NAMES_A_CHARGE)('a question with a row that pays is asked again: %s', async (_what, more) => {
    const shown = ' How should I go on?\n\n ❯ 1. Buy more credits\n   2. Wait\n   3. Type something.\n'
    const r = realRestart({ status: 'awaiting', shown, screen: () => shown, asks: 'AskUserQuestion', ...more })
    r.scope.armPaneContinue.mockImplementation((id: string, text: string) => r.scope.paneContinues.arm(id, text, 0))
    r.scope.paneLastActiveAt.set('p1', 1)
    expect(await r.ask()).toMatchObject({ ready: true })
    expect(await r.restart()).toEqual(resumed)
    expect(r.scope.paneContinues.carry('p1-new')).toMatchObject({ question: true })
  })

  // The end of the turn drops the hold (markTurnComplete, useTerminal.statusBadge).
  it('a menu with a paid row still moves after a permission box was up in the same pane', async () => {
    const menu = ' You have reached your usage limit.\n\n ❯ 1. Wait for the limit to reset\n   2. Buy more credits\n\n Enter to confirm · Esc to cancel'
    const over = { status: 'awaiting', shown: PAID_BOX, screen: (): string => over.shown, asks: 'Bash:1', limitAt: Date.now() }
    const r = realRestart(over)
    expect(await r.ask()).toEqual({ ready: false, reason: 'permission-pending' })
    over.asks = ''
    over.shown = menu
    expect(await r.ask()).toMatchObject({ ready: true })
    expect(await r.restart()).toEqual(resumed)
    expect(r.scope.backend.send).not.toHaveBeenCalledWith('terminal.input', expect.anything())
  })

  it.each([
    ['of a pane the user opened', {}],
    ['a key was pressed on', { openedByNavide: true, keyAt: 1 }],
    ['with a row that pays', { openedByNavide: true, shown: RESUME_MENU.replace("Don't ask me again", 'Switch to usage credits') }],
  ])('the resume menu %s is left to the user', async (_what, more) => {
    const r = realRestart({ status: 'awaiting', shown: RESUME_MENU, ...more })
    expect(await r.ask()).toEqual({ ready: false, reason: 'permission-pending' })
    expect(await r.restart()).toMatchObject({ outcome: 'failed' })
    expect(r.onKill).not.toHaveBeenCalled()
  })

  const TRUST_MENU = ' Do you trust the files in this folder?\n\n ❯ 1. Yes, proceed\n   2. No, exit\n'
  it.each([
    ['a permission prompt', { kind: 'permission', asks: 'Bash' }, 'permission-pending'],
    ["the CLI's own folder trust prompt", { kind: 'permission', shown: TRUST_MENU }, 'permission-pending'],
    ['a prompt nobody recognizes', { shown: ' Continue?\n\n ❯ 1. Yes\n   2. No\n' }, 'permission-pending'],
    ["Navide's own question about the folder", { kind: 'question', hold: () => 'folder-ask' }, 'refused'],
    ['a question over background work', { kind: 'question', background: true }, 'background-work'],
  ])('%s is left to the user', async (_what, more, reason) => {
    const r = realRestart({ status: 'awaiting', ...more })
    expect(await r.ask()).toEqual({ ready: false, reason })
    expect(await r.restart()).toMatchObject({ outcome: 'failed' })
    expect(r.onKill).not.toHaveBeenCalled()
  })

  // The loop's own text neither asks again nor names what was stopped.
  it.each([
    ['a question', { status: 'awaiting', kind: 'question' }, 'cli-account.carry-question'],
    ['background work its limit ended', { background: true, screen: () => LIMIT_MENU_SCREEN, limitAt: 1 }, 'cli-account.carry-background'],
    ['nothing', {}, undefined],
  ])('a loop the switch cut off from %s is still owed the word of it', async (_what, over, said) => {
    const r = realRestart({ loop: true, ...over })
    r.scope.armPaneContinue.mockImplementation((id: string, text: string) => r.scope.paneContinues.arm(id, text, 0))
    r.scope.paneLastActiveAt.set('p1', 1)
    expect(await r.restart()).toEqual(resumed)
    expect(r.scope.loopFailoverResumeArmed.has('p1-new')).toBe(true)
    const owed = r.scope.paneContinues.lend('p1-new')?.text
    if (said) expect(owed).toContain(said)
    else expect(owed).toBeUndefined()
  })

  it('a pane left behind that runs into the same limit later, its flag not lit again, follows and is told to carry on', async () => {
    const r = realRestart({ held: true, status: 'running', hold: () => 'mid-turn', screen: () => LIMIT_MENU_SCREEN })
    expect(await r.ask()).toMatchObject({ ready: true })
    expect(await r.restart()).toEqual(resumed)
    expect(r.scope.armFailoverContinue).toHaveBeenCalledTimes(1)
  })

  it('a pane on the limit menu is ready, and is restarted though its badge reads running', async () => {
    const r = realRestart({ status: 'running', hold: () => 'mid-turn', screen: () => LIMIT_MENU_SCREEN, limitAt: Date.now() })
    expect(await r.ask()).toMatchObject({ ready: true })
    // The commit's cli_profiles.changed clears the flag before the restart.
    r.scope.panes.value[0].usageLimitAt = null
    expect(await r.restart()).toEqual(resumed)
  })

  it.each([
    ['a turn (a message from another pane)', 'mid-turn', 'running', 'busy'],
    ['a permission prompt', 'not-ready', 'awaiting', 'permission-pending'],
    ['a key just pressed', 'typing', 'idle', 'busy'],
  ])('%s that began after the answer is not cut off', async (_what, held, status, reason) => {
    let hold: string | null = null
    const r = realRestart({ hold: () => hold })
    expect(await r.ask()).toMatchObject({ ready: true })
    hold = held
    r.scope.paneRefs.p1.displayStatus = status
    expect(await r.restart()).toEqual({ outcome: 'failed', reason })
    expect(r.onKill).not.toHaveBeenCalled()
  })

  it('a pane that is running for another reason is not called ready', async () => {
    // A message it was sent and has not read yet: a restart would lose it.
    const r = realRestart({ status: 'running' })
    expect(await r.ask()).toEqual({ ready: false, reason: 'busy' })
  })

  it('a switch that is over by its turn: the pane goes to the account in use, not closed for a restart the backend refuses', async () => {
    // Still on the limit menu, its badge reading running.
    const r = realRestart({ stands: false, live: 'acct-c', status: 'running', hold: () => 'mid-turn', screen: () => LIMIT_MENU_SCREEN })
    r.scope.failoverInterruptedPanes.set('p1', 'tx-1')
    expect(await r.restart()).toEqual(resumed)
    expect(r.onKill).toHaveBeenCalledTimes(1)
    expect(r.spawnPane).toHaveBeenCalledTimes(1)
    expect(r.spawnPane.mock.calls[0][0]).toMatchObject({ resumeSessionId: 'sess-1', quotaTransactionId: undefined })
    // Told to carry on, naming the account it is really on.
    expect(r.scope.armFailoverContinue).toHaveBeenCalledWith('p1-new', { ...r.ev, toSlotId: 'acct-c' }, 'p1')
  })

  it('a switch that ends between the last look and the new CLI: the pane is opened again on the account in use, on its conversation', async () => {
    const r = realRestart({ live: 'acct-c' })
    r.scope.failoverInterruptedPanes.set('p1', 'tx-1')
    r.scope.quotaFailover.commitStands.mockResolvedValueOnce(true).mockResolvedValue(false)
    // The backend refuses it; the real spawnPane names the pane all the same.
    r.spawnPane.mockImplementationOnce(async () => {
      r.scope.panes.value = [{ ...r.scope.panes.value[0], id: 'p1-dead' }]
      r.scope.paneRefs['p1-dead'] = { sessionId: null, status: 'error', displayStatus: 'error' }
      return 'p1-dead'
    })
    expect(await r.restart()).toEqual(resumed)
    expect(r.onKill.mock.calls.map((c) => c[0])).toEqual(['p1', 'p1-dead'])
    expect(r.spawnPane.mock.calls.map((c) => c[0])).toMatchObject([
      { resumeSessionId: 'sess-1', quotaTransactionId: 'tx-1' },
      { resumeSessionId: 'sess-1', quotaTransactionId: undefined },
    ])
    expect(r.scope.armFailoverContinue).toHaveBeenLastCalledWith('p1-new', { ...r.ev, toSlotId: 'acct-c' }, 'p1')
  })

  // 0.2.59 did not open it again, so it must not begin to charge now.
  it.each([
    ['closed before its turn came', false],
    ['closed after it was stopped', true],
  ])('a pane whose switch %s goes to the login, not to the key new panes start on', async (_when, stopped) => {
    const over = { stands: stopped, live: 'acct-c', newPanesOnKey: true }
    const r = realRestart(over)
    if (stopped) r.spawnPane.mockImplementationOnce(async () => {
      over.stands = false
      r.scope.panes.value = [{ ...r.scope.panes.value[0], id: 'p1-dead' }]
      r.scope.paneRefs['p1-dead'] = { sessionId: null, status: 'error', displayStatus: 'error' }
      return 'p1-dead'
    })
    expect(await r.restart()).toEqual(resumed)
    expect(r.spawnPane.mock.lastCall![0]).toMatchObject({ followLogin: true, quotaTransactionId: undefined })
  })

  it.each([
    ['the pool is back on its own account', false, 'acct-a', 'switch-over'],
    ['the backend cannot be asked', null, 'acct-b', 'probe-failed'],
  ])('is left running when %s', async (_why, stands, live, reason) => {
    const r = realRestart({ stands, live })
    expect(await r.restart()).toEqual({ outcome: 'failed', reason })
    expect(r.onKill).not.toHaveBeenCalled()
  })

  it('the check after the switch waits for the last restart', async () => {
    const r = realRestart()
    await r.restart()
    expect(r.scope.schedulePaneRecoveryCheck).toHaveBeenCalledWith('switch', { agentKey: 'claude', bulk: true })
  })
})

describe('manual hot account change consumed by the next health tick', () => {
  const now = Date.parse('2026-09-21T12:00:00Z')
  function manualSwitch(over: Record<string, unknown> = {}) {
    const panes = ref([
      { id: 'hot', agentKey: 'claude', profileId: 'a', usageLimitAt: now as number | null, usageLimitUntil: now + 100000, loopActive: false },
      { id: 'env', agentKey: 'claude', profileId: 'a', usageLimitAt: now as number | null, usageLimitUntil: now + 100000, loopActive: false },
      { id: 'retained', agentKey: 'codex', profileId: 'a', usageLimitAt: now as number | null, usageLimitUntil: now + 100000, loopActive: false },
    ])
    const paneRefs = { hot: { sessionId: 'hot-term' }, env: { sessionId: 'env-term' } }
    const snap = (usedPercent: number) => ({ provider: 'claude', status: 'ok', fetchedAt: new Date(now).toISOString(), windows: ['session', 'weekly'].map((kind) => ({ kind, label: kind, usedPercent, resetsAt: new Date(now + 100000).toISOString() })) })
    const readings: Record<string, ReturnType<typeof snap>> = { a: snap(100), b: snap(10), __default__: snap(10) }
    const watcher = { limitProfileId: 'a', limitBaseline: 0, dismissedLimitUntil: null, dismissedReadingAt: null }
    const report = vi.fn(async () => null)
    const scope = {
      panes, paneRefs, paneHealthWatchers: new Map([['hot', watcher]]), paneCleanBytes: () => 0,
      accountUsageFor: (_agent: string, slot: string | null) => readings[slot ?? '__default__'],
      usageFor: () => readings.b, readingIsCurrent, judgeReading, quotaSemanticsFor, LIMIT_RESET_BUFFER_MS,
      usageLimitDue, isDismissedUsageLimit: (dismissed: number, resume: number) => dismissed === resume,
      unseenTail: () => '', detectUsageLimit, QUOTA_READING_VETO, PANE_HEALTH_TAIL_CHARS: 2000,
      quotaFailover: { agentHasActiveTransaction: () => false, report },
      forcedRestartAgentKey: () => null, fireLoopResume: vi.fn(),
      loopFailoverResumeArmed: new Map(), loopResumesAfterFailover: () => false,
      releaseExhaustedPin: vi.fn(),
    }
    const fns = appFunctions(['verifiedHotSwitchedPanes', 'paneQuotaReading', 'clearPaneUsageLimits', 'clearPaneUsageLimit', 'checkPaneUsageLimit', 'raiseFromQuotaReading', 'clearPaneLoginExpired', 'limitOnlyRead', 'paneLimitEndedAt', 'paneUserInterruptedAt'], { ...scope, ...over })
    const changed = backendHandler('cli_profiles.changed', { ...scope, ...fns, ...over })
    const commit = quotaCommitHandler({ ...scope, ...fns })
    return { panes, readings, watcher, report, fns, changed, commit, snap }
  }
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(now) })
  afterEach(() => vi.useRealTimers())

  it.each([10, 100])('manual A exhausted → B %s%% uses the new bound account on the next tick', (usedPercent) => {
    const h = manualSwitch()
    h.readings.b = h.snap(usedPercent)
    h.changed({ reason: 'set_default', agent_key: 'claude', defaults: { claude: 'b' }, hotSwitchedPanes: [{ paneId: 'hot', termId: 'hot-term', profileId: 'b' }] })
    const pane = h.panes.value[0]
    expect(pane.profileId).toBe('b')
    expect(pane.usageLimitAt).toBeNull()
    expect(h.panes.value[1].profileId).toBe('a')
    expect(h.panes.value[1].usageLimitAt).toBe(now)
    expect(h.panes.value[2].profileId).toBe('a')
    h.fns.checkPaneUsageLimit(pane, '', 0, h.watcher)
    expect(h.report).toHaveBeenCalledTimes(usedPercent === 100 ? 1 : 0)
    expect(pane.usageLimitAt).toBe(usedPercent === 100 ? now : null)
  })

  it.each(['missing-proof', 'wrong-term', 'wrong-agent', 'unknown-profile'])('%s never reattributes the pane', (invalid) => {
    const h = manualSwitch()
    const proof = { paneId: 'hot', termId: invalid === 'wrong-term' ? 'other-term' : 'hot-term', profileId: invalid === 'unknown-profile' ? undefined : 'b' }
    h.changed({ reason: 'set_default', agent_key: invalid === 'wrong-agent' ? 'codex' : 'claude', defaults: { claude: 'b' }, ...(invalid === 'missing-proof' ? {} : { hotSwitchedPanes: [proof] }) })
    expect(h.panes.value[0].profileId).toBe('a')
  })

  it.each([true, false])('automatic commit rebinds only explicit live-term proof (valid=%s)', (valid) => {
    const h = manualSwitch()
    h.commit({ agentKey: 'claude', incidentId: 'inc', switchMode: 'hot', toSlotId: 'b', panes: [{ paneId: 'hot' }, { paneId: 'env' }], hotSwitchedPanes: [{ paneId: 'hot', termId: valid ? 'hot-term' : 'wrong-term', profileId: 'b' }] })
    expect(h.panes.value[0].profileId).toBe(valid ? 'b' : 'a')
    expect(h.panes.value[1].profileId).toBe('a')
    expect(h.panes.value[2].profileId).toBe('a')
  })

  it.each([
    { defaults: { claude: 'c' }, profileId: 'b' },
    { defaults: {}, profileId: 'b' },
    { defaults: { claude: null }, profileId: 'b' },
    { defaults: { claude: 'b' }, profileId: null },
  ])('inconsistent manual hot rows do not rebind or clear the pane: %j', ({ defaults, profileId }) => {
    const h = manualSwitch()
    h.changed({ reason: 'set_default', agent_key: 'claude', defaults, hotSwitchedPanes: [{ paneId: 'hot', termId: 'hot-term', profileId }] })
    expect(h.panes.value[0].profileId).toBe('a')
    expect(h.panes.value[0].usageLimitAt).toBe(now)
  })

  it.each([
    { toSlotId: 'c', profileId: 'b', expected: 'a' },
    { toSlotId: '__default__', profileId: null, expected: '__default__' },
  ])('automatic hot proof must match its transaction target: %j', ({ toSlotId, profileId, expected }) => {
    const h = manualSwitch()
    h.commit({ agentKey: 'claude', incidentId: 'inc', switchMode: 'hot', toSlotId, panes: [{ paneId: 'hot' }], hotSwitchedPanes: [{ paneId: 'hot', termId: 'hot-term', profileId }] })
    expect(h.panes.value[0].profileId).toBe(expected)
  })

  describe('which panes a forced switch tells to carry on', () => {
    function forced(lit: 'reading' | 'words', stopped = false, inTurn = false, erroredLongAgo = false, interruptedAt = 0, restored?: { limitEndedAt: number, interruptedAt: number }) {
      const restartAgentPanes = vi.fn()
      const h = manualSwitch({ forcedRestartAgentKey: () => 'claude', restartAgentPanes, limitBackedByErroredTurn: () => stopped,
        paneRestoredTurnEnds: new Map(restored ? [['hot', restored]] : []),
        paneLastActiveAt: new Map(inTurn ? [['hot', now - 5_000]] : interruptedAt ? [['hot', interruptedAt]] : []),
        paneTurnInterruptedAt: new Map(interruptedAt ? [['hot', interruptedAt]] : []) })
      const pane = h.panes.value[0]
      pane.usageLimitAt = null
      if (erroredLongAgo) Object.assign(h.watcher, { erroredTurn: { at: now - 3_600_000, slot: 'a', text: '' } })
      // The health tick lights the flag from the spent reading of account a...
      if (lit === 'reading') h.fns.checkPaneUsageLimit(pane, '', 0, h.watcher)
      // ...or the pane's own limit sentence did.
      else pane.usageLimitAt = now
      expect(pane.usageLimitAt).toBe(now)
      h.changed({ reason: 'set_default', agent_key: 'claude', forced: true, defaults: { claude: 'b' } })
      return [...(restartAgentPanes.mock.calls[0][1].limitedAtSwitch as Map<string, number | null>).keys()]
    }

    it('not an idle pane whose flag only the reading of its account lit', () => {
      expect(forced('reading')).not.toContain('hot')
    })

    it('a pane with that flag whose turn the limit ended', () => {
      expect(forced('reading', true)).toContain('hot')
    })

    it('a pane with that flag that was in a turn when it was lit, with nothing left to read of its limit', () => {
      expect(forced('reading', false, true)).toContain('hot')
    })

    it.each([['before', -5_000], ['after', 5_000]])('not a pane with that flag whose turn the user interrupted %s it was lit', (_when, at) => {
      expect(forced('reading', false, false, false, now + at)).not.toContain('hot')
    })

    it('a pane with that flag whose last turn a limit ended an hour before', () => {
      expect(forced('reading', false, false, true)).toContain('hot')
    })

    it('not a pane the limit stopped, whose later turn the user interrupted', () => {
      expect(forced('reading', true, false, true, now - 60_000)).not.toContain('hot')
    })

    it('a pane whose record says a limit ended its last turn before the window came back', () => {
      expect(forced('reading', false, false, false, 0, { limitEndedAt: now - 7_200_000, interruptedAt: 0 })).toContain('hot')
    })

    it('not a pane whose record says the user stopped it, after the limit or with none', () => {
      expect(forced('reading', false, false, false, 0, { limitEndedAt: now - 7_200_000, interruptedAt: now - 3_600_000 })).not.toContain('hot')
      expect(forced('reading', false, false, false, 0, { limitEndedAt: 0, interruptedAt: now - 3_600_000 })).not.toContain('hot')
    })

    it('a pane whose own words lit the flag, as before', () => {
      expect(forced('words')).toContain('hot')
    })
  })

  it('explicit null switches to the real default slot, not an unknown launch', () => {
    const h = manualSwitch()
    h.changed({ reason: 'set_default', agent_key: 'claude', defaults: { claude: null }, hotSwitchedPanes: [{ paneId: 'hot', termId: 'hot-term', profileId: null }] })
    expect(h.panes.value[0].profileId).toBe('__default__')
    h.fns.checkPaneUsageLimit(h.panes.value[0], '', 0, h.watcher)
    expect(h.report).not.toHaveBeenCalled()
  })
})

describe('a limit hit on a pane fixed to its own account', () => {
  const now = Date.parse('2026-09-21T06:00:00Z')
  function fixedPaneHit(fixed: boolean) {
    const pane = { id: 'p1', agentKey: 'claude', profileId: 'dir-b', workspacePath: '/ws', usageLimitAt: null as number | null, loopActive: true }
    const watcher = { limitProfileId: null as string | null, limitBaseline: 0, dismissedLimitUntil: null, dismissedReadingAt: null }
    const refreshUsage = vi.fn()
    const fns = appFunctions(['checkPaneUsageLimit', 'paneLimitSlot'], {
      cliProfilesApi: { defaultProfileId: () => 'live-a' },
      paneAccountFixed: () => fixed,
      refreshUsage, sendQuiet: vi.fn(async () => {}), quotaExhaustedPayload: () => ({}), limitWindowKind,
      quotaFailover: { report: vi.fn(async () => null) }, dropRepaintedLimit: vi.fn(), releaseExhaustedPin: vi.fn(),
      isDismissedUsageLimit: () => false, unseenTail: (s: string) => s,
      detectUsageLimit, QUOTA_READING_VETO, PANE_HEALTH_TAIL_CHARS: 2000,
    })
    fns.checkPaneUsageLimit(pane, "You've hit your session limit · resets 4:30pm (Asia/Taipei)", 60, watcher)
    return { pane, watcher, refreshUsage }
  }
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(now) })
  afterEach(() => vi.useRealTimers())

  it('files the limit under, and refreshes, the account the pane runs on', () => {
    const h = fixedPaneHit(true)
    expect(h.pane.usageLimitAt).toBe(now)
    expect(h.watcher.limitProfileId).toBe('dir-b')
    expect(h.refreshUsage).toHaveBeenCalledWith('claude', 'dir-b')
    expect(h.refreshUsage).not.toHaveBeenCalledWith('claude', 'live-a')
  })

  it('keeps the live account for a pane that follows it', () => {
    const h = fixedPaneHit(false)
    expect(h.watcher.limitProfileId).toBe('live-a')
    expect(h.refreshUsage).toHaveBeenCalledWith('claude', 'live-a')
  })
})

describe('a spent account nobody is switching away from', () => {
  function told(event: Record<string, unknown>) {
    const toast = vi.fn()
    backendHandler('quota_failover.stuck', {
      panes: ref([{ id: 'mine', realized: true }]), agentSpecs: [{ agentKey: 'claude', label: 'Claude Code' }],
      cliProfilesApi: {}, accountLabel: (_api: unknown, _agent: string, id: string | null) => (id === '__default__' ? 'the default' : id),
      stuckPromptPaneName: () => '', stuckHeldNotice: () => null, stuckBusyPaneNames, quotaBackTime, notifyRestore: { toast },
      i18n: { global: { locale: { value: 'zh-TW' }, te: () => true, t: (key: string, args: Record<string, unknown>) => `${key} ${JSON.stringify(args)}` } },
    })({ agentKey: 'claude', incidentId: 'inc', outgoingSlotId: 'p-1', spent: true, ...event })
    return toast.mock.calls
  }
  const words = 'announce.quota.status.detected {"agent":"Claude Code","source":"p-1"}'

  it('is named in the window that has a pane on it, and only there', () => {
    expect(told({ paneIds: ['mine', 'other'] })).toEqual([[words, { type: 'error', key: 'quota-spent:inc' }]])
    expect(told({ paneIds: ['other'] })).toEqual([])
  })

  it('is named in every window when no pane runs on it', () => {
    expect(told({ paneIds: [] })).toHaveLength(1)
    expect(told({ paneIds: [], outgoingSlotId: '__default__' })[0][0]).toContain('the default')
  })

  // The hooks App hands the quota composable, and the account names they are given.
  function quotaHook(name: string, scope: Record<string, unknown> = {}) {
    const registration = ast.statements.find((node) => ts.isExpressionStatement(node) && ts.isCallExpression(node.expression) &&
      node.expression.expression.getText(ast) === 'quotaFailover.initQuotaFailover') as ts.ExpressionStatement
    const hooks = (registration.expression as ts.CallExpression).arguments[1] as ts.ObjectLiteralExpression
    const hook = (hooks.properties.find((node) => node.name?.getText(ast) === name) as ts.PropertyAssignment).initializer
    const js = ts.transpileModule(`const hook = ${hook.getText(ast)}`, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
    const emails: Record<string, string> = { 'slot-a': 'a@example.com' }
    const t = (key: string, args?: unknown) => (args ? `${key} ${JSON.stringify(args)}` : key)
    const all = {
      accountLabel, i18n: { global: { t } }, tLogin: t, agentSpecs: [{ agentKey: 'claude', label: 'Claude Code' }],
      cliProfilesApi: { identityFor: (_agent: string, id: string | null) => (id && emails[id] ? { email: emails[id] } : null), findProfile: () => undefined },
      ...scope,
    }
    return new Function(...Object.keys(all), `${js}\nreturn hook`)(...Object.values(all)) as (...args: any[]) => any
  }

  it('names the built-in account in the bell as it is named everywhere else', () => {
    const slotLabel = quotaHook('slotLabel')
    expect(slotLabel('claude', '__default__')).toBe('account-dim.default')
    expect(slotLabel('claude', 'slot-a')).toBe('a@example.com')
  })

  it('names the built-in account when it asks before opening a new conversation on it', async () => {
    const confirm = vi.fn(async (_body: string, _opts: unknown) => true)
    await quotaHook('confirmNewConversation', { notifyRestore: { confirm }, newConversationDialog: null })({ id: 'tx', agentKey: 'claude', toSlotId: '__default__' })
    expect(confirm.mock.calls[0][0]).toContain('"target":"account-dim.default"')
    await quotaHook('confirmNewConversation', { notifyRestore: { confirm }, newConversationDialog: null })({ id: 'tx', agentKey: 'claude', toSlotId: 'slot-a' })
    expect(confirm.mock.calls[1][0]).toContain('"target":"a@example.com"')
  })

  it('names the built-in account when it asks which account is the live one', async () => {
    const confirm = vi.fn(async (_body: string, _opts: unknown) => true)
    await quotaHook('confirmLiveIsCurrent', { notifyRestore: { confirm } })('claude', '__default__', 'slot-a')
    expect(confirm.mock.calls[0][0]).toContain('"current":"account-dim.default"')
    expect(confirm.mock.calls[0][0]).toContain('"target":"a@example.com"')
    await quotaHook('confirmLiveIsCurrent', { notifyRestore: { confirm } })('claude', 'slot-a', '__default__')
    expect(confirm.mock.calls[1][0]).toContain('"target":"account-dim.default"')
  })

  it('names the built-in account where a pane follows an account switch', () => {
    const { followAccountLabel } = appFunctions(['followAccountLabel'], {
      accountLabel, FOLLOW_SWITCH_AGENT: 'claude', DEFAULT_SLOT_ID: '__default__', i18n: { global: { t: (key: string) => key } },
      cliProfilesApi: { identityFor: () => null, findProfile: () => undefined },
    })
    expect(followAccountLabel('__default__')).toBe('account-dim.default')
  })

  it('leaves a stopped run its own words', () => {
    expect(told({ paneIds: ['mine'], spent: false, reason: 'no-candidate', stoppedForSec: 900 })[0][0])
      .toContain('announce.quota.stuck ')
  })

  it('names the panes a stopped run waited for', () => {
    expect(told({ paneIds: ['mine'], spent: false, reason: 'wait-timeout', stoppedForSec: 0,
      busyPanes: [{ paneId: 'mine', workspacePath: '/w/api' }] })[0][0])
      .toContain('announce.quota.stuck-busy ')
  })
})

// How a pane's last turn ended is kept with its record (12-28): a relaunched
// or reloaded window starts with empty clocks and no record of the limit.
describe('how a pane\'s last turn ended, kept with its record', () => {
  const LIMIT = "You've hit your limit · resets 12pm (Asia/Taipei)"

  function kept(over: { restored?: { limitEndedAt: number, interruptedAt: number }, remote?: boolean } = {}) {
    const sent: Array<Record<string, unknown>> = []
    const watcher = { startedAt: Date.now() - 600_000, erroredTurn: null as null | { at: number } }
    const pane = { id: 'p1', realized: true, agentKey: 'claude', workspacePath: '/ws', usageLimitAt: null, remote: over.remote }
    const scope = {
      panes: ref([pane]),
      paneHealthWatchers: new Map([['p1', watcher]]),
      paneRestoredTurnEnds: new Map(over.restored ? [['p1', { ...over.restored }]] : []),
      paneTurnEndsPersisted: new Map(over.restored ? [['p1', `${over.restored.limitEndedAt}:${over.restored.interruptedAt}`]] : []),
      paneTurnInterruptedAt: new Map<string, number>(),
      paneLastActiveAt: new Map<string, number>(),
      paneTurnActiveAt: new Map<string, number>(),
      paneIdleSinceLimit: new Set<string>(),
      paneInterruptStoppedNothing: new Map<string, number>(),
      isLocalWorkspace: () => true,
      backend: { send: (_type: string, payload: Record<string, unknown>) => { sent.push(payload); return Promise.resolve({}) } },
      detectUsageLimit, paneLimitSlot: () => 'a', ERRORED_TURN_FRESH_MS: 60_000, clearPaneUsageLimit: vi.fn(),
    }
    const fns = appFunctions(['persistPaneTurnEnds', 'paneLimitEndedAt', 'paneUserInterruptedAt', 'noteErroredTurn', 'clearUsageLimitAfterTurn', 'noteTurnEndedNormally', 'noteActivityForTurnEnds', 'handOverTurnEnds'], scope)
    // As the turn-end handler runs them.
    const turnEnded = (timestamp: string): void => { fns.clearUsageLimitAfterTurn('p1'); fns.noteTurnEndedNormally('p1', timestamp) }
    return { fns: { ...fns, turnEnded } as Record<string, (...args: any[]) => any>, sent, watcher, scope }
  }

  it('writes when a limit ended a turn, and that it is over when a turn ends normally', () => {
    const h = kept()
    const at = Date.now() - 1_000
    h.fns.noteErroredTurn('p1', new Date(at).toISOString(), LIMIT)
    expect(h.sent).toEqual([{ workspace_path: '/ws', pane_id: 'p1', limit_ended_at: at, interrupted_at: 0 }])
    h.fns.turnEnded(new Date().toISOString())
    expect(h.sent[1]).toMatchObject({ limit_ended_at: 0, interrupted_at: 0 })
    // Nothing changed: nothing is written.
    h.fns.turnEnded(new Date().toISOString())
    expect(h.sent).toHaveLength(2)
  })

  it('writes the user\'s interrupt while it is the last thing the pane did', () => {
    const h = kept()
    const at = Date.now() - 5_000
    h.scope.paneLastActiveAt.set('p1', at)
    h.scope.paneTurnInterruptedAt.set('p1', at)
    h.fns.persistPaneTurnEnds('p1')
    expect(h.sent).toEqual([{ workspace_path: '/ws', pane_id: 'p1', limit_ended_at: 0, interrupted_at: at }])
    // It went on: the interrupt is no longer how its last turn ended.
    h.scope.paneLastActiveAt.set('p1', at + 2_000)
    h.fns.persistPaneTurnEnds('p1')
    expect(h.sent[1]).toMatchObject({ interrupted_at: 0 })
  })

  it('keeps what was read back through the turn ends a relaunch reads again, until a later one', () => {
    const limitEndedAt = Date.now() - 7_200_000
    const h = kept({ restored: { limitEndedAt, interruptedAt: 0 } })
    expect(h.fns.paneLimitEndedAt('p1')).toBe(limitEndedAt)
    // The turn before the one the limit ended, read again from the log.
    h.fns.turnEnded(new Date(limitEndedAt - 60_000).toISOString())
    // The limit's own record, read again: too old to be noted, and it changes nothing.
    h.fns.noteErroredTurn('p1', new Date(limitEndedAt).toISOString(), LIMIT)
    expect(h.fns.paneLimitEndedAt('p1')).toBe(limitEndedAt)
    expect(h.sent).toEqual([])
    // A turn that ends now is after it.
    h.fns.turnEnded(new Date().toISOString())
    expect(h.fns.paneLimitEndedAt('p1')).toBe(0)
    expect(h.sent).toEqual([{ workspace_path: '/ws', pane_id: 'p1', limit_ended_at: 0, interrupted_at: 0 }])
  })

  it('reads back the user\'s interrupt', () => {
    const interruptedAt = Date.now() - 3_600_000
    const h = kept({ restored: { limitEndedAt: 0, interruptedAt } })
    expect(h.fns.paneUserInterruptedAt('p1')).toBe(interruptedAt)
  })

  // Esc on the limit's menu, the user's or the one a switch sends to leave it:
  // should the CLI record it as an interrupt, no turn was stopped by hand.
  /** The interrupt record as the activity handler takes it. */
  const interrupted = (h: ReturnType<typeof kept>): void => {
    const at = Date.now()
    h.scope.paneLastActiveAt.set('p1', at)
    h.scope.paneTurnInterruptedAt.set('p1', at)
    h.fns.noteActivityForTurnEnds('p1', true)
  }

  it('takes an interrupt recorded with nothing done since the limit as no turn stopped', () => {
    const h = kept()
    const limitAt = Date.now() - 2_000
    h.fns.noteErroredTurn('p1', new Date(limitAt).toISOString(), LIMIT)
    interrupted(h)
    expect(h.fns.paneUserInterruptedAt('p1')).toBe(0)
    expect(h.sent.at(-1)).toMatchObject({ limit_ended_at: limitAt, interrupted_at: 0 })
  })

  // The turn clocks read the same interrupt: the message gate, the relaunch's
  // list of interrupted panes, the reclaim guard, a switch's look for a turn
  // it saw no end of. Without it the pane reads as mid-turn.
  it('leaves that interrupt as the end of the pane\'s turn for everything else', () => {
    const h = kept()
    h.fns.noteErroredTurn('p1', new Date(Date.now() - 2_000).toISOString(), LIMIT)
    interrupted(h)
    const at = h.scope.paneLastActiveAt.get('p1')
    expect(h.scope.paneTurnInterruptedAt.get('p1')).toBe(at)
    // A later interrupt, after the pane went on, is the user's.
    h.fns.noteActivityForTurnEnds('p1', false)
    const later = (at ?? 0) + 5
    h.scope.paneLastActiveAt.set('p1', later)
    h.scope.paneTurnInterruptedAt.set('p1', later)
    h.fns.noteActivityForTurnEnds('p1', true)
    expect(h.fns.paneUserInterruptedAt('p1')).toBe(later)
  })

  it('reads as in no turn to the relaunch\'s list, the reclaim guard and a switch after that interrupt', () => {
    const h = kept()
    const pane = h.scope.panes.value[0]
    const limitAt = Date.now() - 2_000
    const clocks = appFunctions(['paneQuietTurnInFlight', 'switchQuietTurn', 'switchTurnOpen', 'noteTurnActivity'], {
      ...h.scope, activityShowsTurn, consumedDeliveryInFlight, quietTurnInFlight, VENDORS_WITHOUT_TURN_END,
      paneTurnCompleteAt: new Map([['p1', limitAt]]), paneConsumedDelivery: new Map(), paneLoggedTurnEndAt: new Map(),
      panesOnCli: (id: string) => [id], paneIsDead: () => false, paneRefs: { p1: { displayStatus: 'idle' } },
    })
    const inTurn = (): boolean[] => [clocks.paneQuietTurnInFlight(pane), clocks.switchQuietTurn('p1'), clocks.switchTurnOpen('p1')]
    /** An activity, stamped in the order the handler does. */
    const active = (detail: string, at: number): void => {
      h.scope.paneLastActiveAt.set('p1', at)
      clocks.noteTurnActivity('p1', { detail })
      if (detail === INTERRUPT_ACTIVITY_DETAIL) h.scope.paneTurnInterruptedAt.set('p1', at)
      h.fns.noteActivityForTurnEnds('p1', detail === INTERRUPT_ACTIVITY_DETAIL)
    }
    h.scope.paneLastActiveAt.set('p1', limitAt - 1_000)
    h.scope.paneTurnActiveAt.set('p1', limitAt - 1_000)
    h.fns.noteErroredTurn('p1', new Date(limitAt).toISOString(), LIMIT)
    expect(inTurn()).toEqual([false, false, false])
    active(INTERRUPT_ACTIVITY_DETAIL, limitAt + 1_000)
    expect(inTurn()).toEqual([false, false, false])
    // At work again, it is in one.
    active('assistant', limitAt + 1_500)
    expect(inTurn()).toEqual([true, true, true])
  })

  it('takes it as the user\'s once the pane did something after the limit', () => {
    const h = kept()
    h.fns.noteErroredTurn('p1', new Date(Date.now() - 2_000).toISOString(), LIMIT)
    h.fns.noteActivityForTurnEnds('p1', false)
    interrupted(h)
    expect(h.fns.paneUserInterruptedAt('p1')).toBeGreaterThan(0)
    expect(h.sent.at(-1)).toMatchObject({ interrupted_at: h.fns.paneUserInterruptedAt('p1') })
  })

  it('takes it as the user\'s with no limit before it, or once a turn ended normally', () => {
    const plain = kept()
    interrupted(plain)
    expect(plain.fns.paneUserInterruptedAt('p1')).toBeGreaterThan(0)
    const h = kept()
    h.fns.noteErroredTurn('p1', new Date(Date.now() - 2_000).toISOString(), LIMIT)
    h.fns.turnEnded(new Date().toISOString())
    interrupted(h)
    expect(h.fns.paneUserInterruptedAt('p1')).toBeGreaterThan(0)
  })

  it('holds for a limit read back from the record, and is called for every activity', () => {
    expect(source).toContain('if (placeholder.savedTurnEnds.limitEndedAt > placeholder.savedTurnEnds.interruptedAt) paneIdleSinceLimit.add(newId)')
    expect(source).toContain('noteActivityForTurnEnds(ev.pane_id, ev.detail === INTERRUPT_ACTIVITY_DETAIL)')
  })

  // A switch rebuilds the pane under a new id, and its record goes to that id.
  it('is cleared from the record by the pane a switch rebuilt, once its turn ends', () => {
    const h = kept()
    const at = Date.now() - 1_000
    h.fns.noteErroredTurn('p1', new Date(at).toISOString(), LIMIT)
    h.fns.handOverTurnEnds('p1', 'p2')
    Object.assign(h.scope.panes.value[0], { id: 'p2' })
    h.scope.paneHealthWatchers.set('p2', { startedAt: Date.now(), erroredTurn: null })
    expect(h.fns.paneLimitEndedAt('p2')).toBe(at)
    h.fns.clearUsageLimitAfterTurn('p2')
    h.fns.noteTurnEndedNormally('p2', new Date().toISOString())
    expect(h.sent.at(-1)).toEqual({ workspace_path: '/ws', pane_id: 'p2', limit_ended_at: 0, interrupted_at: 0 })
    expect(source).toContain('handOverTurnEnds(opts.replacePaneId, id)')
  })

  it('hands nothing over from a pane whose record says nothing', () => {
    const h = kept()
    h.fns.handOverTurnEnds('p1', 'p2')
    expect(h.scope.paneRestoredTurnEnds.has('p2')).toBe(false)
  })

  it('writes nothing for a pane on another machine', () => {
    const h = kept({ remote: true })
    h.scope.paneTurnInterruptedAt.set('p1', Date.now())
    h.fns.persistPaneTurnEnds('p1')
    expect(h.sent).toEqual([])
  })

  it('is read from the record onto the placeholder, and handed to the pane restored from it', () => {
    expect(source).toContain('savedTurnEnds: saved.limit_ended_at || saved.interrupted_at')
    expect(source).toContain('paneRestoredTurnEnds.set(newId, { ...placeholder.savedTurnEnds })')
    expect(source).toContain('noteTurnEndedNormally(ev.pane_id, ev.timestamp)')
  })
})
