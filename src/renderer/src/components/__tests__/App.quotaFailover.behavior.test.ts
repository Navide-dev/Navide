// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { judgeReading, quotaSemanticsFor } from '../../lib/quotaFailover'
import { readingIsCurrent, hasHeadlineHeadroom, exhaustedWindow, type UsageSnapshot } from '../../composables/useUsage'
import { LIMIT_RESET_BUFFER_MS } from '../../lib/loopPrompt'
import { detectUsageLimit, QUOTA_READING_VETO, usageLimitDue, usageResumeAt } from '../../lib/cliUsageLimit'
vi.mock('@navide/plugin-ui/shared', () => ({ settingsGet: (_: string, fallback: unknown) => fallback, settingsSet: vi.fn() }))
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
import { leaveLimitMenuAndResume, paneParkedOnLimitMenu, typeContinueWhenReady } from '../../lib/claudeLimitMenu'
import { createPaneContinueRegistry } from '../../lib/paneContinueRegistry'
import { accountUsageFor } from '../../composables/useUsage'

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
  schedulePaneRecoveryCheck: () => {},
  noteAccountSwitchStart: () => {},
  resumeAfterQuotaReset: async () => {},
  leaveLimitMenuOnly: async () => true,
  limitMenuShown: () => false,
  // The flagged poll asks a fixed pane's pin release again (12-21); a scope
  // that does not say otherwise has a following pane.
  paneAccountFixed: () => false,
  pinReleasable: () => false,
  // Real implementations App.vue's continue and limit paths reach (12-12).
  accountUsageFor,
  typeContinueWhenReady,
  get paneContinues() { return createPaneContinueRegistry() },
  get paneContinueTimer() { return { id: null } },
}
/** App helpers compiled alongside every selection unless a scope gives its own. */
const appHelpers = ['paneOwnReading', 'paneQuotaReading']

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

function backendHandler(event: string, scope: Record<string, unknown>) {
  const registration = ast.statements.find((node) => ts.isExpressionStatement(node) && ts.isCallExpression(node.expression) &&
    node.expression.expression.getText(ast) === 'backend.on' && node.expression.arguments[0]?.getText(ast) === `'${event}'`) as ts.ExpressionStatement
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
    quotaFailover: { state: { value: { policy: { mode } } } },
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
    const report = vi.fn()
    const clear = vi.fn()
    const release = vi.fn()
    const account = vi.fn((_agent: string, slot: string | null) => slot === 'slot-a' || slot === null || slot === '__default__' ? snapshot : undefined)
    const fns = appFunctions(['paneQuotaReading', 'raiseFromQuotaReading', 'checkPaneUsageLimit', 'releaseQuotaGate'], {
      panes: ref([pane]), accountUsageFor: account, usageFor: () => reading(),
      readingIsCurrent, judgeReading, quotaSemanticsFor, LIMIT_RESET_BUFFER_MS,
      hasHeadlineHeadroom, exhaustedWindow, usageResumeAt, cliProfilesApi: { defaultProfileId: () => 'slot-a' },
      isDismissedUsageLimit: () => false, quotaFailover: { report },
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
    paneHealthWatchers: new Map<string, { dismissedLimitUntil: number | null }>(),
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
  function readiness(screen: string, opts: { status: string, hold: string | null, limitAt: number | null, onDisk?: boolean, seenAt?: number | null }) {
    const pane = { id: 'p1', realized: true, agentKey: 'claude', workspacePath: '/ws', usageLimitAt: opts.limitAt, usageLimitSeenAt: opts.seenAt ?? null }
    const scope = {
      panes: ref([pane]),
      paneRefs: { p1: { displayStatus: opts.status, readScreenTail: () => screen } },
      AWAITING_SCREEN_LINES: 25,
      paneParkedOnLimitMenu,
      failoverInterruptedPanes: new Map<string, string>(),
      messagingHoldKey: () => opts.hold,
      paneResumeSessionId: () => 'sess-1',
      agentSpecs: [{ agentKey: 'claude', resumeArgs: ['--resume'] }],
      paneCanRebuild: () => true,
      canResumeSession: async () => opts.onDisk ?? true,
      paneHealthWatchers: new Map(),
      checkPaneUsageLimit: vi.fn(),
      paneCleanBytes: () => 0,
    }
    const fns = appFunctions(['quotaPaneReadiness', 'judgeQuotaPaneReadiness', 'forgetFailoverInterrupted', 'checkUsageLimitOnce'], scope)
    return {
      run: (tx = 'tx-1') => fns.quotaPaneReadiness('p1', { needsResume: true, transactionId: tx }),
      forget: (tx: string) => fns.forgetFailoverInterrupted(tx),
      interrupted: scope.failoverInterruptedPanes,
      pane,
    }
  }

  it('a pane parked on the limit menu is ready for a restart, and is noted as interrupted', async () => {
    const r = readiness(LIMIT_MENU_SCREEN, { status: 'running', hold: 'mid-turn', limitAt: Date.now() })
    expect(await r.run()).toEqual({ ready: true, sessionId: 'sess-1', resumable: true })
    expect(r.interrupted.get('p1')).toBe('tx-1')
  })

  it('a limit hit long ago (flag no longer lit) leaves no mark, whatever usageLimitSeenAt says', async () => {
    const r = readiness('', { status: 'idle', hold: null, limitAt: null, seenAt: Date.now() - 86_400_000 })
    expect((await r.run()).ready).toBe(true)
    expect(r.interrupted.size).toBe(0)
  })

  it('a pane that is not ready leaves no mark, and clears an older one', async () => {
    const r = readiness(LIMIT_MENU_SCREEN, { status: 'running', hold: 'mid-turn', limitAt: Date.now(), onDisk: false })
    r.interrupted.set('p1', 'tx-0')
    expect(await r.run()).toEqual({ ready: false, reason: 'no-session' })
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

  it('the menu on screen without the limit flag is not enough', async () => {
    const r = readiness(LIMIT_MENU_SCREEN, { status: 'running', hold: 'mid-turn', limitAt: null })
    expect(await r.run()).toEqual({ ready: false, reason: 'busy' })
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
    const fns = appFunctions(['quotaPaneReadiness', 'judgeQuotaPaneReadiness', 'checkUsageLimitOnce'], scope)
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
    const fns = appFunctions(['quotaPaneReadiness', 'judgeQuotaPaneReadiness', 'checkUsageLimitOnce', 'quotaRestartPane', 'loopResumesAfterFailover'], scope)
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
        failoverContinueText, loopFailoverResumeStep, promptSafeAccountName,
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
      expect(inject).toHaveBeenCalledWith('new-pane', failoverContinueText('Account 12', 'Account a10'), 'failover-continue', true)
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


describe('manual hot account change consumed by the next health tick', () => {
  const now = Date.parse('2026-09-21T12:00:00Z')
  function manualSwitch() {
    const panes = ref([
      { id: 'hot', agentKey: 'claude', profileId: 'a', usageLimitAt: now as number | null, usageLimitUntil: now + 100000, loopActive: false },
      { id: 'env', agentKey: 'claude', profileId: 'a', usageLimitAt: now as number | null, usageLimitUntil: now + 100000, loopActive: false },
      { id: 'retained', agentKey: 'codex', profileId: 'a', usageLimitAt: now as number | null, usageLimitUntil: now + 100000, loopActive: false },
    ])
    const paneRefs = { hot: { sessionId: 'hot-term' }, env: { sessionId: 'env-term' } }
    const snap = (usedPercent: number) => ({ provider: 'claude', status: 'ok', fetchedAt: new Date(now).toISOString(), windows: ['session', 'weekly'].map((kind) => ({ kind, label: kind, usedPercent, resetsAt: new Date(now + 100000).toISOString() })) })
    const readings: Record<string, ReturnType<typeof snap>> = { a: snap(100), b: snap(10), __default__: snap(10) }
    const watcher = { limitProfileId: 'a', limitBaseline: 0, dismissedLimitUntil: null, dismissedReadingAt: null }
    const report = vi.fn()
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
    const fns = appFunctions(['verifiedHotSwitchedPanes', 'paneQuotaReading', 'clearPaneUsageLimits', 'clearPaneUsageLimit', 'checkPaneUsageLimit', 'raiseFromQuotaReading', 'clearPaneLoginExpired'], scope)
    const changed = backendHandler('cli_profiles.changed', { ...scope, ...fns })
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
      refreshUsage, sendQuiet: vi.fn(async () => {}), quotaExhaustedPayload: () => ({}),
      quotaFailover: { report: vi.fn() }, releaseExhaustedPin: vi.fn(),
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
