// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { boxHoldsUnsent, createCarriedDrafts, draftOfPanes, readCarriedDraft, withOwedCarry } from '../../lib/switchCarryOver'
import { createPaneContinueRegistry } from '../../lib/paneContinueRegistry'
import { paneProblems, remediesFor } from '../../lib/paneRecoveryCheck'
import { sessionRunningElsewhere } from '../../lib/paneOpenAnswer'
import { isTurnInFlight, messagingGateStatus } from '../../lib/agentMessaging'
import { paneBusyForRebuild } from '../../platform/plugin-shell/lib/resume-command'
import { runAccountRestartBatch } from '../../composables/useCliProfiles'
import { createAccountSwitchQueue } from '../../lib/accountSwitchQueue'
import { restartPaneForAccountSwitch, switchMovesPane } from '../../lib/accountSwitchRestart'
import { withDescendants } from '../../lib/paneLineage'
import { createSwitchPendingPanes } from '../../lib/switchPendingPanes'

// Opening a conversation that is already open gives a second pane on the same running
// CLI. Ending that CLI for one of the panes ends it for both, and the backend tells no
// one: the other pane read "running", was reopened over the first one's new CLI, and so on.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
function decl(name: string): string {
  const node = ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === name)
  if (!node) throw new Error(`${name} not found`)
  return node.getText(ast)
}
const NAMES = ['rebuildPaneViaResume', 'onKill', 'conversationRunner', 'sessionHolders', 'terminalTwins', 'joinedToTwin', 'armPaneContinue', 'rebuildCarrying', 'rebuildTakingDraft',
  'panesOnCli', 'paneHasBackgroundTasks', 'paneBackgroundTaskIds', 'switchQuietTurn', 'switchTurnOpen', 'takeSwitchCarry',
  'switchHoldsDraft', 'switchDraft', 'unsentOnCli', 'switchStaysPut', 'switchQuestionOpen', 'quotaDraftGoes', 'paneKeptForUser',
  'leftByTwin', 'closePane', 'closePanes', 'batchKill', 'descendantPaneIds', 'killDescendants', 'killWithDescendants', 'closeRunGroup', 'onStopAgentIdentity', 'paneStays', 'reopenLeft', 'reclaimCandidate', 'restartAgentPanes', 'trackSwitchRestart', 'switchMovesNow', 'switchMayForce', 'switchPaneWaits', 'switchNeedsUser', 'accountSwitchBusy', 'messagingHoldKey',
  'runPaneRecoveryCheck', 'checkRecoveredPanes', 'paneRecoveryTargets', 'paneRecoveryInput', 'remedyPane']
const js = ts.transpileModule(NAMES.map(decl).join('\n'), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
}).outputText

/** Stands in for whatever else those functions touch. */
const nothing: any = new Proxy(function () {}, {
  get: (_t, key) => (key === 'then' || key === Symbol.toPrimitive || key === Symbol.iterator ? undefined : nothing),
  apply: () => undefined,
})

/** a started the CLI; b was opened on the same conversation and shows it too. */
function harness() {
  const alive = new Set(['pty-1'])
  /** CLIs ended because another pane resumed their conversation. */
  const reaped: string[] = []
  const panes = { value: ['a', 'b'].map((id) => pane(id)) }
  const paneRefs: Record<string, any> = { a: view('pty-1', false), b: view('pty-1', true) }
  let spawned = 0
  function pane(id: string): any {
    return {
      id, realized: true, restoring: false, agentKey: 'claude', agentLabel: 'Claude', workspacePath: '/ws', pinnedSessionId: 'sid',
      sessionOnDisk: true, profileId: 'acct-a', origin: 'manual', customName: id.toUpperCase(), preparationStatus: 'ready',
    }
  }
  function view(pty: string, reattached: boolean): any {
    const ref: any = { status: 'running', displayStatus: 'idle', sessionId: pty, reattached, tasks: [] as string[], lastUserKeyAt: 0, typed: '' }
    ref.unsentPrompt = ref.draftText = () => ref.typed
    ref.lastSubmittedPrompt = () => ''
    ref.noteBackgroundTasks = (kind: string, ids: string[]) => { ref.tasks = kind === 'start' ? [...ref.tasks, ...ids] : ref.tasks.filter((t: string) => !ids.includes(t)) }
    ref.hasTrackedBackgroundTasks = () => ref.tasks.length > 0
    ref.trackedBackgroundTaskIds = () => [...ref.tasks]
    // As terminal.kill does: nobody hears of it, not even the other pane on that CLI.
    ref.kill = async () => { alive.delete(pty); ref.status = 'exited' }
    ref.letGo = () => { ref.sessionId = '' }
    ref.endedByTwin = (reopened = false) => { ref.status = ref.displayStatus = 'exited'; ref.endedWithTwin = reopened; ref.tasks = [] }
    return ref
  }
  const toast = vi.fn()
  const arm = vi.fn()
  const restoreSwitchCarry = vi.fn()
  const noteAutoOpened = vi.fn()
  const scope: Record<string, any> = {
    panes, paneRefs, withDescendants, selectedPaneIds: { value: new Set() }, sessionRunningElsewhere, joinedPanes: new Set<string>(), closingPanes: new Set<string>(), restoreSwitchCarry, noteAutoOpened,
    paneIsDead: (id: string) => paneRefs[id]?.status !== 'running', paneCliEnded: (id: string) => paneRefs[id]?.status === 'exited',
    paneContinues: { arm, size: () => 0, carry: () => undefined, text: () => '', atLimit: () => false, describe: vi.fn(), drop: vi.fn() }, paneContinueTimer: { id: 1 }, paneContinueTold: new Map(),
    acp: { owns: () => false }, newerLeftBehind: async () => false, paneAlive: (id: string) => panes.value.some((p) => p.id === id),
    loginPaneRestartable: () => false, paneBusyForRebuild, isTurnInFlight, notifyRestore: { toast },
    i18n: { global: { t: (key: string, args?: object) => `${key} ${JSON.stringify(args)}` } },
    paneResumeSessionId: (p: any) => p.pinnedSessionId, normalizeResumeSessionId: (_a: string, id: string) => id,
    paneRescueName: (p: any) => p.customName, acquirePaneRebuildLock: () => () => {}, cancelStalePendingCreate: async () => {},
    canResumeSession: async () => true, agentSpecs: [], buildResumeCommand: () => 'claude --resume sid', stagesApi: { stages: { value: [] } },
    accountFollow: { has: () => true, remove: vi.fn(), retire: vi.fn() }, messagingGateStatus, VENDORS_WITHOUT_TURN_END: new Set(), heldStarts: { state: () => null }, modelSwitchingPanes: new Set(), pushUnclearAt: new Map(), pushReadyPanes: new Set(), claudeComposerText: () => '',
    messaging: new Proxy({ parkWhileEnding: (_i: string, _h: string, end: () => Promise<void>) => end() } as any, { get: (t, key) => t[key] ?? nothing }),
    spawnOrHandBack: (_m: unknown, _h: string, _p: string, spawn: () => Promise<string>) => spawn(), activeQuestion: { value: null },
    spawnHistory: { value: [] }, disconnectedPaneIds: { value: [] }, issueHandoffs: { value: new Map() }, isPriorRunPane: () => false,
    useChannels: () => nothing, leftoverStash: { entries: { value: [] }, clearPane: vi.fn(), add: vi.fn() }, unrestoredCarries: new Map(), FOLLOW_SWITCH_AGENT: 'claude',
    // One input box, whichever pane it is looked at in.
    box: { value: '' }, paneVisibleScreen: () => scope.box.value, readComposerLine: (_agent: string, screen: string) => screen, boxHoldsUnsent, draftOfPanes, readCarriedDraft,
    paneScreenAgentKey: () => 'claude', paneNavideTypedLast: () => false, paneDraftHeldForReclaim: () => false, limitMenuShown: () => false, userDialogShown: () => false,
    switchAsksQuestion: () => false, limitStoppedCli: () => false, TYPING_HOLD_MS: 5_000, paneLastActiveAt: new Map(), parkedOnResumeMenu: () => false, paneOnPaidLimitMenu: () => false, withOwedCarry: (carry: unknown) => carry,
    paneTurnActiveAt: new Map(), paneTurnCompleteAt: new Map(), paneTurnInterruptedAt: new Map(), paneQuietTurnInFlight: (_p: unknown, at: number) => at > 0,
    rebuiltPaneText: (tasks: string[]) => `stopped: ${tasks.join()}`,
    paneProblems, remediesFor, switchChecksRunning: 0, sleep: async () => {}, cliProfilesApi: { defaultProfileId: () => 'acct-b' },
    // A change of account, as restartAgentPanes runs it.
    switchPending: createSwitchPendingPanes({ log: () => {}, attention: () => {} }), accountSwitchQueue: createAccountSwitchQueue(), restartPaneForAccountSwitch, switchMovesPane, runAccountRestartBatch,
    paneNeedsAccountRestart: () => true, countPanesBusyForRebuild: (ids: string[]) => ids.filter((id) => paneRefs[id].displayStatus === 'running').length,
    switchRestartedAt: new Map(), switchRestartStartedAt: new Map(), waitForSwitchRestartSlot: async () => {},
    reportUnrecoveredPanes: vi.fn(), sendUnreadReplies: async () => {}, sendQuiet: vi.fn(async () => null), paneOrderSwaps: { begin: vi.fn(), end: () => null, cancel: vi.fn() },
    spawnPane: vi.fn(async (opts: any) => {
      const id = `${opts.replacePaneId}${++spawned}`
      if (opts.restoreMode !== 'fresh' && opts.reattachPtyId && alive.has(opts.reattachPtyId)) {
        paneRefs[id] = view(opts.reattachPtyId, true)
      } else {
        for (const pty of alive) reaped.push(pty)
        alive.clear()
        alive.add(`pty-${id}`)
        paneRefs[id] = view(`pty-${id}`, false)
      }
      if (opts.joinsPane) scope.joinedPanes.add(id)
      panes.value = panes.value.map((p) => (p.id === opts.replacePaneId ? { ...pane(id), customName: p.customName, profileId: 'acct-b' } : p))
      return id
    }),
  }
  const names = new Proxy(scope, { has: (_t, key) => typeof key === 'string' && !NAMES.includes(key) && !(key in globalThis), get: (t, key) => (key in t ? t[key as string] : key === Symbol.unscopables ? undefined : nothing) })
  // eslint-disable-next-line no-new-func -- App.vue cannot be mounted
  const fns = new Function('names', `with (names) { ${js}\nreturn { ${NAMES.join(', ')} } }`)(names) as Record<string, (...args: any[]) => any>
  return { ...fns, alive, reaped, panes, paneRefs, toast, arm, scope, restoreSwitchCarry, noteAutoOpened } as any
}
const RESCUE = { reopenReason: 'rescue', suppressBusyToast: true, forceWhenRunning: true }
const SWITCH = { reopenReason: 'account-switch', suppressBusyToast: true, forceWhenRunning: true, switchCause: 'switch', automatic: true, byUser: true }

afterEach(() => vi.useRealTimers())

describe('two panes on one running CLI', () => {
  const together = (h: any) => {
    expect(h.reaped).toEqual([])
    expect(h.panes.value.map((p: any) => [p.profileId, h.paneRefs[p.id].status, h.paneRefs[p.id].sessionId]))
      .toEqual([['acct-b', 'running', 'pty-a1'], ['acct-b', 'running', 'pty-a1']])
  }

  it.each([true, false])('both idle, are on the new account as soon as it is changed (by the user: %s)', async (byUser) => {
    const h = harness()
    await h.restartAgentPanes('claude', { byUser })
    together(h)
    expect(h.scope.accountSwitchQueue.size).toBe(0)
  })

  it('at work when it is changed, both are on it once the turn ends, however late', async () => {
    vi.useFakeTimers()
    const h = harness()
    h.paneRefs.a.displayStatus = h.paneRefs.b.displayStatus = 'running'
    await h.restartAgentPanes('claude', { byUser: true })
    await vi.advanceTimersByTimeAsync(10 * 60_000)
    expect([...h.alive]).toEqual(['pty-1']) // no turn is stopped for it
    h.paneRefs.a.displayStatus = h.paneRefs.b.displayStatus = 'idle'
    await vi.advanceTimersByTimeAsync(5_000)
    together(h)
  })

  it('the second is tried again while the CLI it is to join has no terminal yet', async () => {
    vi.useFakeTimers()
    const h = harness()
    await h.rebuildCarrying('a', SWITCH, 'acct-b')
    h.paneRefs.a1.sessionId = ''
    h.panes.value = [...h.panes.value].reverse() // b's turn comes first
    await h.restartAgentPanes('claude', { byUser: true, skip: (id: string) => id !== 'b' })
    expect(h.paneRefs.b.status).toBe('exited')
    h.paneRefs.a1.sessionId = 'pty-a1'
    await vi.advanceTimersByTimeAsync(5_000)
    together(h)
  })

  it('one whose CLI the user ended is not opened by it', async () => {
    vi.useFakeTimers()
    const h = harness()
    h.paneRefs.b.sessionId = 'pty-2'
    h.paneRefs.b.status = h.paneRefs.b.displayStatus = 'exited'
    h.panes.value[1].pinnedSessionId = 'other'
    await h.restartAgentPanes('claude', { byUser: true })
    await vi.advanceTimersByTimeAsync(5 * 60_000)
    expect(h.paneRefs.b.status).toBe('exited')
    expect(h.panes.value.map((p: any) => p.id)).toEqual(['a1', 'b'])
  })

  it.each([
    ['the user', { byUser: true }, 1],
    ['the user, in the toolbar', { byUser: true, reopenReason: 'agent-rebuild', tellStopped: true }, 1],
    ['an agent', { suppressBusyToast: true, reopenReason: 'agent-rebuild' }, 0],
  ])('one of them is not rebuilt for %s, and it is said why', async (_who, opts, toasts) => {
    const h = harness()
    expect(await h.rebuildPaneViaResume('a', opts)).toBe('shared-terminal')
    expect([...h.alive]).toEqual(['pty-1'])
    expect(h.toast.mock.calls.map(([text]: [string]) => text))
      .toEqual(Array(toasts).fill('pane.terminal.rebuild-shared-terminal {"a":"A","b":"B"}'))
  })

  it('a change of account moves both, onto one new CLI', async () => {
    const h = harness()
    expect(await h.rebuildCarrying('a', SWITCH, 'acct-b')).toBeUndefined()
    expect(h.paneRefs.b.status).toBe('exited') // not running for good
    expect(await h.rebuildCarrying('b', SWITCH, 'acct-b')).toBeUndefined()
    expect(h.reaped).toEqual([])
    expect([...h.alive]).toEqual(['pty-a1'])
    expect(h.panes.value.map((p: any) => [p.profileId, h.paneRefs[p.id].status, h.paneRefs[p.id].sessionId]))
      .toEqual([['acct-b', 'running', 'pty-a1'], ['acct-b', 'running', 'pty-a1']])
  })

  it('what goes with a change of account goes into that one CLI once', async () => {
    const h = harness()
    await h.rebuildCarrying('a', SWITCH, 'acct-b')
    h.armPaneContinue('a1', 'go on')
    await h.rebuildCarrying('b', SWITCH, 'acct-b')
    h.armPaneContinue('b2', 'go on')
    expect(h.arm.mock.calls.map(([id]: [string]) => id)).toEqual(['a1'])
    expect(h.restoreSwitchCarry).toHaveBeenCalledTimes(1)
    expect(h.noteAutoOpened).toHaveBeenCalledTimes(1) // its resume menu is answered once
  })

  it('so does a rebuild of every pane', async () => {
    const h = harness()
    const opts = { suppressBusyToast: true, byUser: true, tellStopped: true, forceWhenRunning: true }
    expect(await h.rebuildPaneViaResume('a', opts)).toBeUndefined()
    expect(await h.rebuildPaneViaResume('b', opts)).toBeUndefined()
    expect(h.reaped).toEqual([])
    expect([...h.alive]).toEqual(['pty-a1'])
  })

  // The backend lists a terminal once, under the pane that started it.
  it('leaving a spent account moves the one listed, and the check after it brings the other', async () => {
    const h = harness()
    h.scope.quotaFailover = { commitStands: async () => true, paneAwaitsSwitch: () => false }
    expect(await h.rebuildPaneViaResume('a', { suppressBusyToast: true, automatic: true, forAccount: true, quotaRestart: true, quotaCommit: { transactionId: 't' } })).toBeUndefined()
    expect(h.paneRefs.b.status).toBe('exited')
    await h.runPaneRecoveryCheck({ reason: 'switch', agentKey: 'claude', deadBefore: new Set(), bulk: true })
    expect(h.reaped).toEqual([])
    expect([...h.alive]).toEqual(['pty-a1'])
    expect(h.panes.value.map((p: any) => [p.profileId, h.paneRefs[p.id].status, h.paneRefs[p.id].sessionId]))
      .toEqual([['acct-b', 'running', 'pty-a1'], ['acct-b', 'running', 'pty-a1']])
    expect(h.scope.reportUnrecoveredPanes).not.toHaveBeenCalled()
  })

  // The backend reports the CLI's tasks and turns to the pane that started it only.
  it('the one opened second waits for the work and the turn the other was told of', () => {
    const h = harness()
    expect([h.paneHasBackgroundTasks('b'), h.switchQuietTurn('b'), h.switchTurnOpen('b')]).toEqual([false, false, false])
    h.paneRefs.a.tasks = ['build']
    h.scope.paneTurnActiveAt.set('a', 5)
    expect([h.paneHasBackgroundTasks('b'), h.switchQuietTurn('b'), h.switchTurnOpen('b')]).toEqual([true, true, true])
  })

  it('moved first all the same, it tells the new CLI once what was stopped', async () => {
    const h = harness()
    h.paneRefs.a.tasks = ['build']
    h.scope.paneTurnActiveAt.set('a', 5)
    await h.rebuildCarrying('b', SWITCH, 'acct-b')
    expect(h.paneHasBackgroundTasks('a')).toBe(false) // nothing left to wait for
    await h.rebuildCarrying('a', SWITCH, 'acct-b')
    expect(h.reaped).toEqual([])
    expect(h.restoreSwitchCarry.mock.calls.map(([id, carry]: any[]) => [id, carry.background, carry.inTurn])).toEqual([['b1', ['build'], true]])
  })

  // The handler itself: it is no function of its own in App.vue.
  const reports = js && ts.transpileModule(source.slice(source.indexOf("  if (ev.detail === 'background:start' || ev.detail === 'background:end') {"),
    source.indexOf("  if (ev.event_type === 'turn_complete') {")), { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText

  it('work that was running when the second was opened holds neither once it is done', () => {
    const h = harness()
    for (const id of ['a', 'b']) h.paneRefs[id].tasks = ['build'] // b was handed the list as it joined
    // eslint-disable-next-line no-new-func -- App.vue cannot be mounted
    new Function('ev', 'paneRefs', 'panesOnCli', reports)({ pane_id: 'a', detail: 'background:end', text: 'build' }, h.paneRefs, h.panesOnCli)
    expect([h.paneHasBackgroundTasks('a'), h.paneHasBackgroundTasks('b')]).toEqual([false, false])
    expect(h.paneKeptForUser('a', true)).toBeNull()
  })

  it.each([['a', 'b'], ['b', 'a']])('what the user typed in %s goes along when %s is moved first, into the box both show, once', async (typedIn, first) => {
    const h = harness()
    h.paneRefs[typedIn].typed = h.scope.box.value = 'half a line'
    h.paneRefs[typedIn].lastUserKeyAt = Date.now() - 60_000
    await h.rebuildCarrying(first, SWITCH, 'acct-b')
    await h.rebuildCarrying(typedIn, SWITCH, 'acct-b')
    expect(h.reaped).toEqual([])
    expect(h.restoreSwitchCarry.mock.calls.map(([id, carry]: any[]) => [id, carry.draft])).toEqual([[`${first}1`, { text: 'half a line', exact: true }]])
  })

  it.each([['a', 'b'], ['b', 'a']])('what the user typed in %s goes along once when both are moved together by hand, %s first', async (typedIn, first) => {
    const h = harness()
    h.paneRefs[typedIn].typed = h.scope.box.value = 'half a line'
    h.paneRefs[typedIn].lastUserKeyAt = Date.now() - 60_000
    const move = { profileId: '', reopenReason: 'account-move', suppressBusyToast: true, switchCause: 'follow-all' }
    await h.rebuildTakingDraft(first, move)
    await h.rebuildTakingDraft(typedIn, move)
    expect(h.reaped).toEqual([])
    expect(h.panes.value.map((p: any) => h.paneRefs[p.id].sessionId)).toEqual([`pty-${first}1`, `pty-${first}1`])
    expect(h.restoreSwitchCarry.mock.calls.map(([id, carry]: any[]) => [id, carry.draft])).toEqual([[`${first}1`, { text: 'half a line', exact: true }]])
  })

  // Picking the account for each ends the first one's new CLI: the second takes the conversation over.
  it.each([
    ['a', 'b', 'half a line', ['b2']],
    ['b', 'a', 'half a line', ['a2']],
    ['a', 'b', 'another line', ['a1', 'b2']], // not the same text: neither is lost
  ])('fixed to an account one after the other, %s first, what was typed is kept once', async (first, second, later, owners) => {
    const h = harness()
    const drafts = h.scope.carriedDrafts = createCarriedDrafts()
    h.restoreSwitchCarry.mockImplementation((id: string, carry: any) => drafts.arm(id, carry.draft.text, 0))
    h.paneRefs.a.typed = h.paneRefs.b.typed = h.scope.box.value = 'half a line'
    h.paneRefs.a.lastUserKeyAt = h.paneRefs.b.lastUserKeyAt = 1
    const fix = { profileId: 'acct-b', reopenReason: 'account-pick', suppressBusyToast: true, switchCause: 'fix-children' }
    await h.rebuildTakingDraft(first, fix)
    h.paneRefs[second].typed = h.scope.box.value = later
    await h.rebuildTakingDraft(second, fix)
    expect(h.reaped).toEqual([`pty-${first}1`])
    const keep = vi.fn()
    drafts.tick(4 * 60_000, { typedIn: () => false, ready: () => false, put: () => false, keep })
    expect(keep.mock.calls.map(([id]) => id)).toEqual(owners)
  })

  it('neither is moved while the user is typing in one, and an automatic switch still moves them after that', () => {
    const h = harness()
    h.paneRefs.b.typed = h.scope.box.value = 'half a line'
    h.paneRefs.b.lastUserKeyAt = Date.now()
    expect([h.paneKeptForUser('a', true), h.paneKeptForUser('b', true)]).toEqual(['input-pending', 'input-pending'])
    h.paneRefs.b.lastUserKeyAt = Date.now() - 60_000
    expect([h.paneKeptForUser('a', true), h.paneKeptForUser('b', true)]).toEqual([null, null])
    // Sent from the other pane since: what this one remembers typing is no longer in the box.
    h.scope.box.value = ''
    expect([h.switchHoldsDraft('a'), h.switchHoldsDraft('b')]).toEqual([false, false])
  })

  it('a question the CLI asks in one is seen from the other', () => {
    const h = harness()
    h.paneRefs.a.displayStatus = 'awaiting'
    h.scope.paneLastActiveAt.set('a', 5)
    expect(h.switchQuestionOpen('b')).toBe(true)
  })

  it('a rebuild of every pane that starts with it tells the same, once', async () => {
    const h = harness()
    h.paneRefs.a.tasks = ['build']
    const all = { suppressBusyToast: true, byUser: true, tellStopped: true, forceWhenRunning: true }
    await h.rebuildPaneViaResume('b', all)
    await h.rebuildPaneViaResume('a', all)
    expect(h.arm.mock.calls.map(([id, text]: string[]) => [id, text])).toEqual([['b1', 'stopped: build']])
  })

  it('a rebuild of every pane but the busy ones leaves both when either is busy', async () => {
    const h = harness()
    h.paneRefs.a.displayStatus = 'running'
    for (const id of ['b', 'a']) expect(await h.rebuildPaneViaResume(id, { suppressBusyToast: true, byUser: true, tellStopped: true, forceWhenRunning: false })).toBe('busy')
    expect([...h.alive]).toEqual(['pty-1'])
  })

  it('reopened by the user over the one that runs it, that one reads ended', async () => {
    const h = harness()
    await h.rebuildCarrying('a', SWITCH, 'acct-b')
    expect(await h.rebuildPaneViaResume('b', { byUser: true })).toBeUndefined()
    expect(h.paneRefs.a1.status).toBe('exited')
    expect([...h.alive]).toEqual(['pty-b2'])
  })

  it('is left to a later check, and not ended, while the CLI it would join has no terminal yet', async () => {
    const h = harness()
    await h.rebuildCarrying('a', SWITCH, 'acct-b')
    h.paneRefs.a1.sessionId = ''
    expect(await h.rebuildCarrying('b', SWITCH, 'acct-b')).toBe('open-elsewhere')
    expect(h.reaped).toEqual([])
  })

  it('the one left without a CLI is not reopened over the other, and is once that has ended', async () => {
    const h = harness()
    await h.rebuildCarrying('a', SWITCH, 'acct-b')
    expect(await h.rebuildPaneViaResume('b', RESCUE)).toBe('open-elsewhere')
    expect(h.reaped).toEqual([])
    h.alive.clear()
    h.paneRefs.a1.status = 'exited'
    expect(await h.rebuildPaneViaResume('b', RESCUE)).toBeUndefined()
  })

  it('closing the one opened second leaves the CLI to the other, which then ends it', async () => {
    const h = harness()
    await h.onKill('b')
    expect(h.panes.value.map((p: any) => p.id)).toEqual(['a'])
    expect([...h.alive]).toEqual(['pty-1'])
    expect(h.paneRefs.a.status).toBe('running')
    await h.onKill('a')
    expect([...h.alive]).toEqual([])
  })

  it('closed with others, the one that started the CLI ends it, and the other reads ended', async () => {
    const h = harness()
    await h.onKill('a')
    expect([...h.alive]).toEqual([])
    expect(h.paneRefs.b.status).toBe('exited')
    expect(await h.rebuildPaneViaResume('b', { byUser: true })).toBeUndefined()
  })

  describe('closed among several', () => {
    const run = async (h: any, name: string, arg: unknown) => {
      vi.useFakeTimers()
      await h[name](arg)
      const reopened = h.scope.spawnPane.mock.calls.length // nothing before all are closed
      await vi.advanceTimersByTimeAsync(1_000)
      return reopened
    }
    /** a and b as above; c has a CLI of its own. */
    const three = () => {
      const h = harness()
      h.panes.value.push({ ...h.panes.value[0], id: 'c', customName: 'C', pinnedSessionId: 'other' })
      h.paneRefs.c = { ...h.paneRefs.a, sessionId: 'pty-c', kill: async () => { h.paneRefs.c.status = 'exited' } }
      return h
    }

    it.each([
      ['the selected ones', 'batchKill', ['a', 'c'], {}],
      ['one with its sub-panes', 'killWithDescendants', 'a', { c: 'a' }],
      ['the sub-panes of one', 'killDescendants', 'c', { a: 'c' }],
    ])('%s: the other pane on the CLI is back once they are, with the text typed in it', async (_what, name, arg, parents) => {
      const h = three()
      for (const p of h.panes.value) p.spawnedBy = (parents as Record<string, string>)[p.id]
      h.paneRefs.b.typed = h.scope.box.value = 'half a line'
      h.paneRefs.b.lastUserKeyAt = Date.now() - 60_000
      expect(await run(h, name, arg)).toBe(0)
      expect(h.scope.spawnPane).toHaveBeenCalledTimes(1)
      expect(h.paneRefs.b1.status).toBe('running')
      expect(h.panes.value.map((p: any) => p.id).sort()).toEqual(name === 'killDescendants' ? ['b1', 'c'] : ['b1'])
      expect(h.restoreSwitchCarry.mock.calls.map(([id, carry]: any[]) => [id, carry.draft])).toEqual([['b1', { text: 'half a line', exact: true }]])
      expect(h.toast.mock.calls.map(([text]: [string]) => text)).toEqual(['restore.twin-closed undefined'])
    })

    it.each([[['a', 'b']], [['b', 'a']]])('both panes on the CLI, %j: none is reopened', async (ids) => {
      const h = three()
      await run(h, 'batchKill', ids)
      expect(h.panes.value.map((p: any) => p.id)).toEqual(['c'])
      expect([...h.alive]).toEqual([])
      expect(h.scope.spawnPane).not.toHaveBeenCalled()
      expect(h.toast).not.toHaveBeenCalled()
    })

    it.each([[['a', 'c']], [['c', 'a']]])('two of three panes on the CLI, %j: the third is reopened once, with the text typed in any', async (ids) => {
      const h = three()
      h.panes.value[2].pinnedSessionId = 'sid'
      Object.assign(h.paneRefs.c, { sessionId: 'pty-1', reattached: true, letGo: () => { h.paneRefs.c.sessionId = '' } })
      const paste = 'one\ntwo\nthree\nfour'
      h.paneRefs.c.unsentPrompt = h.paneRefs.c.draftText = () => paste
      h.scope.box.value = '[Pasted text #1 +3 lines]'
      await run(h, 'batchKill', ids)
      expect(h.scope.spawnPane).toHaveBeenCalledTimes(1)
      expect(h.restoreSwitchCarry.mock.calls.map(([id, carry]: any[]) => [id, carry.draft])).toEqual([['b1', { text: paste, exact: true }]])
    })

    it.each([
      ['with only one of the two on a CLI', ['a', 'c'], ['b1']],
      ['with both', ['a', 'b', 'c'], []],
    ])('a group %s: every CLI in it ends, and only a pane outside it is reopened', async (_what, inGroup, stay) => {
      const h = three()
      for (const p of h.panes.value) p.runGroupId = inGroup.includes(p.id) ? 'g' : 'other'
      h.scope.panesInView = h.panes
      await run(h, 'closeRunGroup', 'g')
      expect(h.panes.value.map((p: any) => p.id)).toEqual(stay)
      expect(h.paneRefs.c).toBeUndefined()
      expect([...h.alive]).toEqual(stay.map((id) => `pty-${id}`))
    })

    it.each([
      ['the selected ones', false, (h: any) => run(h, 'batchKill', ['a'])],
      ['its group', true, (h: any) => run(h, 'closeRunGroup', 'g')],
      ['its agent, stopped', true, (h: any) => run(h, 'onStopAgentIdentity', 'who')],
    ])('at work, with %s closed: the pane reopened is told to carry on unless the user stopped the work (%s)', async (_what, stopped, close) => {
      const h = harness()
      h.panes.value[0].runGroupId = 'g'
      h.scope.panesInView = h.panes
      h.scope.notifyRestore.confirm = async () => true
      h.scope.agentConsole = { identities: { value: [{ id: 'who', name: 'W', paneId: 'a' }] }, remove: vi.fn() }
      h.paneRefs.b.typed = h.scope.box.value = 'half a line'
      h.paneRefs.b.lastUserKeyAt = Date.now() - 60_000
      h.paneRefs.a.tasks = ['build']
      h.scope.paneTurnActiveAt.set('a', 5)
      await close(h)
      expect(h.restoreSwitchCarry.mock.calls).toEqual([['b1', { draft: { text: 'half a line', exact: true }, question: false, background: ['build'], inTurn: !stopped }, null]])
    })

    it.each([
      ['closeRunGroup', 'g', []],
      ['closeRunGroup', 'g', ['build']],
      ['batchKill', ['a'], []],
    ])('%s: "carry on" still owed from an earlier restart goes only when the work was stopped, not its background tasks', async (close, arg, background) => {
      const h = harness()
      const owed = h.scope.paneContinues = createPaneContinueRegistry()
      Object.assign(h.scope, { withOwedCarry, panesInView: h.panes })
      h.panes.value[0].runGroupId = 'g'
      owed.arm('b', 'carry on', 1)
      owed.describe('b', false, { draft: null, question: false, background: background as string[], inTurn: true })
      await run(h, close as string, arg)
      const stopped = close === 'closeRunGroup'
      expect(owed.has('b')).toBe(!stopped)
      expect(h.restoreSwitchCarry.mock.calls.map((c: any[]) => c[1])).toEqual([{ draft: null, question: false, background, inTurn: !stopped }])
    })

    it('stopping the work of a CLI that goes on running leaves alone what the other pane on it is owed', async () => {
      const h = harness()
      const owed = h.scope.paneContinues = createPaneContinueRegistry()
      h.panes.value[1].runGroupId = 'g'
      h.scope.panesInView = h.panes
      owed.arm('a', 'carry on', 1)
      await run(h, 'closeRunGroup', 'g') // b only shows it: a, which started it, keeps it
      expect([...h.alive]).toEqual(['pty-1'])
      expect(owed.has('a')).toBe(true)
    })

    it.each([
      ['a', ['b1', 'c'], ['pty-b1']],
      ['c', ['a', 'b'], ['pty-1']],
    ])('the agent of %s stopped and removed: its CLI ends', async (paneId, stay, alive) => {
      const h = three()
      const ended = vi.spyOn(h.paneRefs[paneId], 'kill')
      const remove = vi.fn()
      h.scope.notifyRestore.confirm = async () => true
      h.scope.agentConsole = { identities: { value: [{ id: 'who', name: 'W', paneId }] }, remove }
      await run(h, 'onStopAgentIdentity', 'who')
      expect(ended).toHaveBeenCalledTimes(1)
      expect(h.panes.value.map((p: any) => p.id)).toEqual(stay)
      expect([...h.alive]).toEqual(alive)
      expect(remove).toHaveBeenCalledWith('who')
    })
  })

  describe('one closed on its own', () => {
    const said = (h: any) => h.toast.mock.calls.map(([text]: [string]) => text)
    const settled = async (h: any, close: string) => {
      vi.useFakeTimers()
      await h.closePane(close)
      await vi.advanceTimersByTimeAsync(1_000)
    }

    it.each([
      ['that started the CLI', [false, true], 'a', 'b1'],
      ['after a window reload', [true, true], 'b', 'a1'],
    ])('%s leaves the other on the same conversation, which is said once', async (_what, reattached, close, stays) => {
      const h = harness()
      ;[h.paneRefs.a.reattached, h.paneRefs.b.reattached] = reattached
      await settled(h, close)
      expect(h.panes.value.map((p: any) => [p.id, h.paneRefs[p.id].status])).toEqual([[stays, 'running']])
      expect([...h.alive]).toEqual([`pty-${stays}`])
      expect(said(h)).toEqual(['restore.twin-closed undefined'])
    })

    it('opened second, leaves the CLI as it is and says nothing', async () => {
      const h = harness()
      await settled(h, 'b')
      expect([...h.alive]).toEqual(['pty-1'])
      expect(h.scope.spawnPane).not.toHaveBeenCalled()
      expect(said(h)).toEqual([])
    })

    it.each(['a', 'b'])('takes along the text typed in %s and what was cut off', async (typedIn) => {
      const h = harness()
      h.paneRefs[typedIn].typed = h.scope.box.value = 'half a line'
      h.paneRefs[typedIn].lastUserKeyAt = Date.now() - 60_000
      h.paneRefs.a.tasks = ['build']
      h.scope.paneTurnActiveAt.set('a', 5)
      await settled(h, 'a')
      expect(h.restoreSwitchCarry.mock.calls).toEqual([['b1', { draft: { text: 'half a line', exact: true }, question: false, background: ['build'], inTurn: true }, null]])
    })

    // The box shows a long paste as a stand-in, so neither pane knows all of it.
    it.each([['a', 'b'], ['b', 'a']])('keeps what was typed in both: a paste in %s and a line in %s', async (pasted, typed) => {
      const h = harness()
      const paste = 'one\ntwo\nthree\nfour'
      h.paneRefs[pasted].typed = paste
      h.paneRefs[typed].typed = 'and this'
      h.scope.box.value = '[Pasted text #1 +3 lines]and this'
      h.paneRefs.a.lastUserKeyAt = h.paneRefs.b.lastUserKeyAt = Date.now() - 60_000
      await settled(h, 'a')
      const { draft } = h.restoreSwitchCarry.mock.calls[0][1]
      expect(draft.exact).toBe(false)
      expect(draft.text).toContain(paste)
      expect(draft.text).toContain('and this')
    })

    it('is tried once: not back, it stays closed, keeps the text and nothing is said', async () => {
      const h = harness()
      h.scope.keepCarriedDraft = vi.fn()
      h.scope.spawnPane = vi.fn(async () => null)
      h.paneRefs.b.typed = h.scope.box.value = 'half a line'
      h.paneRefs.b.lastUserKeyAt = Date.now() - 60_000
      await settled(h, 'a')
      await vi.advanceTimersByTimeAsync(10 * 60_000)
      expect(h.scope.spawnPane).toHaveBeenCalledTimes(1)
      expect(h.panes.value.map((p: any) => p.id)).toEqual(['b']) // still there, without a CLI
      expect([...h.alive]).toEqual([])
      expect(h.scope.keepCarriedDraft.mock.calls).toEqual([['b', 'half a line']])
      expect(said(h)).toEqual([])
    })

    it('and the other right after: neither comes back', async () => {
      const h = harness()
      vi.useFakeTimers()
      await Promise.all([h.closePane('a'), h.closePane('b')])
      await vi.advanceTimersByTimeAsync(1_000)
      expect(h.panes.value).toEqual([])
      expect([...h.alive]).toEqual([])
    })

    // Its CLI's end and its record's are answers of the backend, and take a while.
    it.each(['manual_pane.unspawn', 'terminal.kill'])('and the other while it is being reopened: neither comes back (slow: %s)', async (slow) => {
      const h = harness()
      vi.useFakeTimers()
      const later = () => new Promise<null>((done) => setTimeout(() => done(null), 500))
      if (slow === 'terminal.kill') h.paneRefs.b.kill = async () => { await later(); h.alive.clear() }
      else h.scope.sendQuiet = vi.fn((type: string) => (type === slow ? later() : Promise.resolve(null)))
      // The reopening has got past its own checks when the other is closed.
      const probe = h.scope.canResumeSession
      h.scope.canResumeSession = async () => { await later(); return probe() }
      const first = h.closePane('a')
      await vi.advanceTimersByTimeAsync(900)
      const second = h.closePane('b')
      await vi.advanceTimersByTimeAsync(5_000)
      await Promise.all([first, second])
      expect(h.scope.spawnPane).not.toHaveBeenCalled()
      expect(h.panes.value).toEqual([])
      expect(said(h)).toEqual([])
    })

    it('is not said when the CLI did not start', async () => {
      const h = harness()
      const spawn = h.scope.spawnPane
      h.scope.spawnPane = vi.fn(async (opts: any) => { const id = await spawn(opts); h.paneRefs[id].status = 'error'; return id })
      await settled(h, 'a')
      expect(said(h)).toEqual([])
    })

    it('with two more on that CLI, brings both back onto one', async () => {
      const h = harness()
      h.panes.value = [...h.panes.value, { ...h.panes.value[1], id: 'c', customName: 'C' }]
      h.paneRefs.c = { ...h.paneRefs.b }
      h.paneRefs.c.endedByTwin = () => { h.paneRefs.c.status = 'exited' }
      await settled(h, 'a')
      expect(h.reaped).toEqual([])
      expect(h.panes.value.map((p: any) => h.paneRefs[p.id].sessionId)).toEqual(['pty-b1', 'pty-b1'])
      expect(said(h)).toEqual(['restore.twin-closed undefined'])
    })
  })

  it('neither is put away for being idle while the other shows its CLI', () => {
    const h = harness()
    h.scope.paneRebuilding = h.scope.paneSwitchUnfinished = () => false
    expect([h.reclaimCandidate(h.panes.value[0], true).rebuilding, h.reclaimCandidate(h.panes.value[0]).rebuilding]).toEqual([true, false])
    h.paneRefs.b.status = 'exited'
    expect(h.reclaimCandidate(h.panes.value[0], true).rebuilding).toBe(false)
  })
})
