// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { deadBeforeSwitch, markSwitchChecked, noteSwitchStart, paneProblems, remediesFor } from '../../lib/paneRecoveryCheck'

// G4 review 12-09: run the actual App check functions with IO replaced at
// their boundaries (mounting App starts terminal and backend lifecycles).
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const names = ['runPaneRecoveryCheck', 'paneRecoveryTargets', 'paneRecoveryInput', 'remedyPane', 'schedulePaneRecoveryCheck', 'noteAccountSwitchStart', 'deadPaneIds', 'paneIsDead']

function appFunctions(scope: Record<string, unknown>) {
  const selected = ast.statements.filter((node) => ts.isFunctionDeclaration(node) && names.includes(node.name?.text ?? ''))
  if (selected.length !== names.length) throw new Error('Missing App declaration')
  const js = ts.transpileModule(selected.map((node) => node.getText(ast)).join('\n'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  return new Function(...Object.keys(scope), `${js}\nreturn { ${names.join(',')} }`)(...Object.values(scope)) as Record<string, (...args: any[]) => any>
}

type Pane = { id: string; agentKey: string; realized: boolean; profileId?: string }

function harness(panes: Pane[], status: Record<string, string>, busy: Set<string> = new Set()) {
  const rebuild = vi.fn(async (id: string, _opts?: Record<string, unknown>) => (busy.has(id) ? 'busy' : undefined))
  const report = vi.fn()
  const fns = appFunctions({
    panes: ref(panes),
    paneRefs: new Proxy({}, { get: (_t, id: string) => ({ sessionId: status[id] === 'exited' ? null : `s-${id}`, displayStatus: status[id] }) }),
    paneScreenAgentKey: (p: Pane) => p.agentKey,
    cliProfilesApi: { defaultProfileId: () => 'live' },
    screenShowsLimitMenu: () => false,
    paneVisibleScreen: () => '',
    paneHealthWatchers: new Map(),
    paneAccountFixed: () => false,
    accountSwitchBusy: (id: string) => busy.has(id),
    messaging: { queuedCountFor: () => 0, pump: vi.fn() },
    deliveryHoldKey: () => null,
    rebuildPaneViaResume: rebuild,
    resolvePaneAccountMismatch: vi.fn(async () => ({ ok: true })),
    leaveLimitMenuAfterSwitch: vi.fn(async () => {}),
    pipelineLog: vi.fn(),
    sleep: async () => {},
    PANE_RECHECK_MS: 0,
    paneProblems,
    remediesFor,
    reportUnrecoveredPanes: report,
    TERMINAL_AGENT_KEY: 'terminal',
    console,
    switchSnapshots: new Map(),
    paneRecoveryTimers: new Map(),
    noteSwitchStart,
    deadBeforeSwitch,
    markSwitchChecked,
    PANE_CHECK_DELAY_MS: 1_000,
  })
  return { fns, rebuild, report }
}

const scope = (deadBefore: string[] = []) => ({ reason: 'switch', agentKey: 'claude', deadBefore: new Set(deadBefore) })

describe('the pane check after a switch', () => {
  it('never reopens a pane at work, even on another account', async () => {
    const h = harness(
      [{ id: 'busy', agentKey: 'claude', realized: true, profileId: 'old' }],
      { busy: 'running' },
      new Set(['busy']),
    )
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild).not.toHaveBeenCalled()
    expect(h.report).not.toHaveBeenCalled()
  })

  it('reports a pane whose reopen came back busy, without forcing it', async () => {
    const h = harness([{ id: 'p', agentKey: 'claude', realized: true }], { p: 'exited' }, new Set(['p']))
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild).toHaveBeenCalledTimes(1)
    expect(h.rebuild.mock.calls[0][1]).not.toHaveProperty('forceWhenRunning')
    expect(h.report).toHaveBeenCalledTimes(1)
  })

  it('leaves alone a pane that was dead before the switch began', async () => {
    const h = harness([{ id: 'left', agentKey: 'claude', realized: true }], { left: 'exited' })
    await h.fns.runPaneRecoveryCheck(scope(['left']))
    expect(h.rebuild).not.toHaveBeenCalled()
    expect(h.report).not.toHaveBeenCalled()
  })

  it('reopens a pane the switch left dead', async () => {
    const h = harness([{ id: 'gone', agentKey: 'claude', realized: true }], { gone: 'exited' })
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild).toHaveBeenCalledWith('gone', expect.objectContaining({ offerContinue: true }))
  })
})

// Review 12-09 (1): two separate switches within half an hour. A pane the
// user exited between them is not the second switch's doing.
describe('a second switch', () => {
  afterEach(() => { vi.useRealTimers() })

  it('does not reopen a pane the user exited after the first one was checked', async () => {
    vi.useFakeTimers()
    const status: Record<string, string> = { mine: 'idle' }
    const h = harness([{ id: 'mine', agentKey: 'claude', realized: true }], status)
    h.fns.noteAccountSwitchStart('claude')
    h.fns.schedulePaneRecoveryCheck('switch', { agentKey: 'claude' })
    await vi.advanceTimersByTimeAsync(1_000)
    expect(h.rebuild).not.toHaveBeenCalled()
    status.mine = 'exited' // the user's own /exit
    vi.advanceTimersByTime(10 * 60_000)
    h.fns.noteAccountSwitchStart('claude')
    h.fns.schedulePaneRecoveryCheck('switch', { agentKey: 'claude' })
    await vi.advanceTimersByTimeAsync(1_000)
    expect(h.rebuild).not.toHaveBeenCalled()
    expect(h.report).not.toHaveBeenCalled()
  })
})

