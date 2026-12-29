// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { reopenOnKey } from '../../composables/useApiKeyTakeover'
import { paneParkedOnLimitMenu, screenShowsLimitMenu } from '../../lib/claudeLimitMenu'
import { VENDORS_WITHOUT_TURN_END, consumedDeliveryInFlight, quietTurnInFlight } from '../../lib/agentMessaging'
import { loginPaneRestartable } from '../../lib/loginPaneLifecycle'
import { injectionChunks } from '../../platform/terminal/lib/cliContext'
import { createRevivalHolds, spawnOrHandBack } from '../../lib/paneRevival'
import { asksQuestionMenu, screenShowsPaidMenu } from '../../lib/paneAnswerKeys'
import { paneBusyForRebuild } from '../../platform/plugin-shell/lib/resume-command'

// The real reopen of App.vue's API key takeover, with the readiness and the
// rebuild it asks for. Only the terminal, the messages and the spawn are made up.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const names = ['terminalTwins', 'panesOnCli', 'paneBackgroundTaskIds', 'paneOnPaidLimitMenu', 'paneOnLimitMenu', 'paneBoxKnownEmpty', 'quotaPaneReadiness', 'judgeQuotaPaneReadiness', 'rebuildPaneViaResume', 'pastePaneContext', 'quotaRestartHeld', 'quotaPaneHold', 'paneInTurn', 'switchQuietTurn', 'paneQuietTurnInFlight']
const functions = ast.statements.filter((node) => ts.isFunctionDeclaration(node) && names.includes(node.name?.text ?? ''))
const takeover = ast.statements.find((node) => ts.isExpressionStatement(node) && node.getText(ast).startsWith('useApiKeyTakeover(backend, {'))!
const js = ts.transpileModule([...functions, takeover].map((node) => node.getText(ast)).join('\n') + '\nexposed.paste = pastePaneContext', {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
}).outputText

const LIMIT_MENU = [
  "  ⎿  You've hit your weekly limit · resets Dec 5 at 9pm (Asia/Taipei)",
  ' What do you want to do?',
  ' ❯ 1. Stop and wait for limit to reset',
  '   2. Wait here, then continue automatically at Dec 5 at 9pm',
  '   3. Switch to usage credits',
  ' Enter to confirm · Esc to cancel',
].join('\n')
const PERMISSION = [
  ' Do you want to make this edit to app.ts?',
  ' ❯ 1. Yes',
  '   2. No, and tell Claude what to do differently (esc)',
].join('\n')
const QUESTION = [
  ' Which one should I use?',
  ' ❯ 1. The first',
  '   2. The second',
  ' Enter to select · Esc to cancel',
].join('\n')
const WORKING = '✻ Working… (12s · esc to interrupt)'

function harness(at: { screen: string; status: string; hold: string | null; empty?: boolean; heardFrom?: boolean }) {
  const now = { ...at }
  const panes = ref<any[]>([{
    id: 'old', realized: true, agentKey: 'claude', agentLabel: 'Claude', workspacePath: '/ws', origin: 'manual',
    pinnedSessionId: 'sid-old', sessionOnDisk: at.heardFrom ?? true, profileId: '', usageLimitAt: Date.now(),
  }])
  const send = vi.fn()
  let reopen: ((paneId: string, profileId: string, ...offLimitMenu: boolean[]) => Promise<unknown>) | undefined
  const exposed = {} as { paste: (paneId: string, text: string) => Promise<void> }
  const scope = {
    exposed,
    injectionChunks,
    paneBoxFilledAt: new Map<string, number>(),
    panes,
    paneRefs: { old: {
      get displayStatus() { return now.status },
      hasDraft: false,
      sessionId: 'pty-old',
      inputKnownEmpty: (filledAt: number) => (now.empty ?? true) && filledAt === 0,
      readScreenTail: () => now.screen,
      serializeScrollback: vi.fn(async () => 'history'),
      send,
    } },
    backend: { on: vi.fn(), send },
    useApiKeyTakeover: (_backend: unknown, deps: any) => { reopen = deps.reopen },
    reopenOnKey,
    paneParkedOnLimitMenu,
    paneBusyForRebuild,
    paneKeptForUser: () => null,
    switchHoldsDraft: () => false,
    userDialogShown: () => false,
    noteAccountSwitchStart: vi.fn(),
    screenShowsLimitMenu,
    screenShowsPaidMenu,
    asksQuestionMenu,
    paneVisibleScreen: () => now.screen,
    switchedOnPaidMenu: new Set<string>(),
    VENDORS_WITHOUT_TURN_END, consumedDeliveryInFlight, quietTurnInFlight,
    paneIsDead: () => false,
    paneTurnActiveAt: new Map<string, number>(),
    paneTurnCompleteAt: new Map<string, number>(),
    paneTurnInterruptedAt: new Map<string, number>(),
    paneLastActiveAt: new Map<string, number>(),
    paneConsumedDelivery: new Map(),
    paneLoggedTurnEndAt: new Map<string, number>(),
    quotaFailover: { paneHeldBack: () => false },
    newerLeftBehind: async () => false,
    paneStays: () => true, paneAlive: () => true,
    paneCliEnded: () => false,
    AWAITING_SCREEN_LINES: 25,
    paneInjectedAt: new Map<string, number>(),
    failoverInterruptedPanes: new Map<string, string>(),
    checkUsageLimitOnce: vi.fn(),
    messagingHoldKey: () => now.hold,
    acp: { owns: () => false },
    loginPaneRestartable,
    rebuildPaneClean: vi.fn(async () => {}),
    notifyRestore: { toast: vi.fn(), confirm: vi.fn() },
    i18n: { global: { t: (key: string) => key } },
    paneResumeSessionId: (p: any) => p.pinnedSessionId ?? '',
    acquirePaneRebuildLock: () => () => {},
    rebuildingPanes: new Set<string>(),
    cancelStalePendingCreate: async () => {},
    pipelineLog: vi.fn(),
    canResumeSession: vi.fn(async (): Promise<boolean | null> => true),
    agentSpecs: [],
    skipFlagFor: () => '',
    buildResumeCommand: (_agent: string, sid: string) => `claude --resume ${sid}`,
    stagesApi: { stages: ref([]) },
    isPaneMuted: () => false,
    isPaneFavorite: () => false,
    accountFollow: { has: () => true, remove: vi.fn(), add: vi.fn() },
    messaging: { handOverQueue: vi.fn(), unregisterPane: vi.fn(), parkWhileEnding: (_id: string, _hold: string, end: () => Promise<void>) => end() },
    revivalHolds: createRevivalHolds(),
    spawnOrHandBack,
    onKill: vi.fn(async () => {}),
    spawnPane: vi.fn(async (_opts: any) => {
      panes.value.push({ id: 'new', pinnedSessionId: 'sid-old', profileId: 'key' })
      return 'new'
    }),
    accountSpawnPin: (profileId: string) => profileId,
    FOLLOW_SWITCH_AGENT: 'claude',
    noteAccountPicked: vi.fn(),
    followDirSignedIn: () => true,
    rekeyLineage: vi.fn(),
    tellReopenedOnKey: vi.fn(),
    noteAutoOpened: vi.fn(),
    setPaneMuted: vi.fn(),
    setPaneFavorite: vi.fn(),
    persistPaneFavorite: vi.fn(),
    sendQuiet: vi.fn(async () => null),
    persistPaneMuted: vi.fn(),
    paneOrderSwaps: { begin: vi.fn(), end: () => null, cancel: vi.fn() },
    persistPaneOrder: vi.fn(),
  }
  new Function(...Object.keys(scope), js)(...Object.values(scope))
  return { now, scope, send, reopen: (profileId = 'key', ...offLimitMenu: boolean[]) => reopen!('old', profileId, ...offLimitMenu) }
}

describe('the API key takeover and what a pane shows', () => {
  it('moves a pane parked on the limit menu with its conversation, and answers no menu', async () => {
    const { scope, send, reopen } = harness({ screen: LIMIT_MENU, status: 'running', hold: 'mid-turn' })
    expect(await reopen()).toBeUndefined()
    expect(scope.spawnPane).toHaveBeenCalledWith(expect.objectContaining({
      commandOverride: 'claude --resume sid-old', resumeSessionId: 'sid-old', profileId: 'key',
    }))
    expect(scope.panes.value.find((p) => p.id === 'new').resumeContinueAvailable).toBe(true)
    expect(send).not.toHaveBeenCalled()
  })

  it.each([
    ['a permission prompt', { screen: PERMISSION, status: 'awaiting', hold: 'not-ready' }],
    ['a question', { screen: QUESTION, status: 'awaiting', hold: null }],
    ['work under way', { screen: WORKING, status: 'running', hold: 'mid-turn' }],
    ['an input box that may hold text', { screen: LIMIT_MENU, status: 'running', hold: 'mid-turn', empty: false }],
    ["another pane's message left in its box", { screen: LIMIT_MENU, status: 'running', hold: 'composer' }],
  ])('leaves a pane with %s though its limit badge is lit', async (_what, at) => {
    const { scope, reopen } = harness(at)
    expect(await reopen()).toBeTruthy()
    expect(scope.onKill).not.toHaveBeenCalled()
    expect(scope.spawnPane).not.toHaveBeenCalled()
  })

  it('leaves a pane the user just dropped a plan, a pane or a mention into', async () => {
    const { scope, reopen } = harness({ screen: LIMIT_MENU, status: 'running', hold: 'mid-turn' })
    await scope.exposed.paste('old', 'see docs/plan.html')
    expect(await reopen()).toBeTruthy()
    expect(scope.onKill).not.toHaveBeenCalled()
    expect(scope.spawnPane).not.toHaveBeenCalled()
  })

  it('lets a fixed pane that joins the active account follow it, and only once it was reopened', async () => {
    const { scope, reopen } = harness({ screen: LIMIT_MENU, status: 'running', hold: 'mid-turn' })
    const following = new Set<string>()
    Object.assign(scope.accountFollow, {
      has: (id: string) => following.has(id),
      add: (id: string) => following.add(id),
      remove: (id: string) => following.delete(id),
    })
    scope.canResumeSession.mockResolvedValueOnce(false)
    expect(await reopen('')).toBe('not-resumable')
    expect([...following]).toEqual([])

    expect(await reopen('')).toBeUndefined()
    expect(following.size).toBeGreaterThan(0)
  })

  // As in 0.2.59, until the user decides (KEY_USED_PAST_0259).
  it.each([['running', 'mid-turn'], ['awaiting', 'not-ready']])(
    'leaves a pane parked on the limit menu when the backend says so (%s)', async (status, hold) => {
      const { scope, send, reopen } = harness({ screen: LIMIT_MENU, status, hold })
      expect(await reopen('key', false)).toBeTruthy()
      expect(scope.onKill).not.toHaveBeenCalled()
      expect(scope.spawnPane).not.toHaveBeenCalled()
      expect(send).not.toHaveBeenCalled()
    })

  it('leaves a pane that went to work while its history was read', async () => {
    const { now, scope, reopen } = harness({ screen: LIMIT_MENU, status: 'running', hold: 'mid-turn' })
    scope.paneRefs.old.serializeScrollback.mockImplementationOnce(async () => {
      now.screen = WORKING
      return 'history'
    })
    expect(await reopen()).toBe('busy')
    expect(scope.onKill).not.toHaveBeenCalled()
  })

  it('waits for a turn that prints nothing, also one begun while its history was read', async () => {
    const idle = { screen: '', status: 'idle', hold: null }
    const quiet = harness(idle)
    quiet.scope.paneTurnActiveAt.set('old', Date.now() - 5 * 60_000)
    expect(await quiet.reopen()).toBe('busy')
    quiet.scope.paneTurnCompleteAt.set('old', Date.now())
    expect(await quiet.reopen()).toBeUndefined()

    const begun = harness(idle)
    begun.scope.paneRefs.old.serializeScrollback.mockImplementationOnce(async () => {
      begun.scope.paneTurnActiveAt.set('old', Date.now())
      return 'history'
    })
    expect(await begun.reopen()).toBe('busy')
    expect(begun.scope.onKill).not.toHaveBeenCalled()
  })

  it('does not wait for a turn the limit ended without a word', async () => {
    const { scope, reopen } = harness({ screen: '', status: 'idle', hold: null })
    scope.paneTurnActiveAt.set('old', Date.now() - 5 * 60_000)
    scope.panes.value[0].usageLimitSeenAt = Date.now() - 4 * 60_000
    expect(await reopen()).toBeUndefined()
  })

  it.each([
    ['', true],
    [', even when the CLI never reported the turn', false],
  ])('keeps a first instruction whose conversation is not saved yet, and moves the pane once it is%s', async (_what, heardFrom) => {
    const { scope, reopen } = harness({ screen: LIMIT_MENU, status: 'running', hold: 'mid-turn', heardFrom })
    scope.canResumeSession.mockResolvedValueOnce(false)
    expect(await reopen()).toBe('not-resumable')
    expect(scope.onKill).not.toHaveBeenCalled()
    expect(scope.spawnPane).not.toHaveBeenCalled()

    expect(await reopen()).toBeUndefined()
    expect(scope.spawnPane).toHaveBeenCalledWith(expect.objectContaining({ isResume: true, resumeSessionId: 'sid-old' }))
  })
})
