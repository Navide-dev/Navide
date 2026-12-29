// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { restartPaneForAccountSwitch } from '../../lib/accountSwitchRestart'
import { switchContinueText } from '../../lib/loopFailoverResume'
import { createSwitchPendingPanes } from '../../lib/switchPendingPanes'

// 12-06: a pane stopped at its usage limit was moved by a chat's account
// switch and then sat idle for two hours. These run the real App functions
// (IO replaced at the boundaries) for the switch paths that must tell such a
// pane to carry on and keep its old banner from reading as a new hit.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)

function transpile(code: string): string {
  return ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
}

// What a followed pane waits for is App.switchFollow.behavior's; nothing here has any.
const nothingToKeep = {
  newerLeftBehind: async () => false,
  userDialogShown: () => false, paneHasBackgroundTasks: () => false, switchQuestionOpen: () => false, switchNeedsUser: () => false,
  switchHoldsDraft: () => false, writingInBox: () => false, switchMayForce: () => false, paneIsDead: () => false, limitMenuShown: () => false,
  paneTurnActiveAt: new Map(), switchQuietTurn: () => false, paneLastActiveAt: new Map(),
  // Nor is anything taken along: an agent's switch waits as any other here.
  switchStaysPut: () => false, switchMovesNow: () => false, leftByTwin: () => false,
}
type Rebuild = (id: string, opts: any) => Promise<string | undefined>
const plainRebuild = (scope: Record<string, unknown>): Rebuild => (id, opts) => (scope.rebuildPaneViaResume as Rebuild)(id, opts)

// App.vue names these helpers reach that the scopes below do not exercise
// (G4 pane check, G6 resume after the quota reset).
const appDefaults: Record<string, unknown> = {
  schedulePaneRecoveryCheck: () => {},
  noteAccountSwitchStart: () => {},
  resumeAfterQuotaReset: async () => {},
  // Which turn ends back a limit: App.staleReadingLimit.behavior.
  noteErroredTurn: () => {},
  paneHealthWatchers: new Map(),
  leaveLimitMenuOnly: async () => true,
  // An earlier carry-on still queued for the pane: App.switchContinue.behavior.
  dropWaitingContinue: () => {},
  // How a pane is followed: App.switchFollow.behavior.
  switchPending: createSwitchPendingPanes({ log: () => {}, attention: () => {} }),
  logSwitchPane: () => {},
  // What the pane was on before: App.sessionMisattach.
  pinsSessionAtLaunch: () => false, noteSessionBefore: () => {},
  paneOnPaidLimitMenu: () => false, screenShowsPaidMenu: () => false, paneVisibleScreen: () => '', switchedOnPaidMenu: new Set(),
  ...nothingToKeep,
}

function appFunctions(names: string[], scope: Record<string, unknown>) {
  const selected = ast.statements.filter((node) => ts.isFunctionDeclaration(node) && names.includes(node.name?.text ?? ''))
  if (selected.length !== names.length) throw new Error('Missing App declaration')
  const js = transpile(selected.map((node) => node.getText(ast)).join('\n'))
  scope = { rebuildCarrying: plainRebuild(scope), ...scope }
  return new Function(...Object.keys({ ...appDefaults, ...scope }), `${js}\nreturn { ${names.join(',')} }`)(...Object.values({ ...appDefaults, ...scope })) as Record<string, (...args: any[]) => any>
}

function backendHandler(event: string, scope: Record<string, unknown>) {
  const registration = ast.statements.find((node) => ts.isExpressionStatement(node) && ts.isCallExpression(node.expression) &&
    node.expression.expression.getText(ast) === 'backend.on' && node.expression.arguments[0]?.getText(ast) === `'${event}'`) as ts.ExpressionStatement
  const callback = (registration.expression as ts.CallExpression).arguments[1]
  const js = transpile(`const handler = ${callback.getText(ast)}`)
  return new Function(...Object.keys({ ...appDefaults, ...scope }), `${js}\nreturn handler`)(...Object.values({ ...appDefaults, ...scope })) as (payload: unknown) => void
}

afterEach(() => {
  vi.useRealTimers()
})

describe('a manual switch of a pane stopped at its usage limit', () => {
  it('hands the restart the panes that were at the limit before the switch clears the flag', () => {
    const limited = { id: 'p-limit', agentKey: 'claude', usageLimitAt: 1, usageLimitUntil: 1234 }
    const free = { id: 'p-free', agentKey: 'claude', usageLimitAt: null, usageLimitUntil: null }
    const panes = ref([limited, free])
    const restartAgentPanes = vi.fn(async () => {})
    const handler = backendHandler('cli_profiles.changed', {
      panes,
      verifiedHotSwitchedPanes: () => undefined,
      quotaFailover: { agentHasActiveTransaction: () => false },
      // As the real clear does: the flag is gone before the restart runs.
      clearPaneUsageLimits: () => { for (const p of panes.value) { p.usageLimitAt = null; p.usageLimitUntil = null } },
      forcedRestartAgentKey: () => 'claude',
      restartAgentPanes,
      // Its flag was lit by its own words, not by its account's reading alone.
      limitOnlyRead: () => false,
    })
    handler({ reason: 'set_default', agent_key: 'claude', forced: true, unattended: true, defaults: { claude: 'a10' } })
    expect(restartAgentPanes).toHaveBeenCalledTimes(1)
    const opts = (restartAgentPanes.mock.calls[0] as unknown[])[1] as { limitedAtSwitch: Map<string, number | null> }
    // Clicked or not, the restart treats it the same (12-11).
    expect(opts).not.toHaveProperty('unattended')
    // Only the user's own switch may stop background work at the limit.
    expect(opts).toHaveProperty('byUser', false)
    expect([...opts.limitedAtSwitch]).toEqual([['p-limit', 1234]])
  })

  it('the restarted pane is told to carry on, its opener is told, and its old reset goes along', async () => {
    // The flag is already cleared, as it is by the time the restart runs.
    const old = { id: 'p-limit', agentKey: 'claude', usageLimitAt: null, usageLimitUntil: null }
    const armPaneContinue = vi.fn()
    const dropWaitingContinue = vi.fn()
    const announceResumedFromLimit = vi.fn()
    const carryLimitDismissal = vi.fn()
    const fns = appFunctions(['restartAgentPanes'], {
      panes: ref([old]),
      paneRefs: {},
      paneNeedsAccountRestart: () => true,
      switchMovesPane: () => true,
      accountFollow: new Map(),
      accountSwitchBusy: () => false,
      switchPaneWaits: () => false,
      accountSwitchQueue: { enqueue: vi.fn() },
      pipelineLog: () => {},
      paneResumeSessionId: () => 'sess',
      runAccountRestartBatch: async (ids: string[], run: (id: string) => Promise<unknown>) => { for (const id of ids) await run(id) },
      restartPaneForAccountSwitch,
      waitForSwitchRestartSlot: async () => {},
      switchRestartSlotDeps: {},
      trackSwitchRestart: (rebuild: unknown) => rebuild,
      countPanesBusyForRebuild: () => 0,
      rebuildPaneViaResume: async (_id: string, opts: { onReplaced: (id: string) => void }) => { opts.onReplaced('p-new'); return undefined },
      announceSwitchInterrupted: vi.fn(),
      carryLimitDismissal,
      armPaneContinue,
      dropWaitingContinue,
      announceResumedFromLimit,
      switchContinueText,
      promptSafeAccountName: () => 'Account 10',
      cliProfilesApi: { defaultProfileId: () => 'a10' },
      FOLLOW_SWITCH_AGENT: 'claude',
      notifyRestore: { toast: vi.fn() },
      i18n: { global: { t: (k: string) => k } },
    })
    await fns.restartAgentPanes('claude', { limitedAtSwitch: new Map([['p-limit', 1234]]) })
    expect(carryLimitDismissal).toHaveBeenCalledWith(1234, 'p-new')
    // One still queued from an earlier switch is taken back first, or it carries on twice.
    expect(dropWaitingContinue).toHaveBeenCalledWith('p-new')
    expect(dropWaitingContinue.mock.invocationCallOrder[0]).toBeLessThan(armPaneContinue.mock.invocationCallOrder[0])
    expect(armPaneContinue).toHaveBeenCalledWith('p-new', switchContinueText('Account 10', (key) => key))
    expect(announceResumedFromLimit).toHaveBeenCalledWith('claude', 'p-new', 'p-limit', 'a10')
  })
})

// 12-11: a switch restarted every pane at once and cut running turns off; the
// user's rule is "queue it": a pane at work waits for its turn to end, a pane
// the limit stopped has nothing left to finish and goes at once.
function switchScope(over: { busy: () => boolean; rebuild: (...args: any[]) => Promise<string | undefined>; waitForSlot?: () => Promise<void> }) {
  const queued: Array<{ run: () => Promise<{ status: string }> }> = []
  const spies = { armPaneContinue: vi.fn(), announceResumedFromLimit: vi.fn(), carryLimitDismissal: vi.fn(), announceSwitchInterrupted: vi.fn() }
  const fns = appFunctions(['restartAgentPanes'], {
    panes: ref([{ id: 'p', agentKey: 'claude', usageLimitAt: null, usageLimitUntil: null }]),
    paneRefs: {},
    paneNeedsAccountRestart: () => true,
    switchMovesPane: () => true,
    accountFollow: new Map(),
    accountSwitchBusy: over.busy,
    switchPaneWaits: over.busy,
    accountSwitchQueue: { enqueue: (job: { run: () => Promise<{ status: string }> }) => queued.push(job) },
    pipelineLog: () => {},
    paneResumeSessionId: () => 'sess',
    runAccountRestartBatch: async (ids: string[], run: (id: string) => Promise<unknown>) => { for (const id of ids) await run(id) },
    restartPaneForAccountSwitch,
    waitForSwitchRestartSlot: over.waitForSlot ?? (async () => {}),
    switchRestartSlotDeps: {},
    trackSwitchRestart: (rebuild: unknown) => rebuild,
    countPanesBusyForRebuild: () => (over.busy() ? 1 : 0),
    rebuildPaneViaResume: over.rebuild,
    ...spies,
    switchContinueText,
    promptSafeAccountName: () => 'Account 10',
    cliProfilesApi: { defaultProfileId: () => 'a10' },
    FOLLOW_SWITCH_AGENT: 'claude',
    notifyRestore: { toast: vi.fn() },
    i18n: { global: { t: (k: string) => k } },
  })
  return { fns, queued, ...spies }
}

describe('a switch that finds a pane at work', () => {
  it('restarts it only once its turn ended, never forced, and nothing is cut off', async () => {
    let busy = true
    const rebuild = vi.fn(async (_id: string, opts: { onReplaced: (id: string) => void }) => { opts.onReplaced('p-new'); return undefined })
    const s = switchScope({ busy: () => busy, rebuild })
    // No `unattended`: a click in the window queues it too.
    await s.fns.restartAgentPanes('claude', { limitedAtSwitch: new Map() })
    expect(rebuild).not.toHaveBeenCalled()
    expect(s.queued).toHaveLength(1)
    busy = false
    expect(await s.queued[0].run()).toEqual({ status: 'restarted' })
    expect((rebuild.mock.calls[0] as unknown[])[1]).not.toHaveProperty('forceWhenRunning')
    expect(s.announceSwitchInterrupted).not.toHaveBeenCalled()
  })
})

describe('a switch whose idle pane starts a turn while it waits for a slot', () => {
  // VM run4 (12-11): ready-6 was idle when picked, began a 40 s turn while the
  // second batch waited for a slot, and was then forced and cut off.
  it('queues it for the end of that turn instead of forcing it', async () => {
    let busy = false
    let startsTurn = true
    const rebuild = vi.fn(async (_id: string, opts: { onReplaced: (id: string) => void }) => { opts.onReplaced('p-new'); return undefined })
    const s = switchScope({ busy: () => busy, rebuild, waitForSlot: async () => { if (startsTurn) busy = true } })
    await s.fns.restartAgentPanes('claude', { limitedAtSwitch: new Map() })
    expect(rebuild).not.toHaveBeenCalled()
    expect(s.announceSwitchInterrupted).not.toHaveBeenCalled()
    expect(s.queued).toHaveLength(1)
    // The same again on its next try: it waits for that turn too.
    busy = false
    expect(await s.queued[0].run()).toEqual({ status: 'queued' })
    expect(rebuild).not.toHaveBeenCalled()
    startsTurn = false
    busy = false
    expect(await s.queued[0].run()).toEqual({ status: 'restarted' })
    expect(rebuild).toHaveBeenCalledTimes(1)
    expect((rebuild.mock.calls[0] as unknown[])[1]).not.toHaveProperty('forceWhenRunning')
    expect(s.announceSwitchInterrupted).not.toHaveBeenCalled()
  })
})

describe('a switch that finds a pane at the limit still busy', () => {
  it('restarts it at once, tells it to carry on, and does not call that an interrupted turn', async () => {
    const rebuild = vi.fn(async (_id: string, opts: { onReplaced: (id: string) => void }) => { opts.onReplaced('p-new'); return undefined })
    const s = switchScope({ busy: () => true, rebuild })
    await s.fns.restartAgentPanes('claude', { limitedAtSwitch: new Map([['p', 1234]]) })
    expect(s.queued).toHaveLength(0)
    expect(rebuild).toHaveBeenCalledTimes(1)
    expect(s.announceSwitchInterrupted).not.toHaveBeenCalled()
    expect(s.carryLimitDismissal).toHaveBeenCalledWith(1234, 'p-new')
    expect(s.armPaneContinue).toHaveBeenCalledWith('p-new', switchContinueText('Account 10', (key) => key))
    expect(s.announceResumedFromLimit).toHaveBeenCalledWith('claude', 'p-new', 'p', 'a10')
  })
})

describe('the reset carried onto a replacement pane', () => {
  it('survives the watcher start, so the resumed repaint is not a new hit', () => {
    vi.useFakeTimers()
    const paneHealthWatchers = new Map<string, any>()
    const fns = appFunctions(['carryLimitDismissal', 'startPaneHealthWatcher', 'stopPaneHealthWatcher'], {
      carriedLimitDismissals: new Map<string, number>(),
      switchedOnPaidMenu: new Set<string>(),
      paneHealthWatchers,
      paneCleanBytes: () => 0,
      panes: ref([]),
      paneRefs: {},
      PANE_HEALTH_POLL_MS: 5000,
    })
    // The replacement has no watcher yet when the restart hands the reset over.
    fns.carryLimitDismissal(1234, 'p-new')
    fns.startPaneHealthWatcher('p-new')
    expect(paneHealthWatchers.get('p-new')?.dismissedLimitUntil).toBe(1234)
    fns.stopPaneHealthWatcher('p-new')
  })
})

describe('a turn an API error ended', () => {
  it('checks the usage limit at once and again after the menu paints, not at the next poll', () => {
    vi.useFakeTimers()
    const pane = { id: 'p', usageLimitAt: null as number | null }
    const checkPaneUsageLimit = vi.fn()
    const fns = appFunctions(['checkUsageLimitNow', 'checkUsageLimitOnce'], {
      paneHealthWatchers: new Map([['p', { warmedUp: true }]]),
      panes: ref([pane]),
      paneRefs: { p: { cleanBuffer: 'limit menu' } },
      paneCleanBytes: () => 10,
      checkPaneUsageLimit,
      USAGE_LIMIT_RECHECK_MS: 500,
    })
    fns.checkUsageLimitNow('p')
    expect(checkPaneUsageLimit).toHaveBeenCalledTimes(1)
    vi.advanceTimersByTime(500)
    expect(checkPaneUsageLimit).toHaveBeenCalledTimes(2)
  })

  it('is what a stop_failure or api_error turn end runs', () => {
    const checkUsageLimitNow = vi.fn()
    const handler = backendHandler('agent.activity', {
      API_ERROR_TURN_ENDS: new Set(['api_error', 'hook:stop_failure']),
      checkUsageLimitNow,
      // Everything after the check is out of this test's scope.
      panePendingSubagents: { set: () => { throw new Error('stop') } },
      questionActionFor: () => { throw new Error('stop') },
    })
    for (const detail of ['hook:stop_failure', 'api_error', 'end_turn']) {
      try { handler({ event_type: 'turn_complete', pane_id: 'p', detail }) } catch { /* stopped past the check */ }
    }
    expect(checkUsageLimitNow.mock.calls).toEqual([['p'], ['p']])
  })
})

// 12-11 IDA: panes answered normally on the new week's quota while their
// limit flag stood until 12/17, so the chat kept saying "out of quota" and the
// rescue scan kept listing them as waiting for the reset.
describe('a turn that ended normally', () => {
  it('drops the pane\'s limit flag, without remembering it as a judgement', () => {
    const pane = { id: 'p', usageLimitAt: 1 as number | null }
    const clearPaneUsageLimit = vi.fn()
    const fns = appFunctions(['clearUsageLimitAfterTurn'], { panes: ref([pane]), clearPaneUsageLimit, paneIdleSinceLimit: new Set() })
    fns.clearUsageLimitAfterTurn('p')
    expect(clearPaneUsageLimit).toHaveBeenCalledWith(pane, 'turn-completed', false)
    pane.usageLimitAt = null
    fns.clearUsageLimitAfterTurn('p')
    expect(clearPaneUsageLimit).toHaveBeenCalledTimes(1)
  })

  it('is what every turn end but an API error runs', () => {
    const clearUsageLimitAfterTurn = vi.fn()
    const handler = backendHandler('agent.activity', {
      API_ERROR_TURN_ENDS: new Set(['api_error', 'hook:stop_failure']),
      checkUsageLimitNow: () => {},
      clearUsageLimitAfterTurn,
      noteTurnEndedNormally: () => {},
      panePendingSubagents: { set: () => { throw new Error('stop') } },
      questionActionFor: () => { throw new Error('stop') },
    })
    for (const detail of ['hook:stop_failure', 'api_error', 'end_turn', undefined]) {
      try { handler({ event_type: 'turn_complete', pane_id: 'p', detail }) } catch { /* stopped past the check */ }
    }
    try { handler({ event_type: 'agent_active', pane_id: 'p' }) } catch { /* stopped past the check */ }
    expect(clearUsageLimitAfterTurn.mock.calls).toEqual([['p'], ['p']])
  })
})
