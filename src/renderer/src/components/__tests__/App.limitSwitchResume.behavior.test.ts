// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { restartPaneForAccountSwitch } from '../../lib/accountSwitchRestart'
import { switchContinueText } from '../../lib/loopFailoverResume'

// 12-06: a pane stopped at its usage limit was moved by a chat's account
// switch and then sat idle for two hours. These run the real App functions
// (IO replaced at the boundaries) for the switch paths that must tell such a
// pane to carry on and keep its old banner from reading as a new hit.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)

function transpile(code: string): string {
  return ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
}

// App.vue names these helpers reach that the scopes below do not exercise
// (G4 pane check, G6 resume after the quota reset).
const appDefaults: Record<string, unknown> = {
  schedulePaneRecoveryCheck: () => {},
  noteAccountSwitchStart: () => {},
  resumeAfterQuotaReset: async () => {},
  leaveLimitMenuOnly: async () => true,
  limitMenuShown: () => false,
}

function appFunctions(names: string[], scope: Record<string, unknown>) {
  const selected = ast.statements.filter((node) => ts.isFunctionDeclaration(node) && names.includes(node.name?.text ?? ''))
  if (selected.length !== names.length) throw new Error('Missing App declaration')
  const js = transpile(selected.map((node) => node.getText(ast)).join('\n'))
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
    })
    handler({ reason: 'set_default', agent_key: 'claude', forced: true, unattended: true, defaults: { claude: 'a10' } })
    expect(restartAgentPanes).toHaveBeenCalledTimes(1)
    const opts = (restartAgentPanes.mock.calls[0] as unknown[])[1] as { unattended: boolean; limitedAtSwitch: Map<string, number | null> }
    expect(opts.unattended).toBe(true)
    expect([...opts.limitedAtSwitch]).toEqual([['p-limit', 1234]])
  })

  it('the restarted pane is told to carry on, its opener is told, and its old reset goes along', async () => {
    // The flag is already cleared, as it is by the time the restart runs.
    const old = { id: 'p-limit', agentKey: 'claude', usageLimitAt: null, usageLimitUntil: null }
    const armPaneContinue = vi.fn()
    const announceResumedFromLimit = vi.fn()
    const carryLimitDismissal = vi.fn()
    const fns = appFunctions(['restartAgentPanes'], {
      panes: ref([old]),
      paneRefs: {},
      paneNeedsAccountRestart: () => true,
      switchMovesPane: () => true,
      accountFollow: new Map(),
      accountSwitchBusy: () => false,
      accountSwitchQueue: { enqueue: vi.fn() },
      pipelineLog: () => {},
      paneResumeSessionId: () => 'sess',
      runAccountRestartBatch: async (ids: string[], run: (id: string) => Promise<unknown>) => { for (const id of ids) await run(id) },
      restartPaneForAccountSwitch,
      countPanesBusyForRebuild: () => 0,
      rebuildPaneViaResume: async (_id: string, opts: { onReplaced: (id: string) => void }) => { opts.onReplaced('p-new'); return undefined },
      announceSwitchInterrupted: vi.fn(),
      carryLimitDismissal,
      armPaneContinue,
      announceResumedFromLimit,
      switchContinueText,
      promptSafeAccountName: () => 'Account 10',
      cliProfilesApi: { defaultProfileId: () => 'a10' },
      FOLLOW_SWITCH_AGENT: 'claude',
      notifyRestore: { toast: vi.fn() },
      i18n: { global: { t: (k: string) => k } },
    })
    await fns.restartAgentPanes('claude', { unattended: true, limitedAtSwitch: new Map([['p-limit', 1234]]) })
    expect(carryLimitDismissal).toHaveBeenCalledWith(1234, 'p-new')
    expect(armPaneContinue).toHaveBeenCalledWith('p-new', switchContinueText('Account 10'))
    expect(announceResumedFromLimit).toHaveBeenCalledWith('claude', 'p-new', 'p-limit', 'a10')
  })
})

describe('an unattended switch that finds a pane at the limit still busy', () => {
  it('restarts it once idle and still tells it to carry on, with its opener told and its reset carried', async () => {
    const old = { id: 'p-limit', agentKey: 'claude', usageLimitAt: null, usageLimitUntil: null }
    const queued: Array<{ run: () => Promise<{ status: string }> }> = []
    let busy = true
    const rebuild = vi.fn(async (_id: string, opts: { onReplaced: (id: string) => void; forceWhenRunning?: boolean }) => {
      opts.onReplaced('p-new')
      return undefined
    })
    const armPaneContinue = vi.fn()
    const announceResumedFromLimit = vi.fn()
    const carryLimitDismissal = vi.fn()
    const fns = appFunctions(['restartAgentPanes'], {
      panes: ref([old]),
      paneRefs: {},
      paneNeedsAccountRestart: () => true,
      switchMovesPane: () => true,
      accountFollow: new Map(),
      accountSwitchBusy: () => busy,
      accountSwitchQueue: { enqueue: (job: { run: () => Promise<{ status: string }> }) => queued.push(job) },
      pipelineLog: () => {},
      paneResumeSessionId: () => 'sess',
      runAccountRestartBatch: async (ids: string[], run: (id: string) => Promise<unknown>) => { for (const id of ids) await run(id) },
      restartPaneForAccountSwitch,
      countPanesBusyForRebuild: () => 0,
      rebuildPaneViaResume: rebuild,
      announceSwitchInterrupted: vi.fn(),
      carryLimitDismissal,
      armPaneContinue,
      announceResumedFromLimit,
      switchContinueText,
      promptSafeAccountName: () => 'Account 10',
      cliProfilesApi: { defaultProfileId: () => 'a10' },
      FOLLOW_SWITCH_AGENT: 'claude',
      notifyRestore: { toast: vi.fn() },
      i18n: { global: { t: (k: string) => k } },
    })
    await fns.restartAgentPanes('claude', { unattended: true, limitedAtSwitch: new Map([['p-limit', 1234]]) })
    expect(rebuild).not.toHaveBeenCalled()
    expect(queued).toHaveLength(1)
    busy = false
    expect(await queued[0].run()).toEqual({ status: 'restarted' })
    // Idle by then: never forced.
    expect((rebuild.mock.calls[0] as unknown[])[1]).not.toHaveProperty('forceWhenRunning')
    expect(carryLimitDismissal).toHaveBeenCalledWith(1234, 'p-new')
    expect(armPaneContinue).toHaveBeenCalledWith('p-new', switchContinueText('Account 10'))
    expect(announceResumedFromLimit).toHaveBeenCalledWith('claude', 'p-new', 'p-limit', 'a10')
  })
})

describe('the reset carried onto a replacement pane', () => {
  it('survives the watcher start, so the resumed repaint is not a new hit', () => {
    vi.useFakeTimers()
    const paneHealthWatchers = new Map<string, any>()
    const fns = appFunctions(['carryLimitDismissal', 'startPaneHealthWatcher', 'stopPaneHealthWatcher'], {
      carriedLimitDismissals: new Map<string, number>(),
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
    const fns = appFunctions(['checkUsageLimitNow'], {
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
