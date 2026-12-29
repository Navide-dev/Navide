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
const names = ['terminalTwins', 'panesOnCli', 'runPaneRecoveryCheck', 'checkRecoveredPanes', 'leftOnResumeMenu', 'resumeMenuUp', 'leftOnOtherMenu', 'paneRecoveryTargets', 'paneRecoveryInput', 'remedyPane', 'schedulePaneRecoveryCheck', 'noteAccountSwitchStart', 'deadPaneIds', 'paneIsDead', 'paneKeptForUser', 'switchHoldsDraft', 'paneHasBackgroundTasks', 'quotaRestartHeld', 'quotaPaneHold', 'paneInTurn']

function appFunctions(scope: Record<string, unknown>) {
  const selected = ast.statements.filter((node) => ts.isFunctionDeclaration(node) && names.includes(node.name?.text ?? ''))
  if (selected.length !== names.length) throw new Error('Missing App declaration')
  const js = ts.transpileModule(selected.map((node) => node.getText(ast)).join('\n'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  return new Function(...Object.keys(scope), `${js}\nreturn { ${names.join(',')} }`)(...Object.values(scope)) as Record<string, (...args: any[]) => any>
}

type Pane = { id: string; agentKey: string; realized: boolean; profileId?: string }

function harness(panes: Pane[], status: Record<string, string>, busy: Set<string> = new Set(), followed: Map<string, string> = new Map(), quiet: Set<string> = new Set(),
  drafts: Set<string> = new Set(), failure?: string, limitMenu = false, kept: { draft?: string; background?: string; held?: string; menu?: string } = {}, onMenu: string[] = []) {
  const rebuild = vi.fn(async (id: string, _opts?: Record<string, unknown>) => (busy.has(id) ? 'busy' : failure))
  const report = vi.fn()
  const leave = vi.fn(async () => {})
  const follow = vi.fn()
  const agentRestarting = vi.fn((_agent: string) => false)
  const timers = new Map()
  const autoOpenedAt = new Map<string, { at: number; cause: string; since?: number; presses?: number }>()
  const fns = appFunctions({
    panes: ref(panes),
    paneRefs: new Proxy({}, { get: (_t, id: string) => ({ sessionId: status[id] === 'exited' ? null : `s-${id}`, displayStatus: status[id], hasDraft: kept.draft === id || drafts.has(id), hasTrackedBackgroundTasks: () => kept.background === id }) }),
    paneDraftHeldForReclaim: () => false,
    paneScreenAgentKey: (p: Pane) => p.agentKey,
    cliProfilesApi: { defaultProfileId: () => 'live' },
    screenShowsLimitMenu: (screen: string) => screen === 'limit',
    paneVisibleScreen: (id: string) => (kept.menu === id ? 'limit' : onMenu.includes(id) ? 'menu' : onMenu.includes(`${id}: other`) ? 'other' : ''),
    messagingHoldKey: () => null,
    userDialogShown: () => false,
    paneOnPaidLimitMenu: () => false,
    paneTurnActiveAt: new Map(),
    AWAITING_SCREEN_LINES: 25,
    paneHealthWatchers: new Map(),
    paneAccountFixed: () => false,
    accountSwitchBusy: (id: string) => busy.has(id),
    onKeyForNewPanes: (p: Pane) => p.profileId === 'key',
    accountFollow: { has: (id: string) => id !== 'fixed' },
    FOLLOW_SWITCH_AGENT: 'claude',
    paneParkedOnPrompt: (id: string) => status[id] === 'awaiting' && !limitMenu,
    switchQuietTurn: (id: string) => quiet.has(id),
    limitMenuShown: (id: string) => limitMenu || kept.menu === id,
    switchPending: { has: (id: string) => followed.has(id), get: (id: string) => (followed.has(id) ? { state: followed.get(id) } : undefined) },
    messaging: { queuedCountFor: () => 0, pump: vi.fn() },
    deliveryHoldKey: () => null,
    rebuildPaneViaResume: rebuild,
    resolvePaneAccountMismatch: vi.fn(async () => ({ ok: true })),
    leaveLimitMenuAfterSwitch: leave,
    pipelineLog: vi.fn(),
    sleep: async () => {},
    PANE_RECHECK_MS: 0,
    paneProblems,
    remediesFor,
    reportUnrecoveredPanes: report,
    followPanesLeftBehind: follow,
    TERMINAL_AGENT_KEY: 'terminal',
    switchChecksRunning: 0,
    autoOpenedAt,
    RESUME_MENU_ANSWER_MS: 10_000,
    RESUME_MENU_MAX_PRESSES: 3,
    RESUME_MENU_RETRY_MS: 3_000,
    resumeMenuAutoOption: () => null,
    numberedMenuUp: (screen: string) => screen === 'other',
    paneTurnStartedAt: new Map([['worked', Date.now()]]),
    screenShowsResumeMenu: (screen: string) => screen === 'menu',
    console,
    switchSnapshots: new Map(),
    paneRecoveryTimers: timers,
    noteSwitchStart,
    deadBeforeSwitch,
    markSwitchChecked,
    PANE_CHECK_DELAY_MS: 1_000,
    quotaFailover: { agentRestarting, paneAwaitsSwitch: (id: string) => kept.held === id },
  })
  return { fns, rebuild, report, follow, agentRestarting, leave, timers, autoOpenedAt }
}

const scope = (deadBefore: string[] = []) => ({ reason: 'switch', agentKey: 'claude', deadBefore: new Set(deadBefore) })

describe('the pane check after a switch', () => {
  it('leaves a pane in a turn its badge no longer shows to the switch that follows it', async () => {
    const pane = { id: 'quiet', agentKey: 'claude', realized: true, profileId: 'old' }
    const h = harness([pane], { quiet: 'idle' }, new Set(), new Map(), new Set(['quiet']))
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild).not.toHaveBeenCalled()
    expect(h.report).not.toHaveBeenCalled()
  })

  // Past half an hour without activity, or after a reload, no turn is known of it.
  it('leaves a pane that waits for the user\'s answer, and not one that shows the limit menu', async () => {
    const pane = { id: 'asks', agentKey: 'claude', realized: true, profileId: 'old' }
    const h = harness([pane], { asks: 'awaiting' })
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild).not.toHaveBeenCalled()
    const menu = harness([pane], { asks: 'awaiting' }, new Set(), new Map(), new Set(), new Set(), undefined, true)
    await menu.fns.runPaneRecoveryCheck(scope())
    expect(menu.rebuild).toHaveBeenCalledTimes(1)
  })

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

  // Without an account named it would start on the key for new panes and begin to charge.
  it('reopens a pane on another account on the login, and leaves one on the key for new panes', async () => {
    const h = harness([{ id: 'p', agentKey: 'claude', realized: true, profileId: 'old' }, { id: 'k', agentKey: 'claude', realized: true, profileId: 'key' },
      { id: 'fixed', agentKey: 'claude', realized: true, profileId: 'old' }], { p: 'idle', k: 'idle', fixed: 'idle' })
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild.mock.calls.map(([id, opts]) => [id, opts?.profileId])).toEqual([['p', ''], ['fixed', undefined]])
  })

  // Its background work has been quiet for half an hour, so its badge is idle.
  it('leaves a pane the user\'s switch still follows to that switch', async () => {
    const panes = [{ id: 'bg', agentKey: 'claude', realized: true, profileId: 'old' }]
    const h = harness(panes, { bg: 'idle' }, new Set(), new Map([['bg', 'background']]))
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild).not.toHaveBeenCalled()
    expect(h.report).not.toHaveBeenCalled()
    // One nothing follows is reopened, as before.
    const plain = harness(panes, { bg: 'idle' })
    await plain.fns.runPaneRecoveryCheck(scope())
    expect(plain.rebuild).toHaveBeenCalledTimes(1)
  })

  // The report also goes to the bound chats, where the switch may have been made.
  it.each(['needs-user', 'failed', 'no-resume', 'newer-conversation'])('reports a pane that switch waits on the user for (%s), and does not reopen it', async (state) => {
    const panes = [{ id: 'asks', agentKey: 'claude', realized: true, profileId: 'old' }]
    const h = harness(panes, { asks: 'awaiting' }, new Set(), new Map([['asks', state]]))
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild).not.toHaveBeenCalled()
    expect(h.report).toHaveBeenCalledTimes(1)
    expect(h.report.mock.calls[0][0]).toMatchObject([{ pane: { id: 'asks' }, problems: ['wrong-account'] }])
  })

  it('leaves what the user typed and did not send alone, and tells about the pane', async () => {
    const h = harness([{ id: 'typed', agentKey: 'claude', realized: true, profileId: 'old' }], { typed: 'idle' },
      new Set(), new Map(), new Set(), new Set(['typed']))
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild).not.toHaveBeenCalled()
    expect(h.report.mock.calls[0][0]).toMatchObject([{ pane: { id: 'typed' }, problems: ['wrong-account'] }])
  })

  it('does not stop a pane the user began to type in while its conversation was looked up', async () => {
    const drafts = new Set<string>()
    const h = harness([{ id: 'typed', agentKey: 'claude', realized: true, profileId: 'old' }], { typed: 'idle' },
      new Set(), new Map(), new Set(), drafts)
    const held: boolean[] = []
    h.rebuild.mockImplementation(async (id: string, opts?: Record<string, unknown>) => {
      drafts.add(id)
      held.push((opts!.heldBeforeKill as () => boolean)())
      return 'busy'
    })
    await h.fns.runPaneRecoveryCheck(scope())
    expect(held).toEqual([true])
    expect(h.report.mock.calls[0][0]).toMatchObject([{ pane: { id: 'typed' }, problems: ['wrong-account'] }])
  })

  it.each(['no-session', 'not-resumable'])('tells about a pane an automatic switch left because it has nothing to resume (%s)', async (failure) => {
    const h = harness([{ id: 'left', agentKey: 'claude', realized: true, profileId: 'old' }, { id: 'moved', agentKey: 'claude', realized: true, profileId: 'live' }],
      { left: 'idle', moved: 'idle' }, new Set(), new Map(), new Set(), new Set(), failure)
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild.mock.calls.map(([id]) => id)).toEqual(['left'])
    expect(h.report.mock.calls[0][0]).toMatchObject([{ pane: { id: 'left' }, problems: ['wrong-account'] }])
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

  it('says its reopening is part of the change of account, and that of any other check is not', async () => {
    for (const reason of ['switch', 'restore', 'backend-restart']) {
      const h = harness([{ id: 'gone', agentKey: 'claude', realized: true }], { gone: 'exited' })
      await h.fns.runPaneRecoveryCheck({ ...scope(), reason })
      expect(h.rebuild).toHaveBeenCalledWith('gone', expect.objectContaining({ forAccount: reason === 'switch' }))
    }
  })
})

describe('the check while an automatic switch still restarts its panes', () => {
  afterEach(() => vi.useRealTimers())
  it('waits until the last one is done, then runs', async () => {
    vi.useFakeTimers()
    const h = harness([{ id: 'idle', agentKey: 'claude', realized: true, profileId: 'old' }], { idle: 'idle' })
    h.agentRestarting.mockReturnValue(true)
    h.fns.schedulePaneRecoveryCheck('switch', { agentKey: 'claude' })
    await vi.advanceTimersByTimeAsync(5_000)
    expect(h.rebuild).not.toHaveBeenCalled()
    h.agentRestarting.mockReturnValue(false)
    await vi.advanceTimersByTimeAsync(1_000)
    expect(h.rebuild.mock.calls.map((c) => c[0])).toEqual(['idle'])
  })
})

// 12-25: an automatic switch leaves a pane on a prompt on its old account on
// purpose (it follows once answered). The check 90 s later read that as "on the
// wrong account" and reopened it, and the question was gone.
describe('a pane the switch left on a prompt', () => {
  it('is not reopened by the check; an idle one left on the old account is', async () => {
    const h = harness(
      [
        { id: 'asking', agentKey: 'claude', realized: true, profileId: 'old' },
        { id: 'idle', agentKey: 'claude', realized: true, profileId: 'old' },
      ],
      { asking: 'awaiting', idle: 'idle' },
    )
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild.mock.calls.map((c) => c[0])).toEqual(['idle'])
  })

  it('nor is one that holds typed text or background work, until that is gone', async () => {
    const kept: { draft?: string; background?: string } = { draft: 'typed', background: 'working' }
    const h = harness(
      ['typed', 'working'].map((id) => ({ id, agentKey: 'claude', realized: true, profileId: 'old' })),
      { typed: 'idle', working: 'idle' }, new Set(), new Map(), new Set(), new Set(), undefined, false, kept,
    )
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild).not.toHaveBeenCalled()
    kept.draft = kept.background = undefined
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild.mock.calls.map((c) => c[0])).toEqual(['typed', 'working'])
  })

  it('nor is one the automatic switch still waits for', async () => {
    const h = harness([{ id: 'held', agentKey: 'claude', realized: true, profileId: 'old' }], { held: 'idle' }, new Set(), new Map(), new Set(), new Set(), undefined, false, { held: 'held' })
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild).not.toHaveBeenCalled()
  })

  it('is left on its limit menu while the automatic switch still waits for it; another one leaves it', async () => {
    const pane = { id: 'p', agentKey: 'claude', realized: true, profileId: 'live' }
    const held = harness([pane], { p: 'running' }, new Set(), new Map(), new Set(), new Set(), undefined, false, { held: 'p', menu: 'p' })
    await held.fns.runPaneRecoveryCheck(scope())
    expect(held.leave).not.toHaveBeenCalled()
    const other = harness([pane], { p: 'running' }, new Set(), new Map(), new Set(), new Set(), undefined, false, { menu: 'p' })
    await other.fns.runPaneRecoveryCheck(scope())
    expect(other.leave).toHaveBeenCalledWith('p', true)
  })

  it('is looked at once more right before it is closed; an exited one is reopened all the same', async () => {
    const status: Record<string, string> = { idle: 'idle', gone: 'exited' }
    const h = harness([
      { id: 'idle', agentKey: 'claude', realized: true, profileId: 'old' },
      { id: 'gone', agentKey: 'claude', realized: true, profileId: 'live' },
    ], status)
    const held: Record<string, boolean> = {}
    h.rebuild.mockImplementation(async (id: string, opts?: Record<string, unknown>) => {
      // A question came up while the conversation was looked for.
      if (id === 'idle') status.idle = 'awaiting'
      held[id] = (opts!.heldBeforeKill as () => boolean)()
      return held[id] ? 'busy' : undefined
    })
    await h.fns.runPaneRecoveryCheck(scope())
    expect(held).toEqual({ idle: true, gone: false })
  })

  it('is not reopened when it began to ask while the check reopened the panes before it', async () => {
    const status: Record<string, string> = { first: 'idle', second: 'idle' }
    const h = harness(
      [
        { id: 'first', agentKey: 'claude', realized: true, profileId: 'old' },
        { id: 'second', agentKey: 'claude', realized: true, profileId: 'old' },
      ],
      status,
    )
    h.rebuild.mockImplementationOnce(async () => { status.second = 'awaiting'; return undefined })
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.rebuild.mock.calls.map((c) => c[0])).toEqual(['first'])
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
    // Panes still behind are followed from there on, also when the check found nothing.
    expect(h.follow).toHaveBeenCalledTimes(1)
    status.mine = 'exited' // the user's own /exit
    vi.advanceTimersByTime(10 * 60_000)
    h.fns.noteAccountSwitchStart('claude')
    h.fns.schedulePaneRecoveryCheck('switch', { agentKey: 'claude' })
    await vi.advanceTimersByTimeAsync(1_000)
    expect(h.rebuild).not.toHaveBeenCalled()
    expect(h.report).not.toHaveBeenCalled()
  })
})

// 12-26: a menu Navide did not answer raises no notification of its own.
describe('a pane a switch left on the resume menu', () => {
  const ids = ['left', 'just-now', 'woken', 'own', 'moved']
  const menus = () => {
    const h = harness(ids.map((id) => ({ id, agentKey: 'claude', realized: true, profileId: 'live' })), Object.fromEntries(ids.map((id) => [id, 'awaiting'])),
      new Set(), new Map(), new Set(), new Set(), undefined, false, {}, ['left', 'just-now', 'woken', 'own'])
    const long = Date.now() - 60_000
    h.autoOpenedAt.set('left', { at: long, cause: 'switch' })
    h.autoOpenedAt.set('just-now', { at: Date.now(), cause: 'switch' })
    h.autoOpenedAt.set('woken', { at: long, cause: 'wake' })
    h.autoOpenedAt.set('moved', { at: long, cause: 'switch' })
    return h
  }

  it('is named by the check, once, and not reopened', async () => {
    const h = menus()
    await h.fns.runPaneRecoveryCheck(scope())
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.report.mock.calls).toEqual([[[{ pane: expect.objectContaining({ id: 'left' }), problems: ['resume-menu'] }]]])
    expect(h.rebuild).not.toHaveBeenCalled()
  })

  it('is named on a menu Navide does not know too, not once a turn began there', async () => {
    const h = harness(['other', 'worked'].map((id) => ({ id, agentKey: 'claude', realized: true, profileId: 'live' })), { other: 'idle', worked: 'idle' },
      new Set(), new Map(), new Set(), new Set(), undefined, false, {}, ['other: other', 'worked: other'])
    for (const id of ['other', 'worked']) h.autoOpenedAt.set(id, { at: Date.now() - 60_000, cause: 'switch' })
    await h.fns.runPaneRecoveryCheck(scope())
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.report.mock.calls).toEqual([[[{ pane: expect.objectContaining({ id: 'other' }), problems: ['resume-menu'] }]]])
    expect(h.rebuild).not.toHaveBeenCalled()
  })

  it('is not named while the menu is being answered, and is once that was given up', async () => {
    const h = menus()
    h.autoOpenedAt.set('left', { at: Date.now() - 60_000, cause: 'switch', since: Date.now() - 4_000, presses: 2 })
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.report).not.toHaveBeenCalled()
    h.autoOpenedAt.set('left', { at: Date.now() - 60_000, cause: 'switch', since: Date.now() - 4_000, presses: 3 })
    await h.fns.runPaneRecoveryCheck(scope())
    expect(h.report).toHaveBeenCalledTimes(1)
  })

  it('is not looked for after a restore', async () => {
    const h = menus()
    await h.fns.runPaneRecoveryCheck({ ...scope(), reason: 'restore' })
    expect(h.report).not.toHaveBeenCalled()
  })
})

// 12-26: Claude's resume menu is answered after a switch of every pane only.
describe('a pane the check reopens', () => {
  afterEach(() => { vi.useRealTimers() })

  it.each([
    ['a switch of one pane leaves its menu to the user', [false], undefined],
    ['a switch of every pane has it answered', [true], 'switch'],
    ['one of each, checked together, has it answered', [true, false], 'switch'],
    ['the other way round too', [false, true], 'switch'],
    ['one that does not say leaves it to the user', [undefined], undefined],
  ])('%s', async (_what, switches, cause) => {
    vi.useFakeTimers()
    const h = harness([{ id: 'gone', agentKey: 'claude', realized: true }], { gone: 'exited' })
    for (const bulk of switches) h.fns.schedulePaneRecoveryCheck('switch', { agentKey: 'claude', bulk })
    // Dead since the switch began, not before it.
    for (const { scope: pending } of (h.timers as Map<string, { scope: { deadBefore: Set<string> } }>).values()) pending.deadBefore.clear()
    await vi.advanceTimersByTimeAsync(1_000)
    expect(h.rebuild).toHaveBeenCalledTimes(1)
    expect(h.rebuild.mock.calls[0][1]?.switchCause).toBe(cause)
  })
})
