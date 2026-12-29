import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { VENDORS_WITHOUT_TURN_END, activityShowsTurn, consumedDeliveryInFlight, quietTurnInFlight } from '../../lib/agentMessaging'
import {
  COLD_RESTORE_STARTING_LIMIT, INTERRUPTED_RESUME_LIMIT, interruptedRestoreTargetIds, normalizeResumeInterruptedOnLaunch, opensOnlyOnRequest, pendingRestorePaneIds,
  restoreScopeTargetIds, runWithConcurrency, turnStateToPersist, wasInterruptedAtLaunch, wasLiveAtLastLaunch,
} from '../../lib/resumeBehavior'
import { renderInterruptedChildrenNotice } from '../../lib/agentMessaging'
import { sessionHeldElsewhere, WakeClaims } from '../../lib/paneOpenAnswer'
import { shouldAttemptResume } from '../../lib/sessionHeal'
import { AGENT_SPECS, RESTORE_PIN_AGENTS } from '../../platform/plugin-shell/agents'
import { buildResumeCommand, normalizeResumeSessionId, shouldPreserveMissingSessionOnRestore, shouldWarnMissingResume } from '../../platform/plugin-shell/lib/resume-command'

// A pane cleared with /clear and left alone was recorded as working: the
// command's own record moves the pane's last activity past its last turn end,
// and no turn follows to end it. The launch after an update then told that pane
// to go on with its work. The real App functions run here.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const NAMES = ['persistPaneTurnState', 'paneQuietTurnInFlight', 'noteTurnActivity', 'paneClearedUnused', 'resumeAfterUpdate', 'continueAfterUpdate', 'performRealizeRestoredPane', 'looksLikeResumeCommand',
  // A launch that follows no update.
  'advanceRestoreSession', 'restoreSessionScopeTargets', 'interruptedLaunchTargets', 'interruptedChildren', 'openSwitchLaunchTargets',
  'restoreOpensOnlyOnRequest', 'realizeRestoredPaneSettled', 'settleTwinsLeftClosed', 'placeholderTwin', 'resumeLeftBehindInBackground',
  'notifyInterruptedOutcome', 'notifyInterruptedParents', 'paneRunningByName']

const START = 1_800_000_000_000
const SECOND = 1000

function harness() {
  const written: string[] = []
  const sent: string[] = []
  const told: string[] = []
  const pane: Record<string, unknown> = { id: 'p', agentKey: 'claude', realized: true, workspacePath: '/w', pinnedSessionId: 'first' }
  const paneLastActiveAt = new Map<string, number>()
  const paneTurnCompleteAt = new Map<string, number>()
  const panes = { value: [pane] }
  const scope: Record<string, unknown> = {
    panes,
    isLocalWorkspace: () => true,
    paneTurnStatePersisted: new Map(),
    paneLastActiveAt,
    paneTurnCompleteAt,
    paneTurnActiveAt: new Map(),
    paneTurnInterruptedAt: new Map(),
    paneConsumedDelivery: new Map(),
    paneLoggedTurnEndAt: new Map(),
    diagLog: () => {},
    terminalPort: {},
    backend: { send: async (_type: string, p: { last_turn_state: string }) => { written.push(p.last_turn_state) } },
    VENDORS_WITHOUT_TURN_END, activityShowsTurn, consumedDeliveryInFlight, quietTurnInFlight, turnStateToPersist,
    // What the notice of a new conversation also touches.
    normalizeResumeSessionId,
    migrateTerminalPtyKey: () => {},
    noteCopyMoved: () => {},
    noteConversation: () => {},
    syncViews: () => {},
    spawnHistory: { value: [] },
    pipelineLog: () => {},
    persistPaneSession: async () => {},
    // The launch after the update: the pane comes back at once and takes input.
    updateRestartSlots: { acquire: async () => () => {} },
    updateRestartPriority: () => 0,
    scheduledRestoreIds: new Set(),
    realizedPaneIds: new Map(),
    realizeRestoredPane: (id: string, batch: boolean, opts: object) => app.performRealizeRestoredPane(id, batch, opts),
    // Its conversation has a transcript; the CLI itself is not started here.
    canResumeSession: async () => true,
    spawnRestoredPane: async ({ replacePaneId: id }: { replacePaneId: string }) => {
      panes.value = panes.value.map((p) => p.id === id ? { id: `${id}2`, agentKey: 'claude', realized: true, messagingName: p.messagingName } : p)
      return { paneId: `${id}2` }
    },
    sessionHeldElsewhere, wakeClaims: new WakeClaims(), shouldAttemptResume, buildResumeCommand,
    shouldPreserveMissingSessionOnRestore, shouldWarnMissingResume, RESTORE_PIN_AGENTS,
    sessionHolders: () => [],
    conversationRunner: () => undefined, // no other pane is on its conversation
    newerLeftBehind: async () => {},
    workspaceRestoreSession: () => ({}),
    restoreSessionDecision: async () => 'resume',
    deferredPaneStillCurrent: () => true,
    skipFlagFor: () => '',
    savedHistoryFile: async () => '',
    releaseSpentPinOnRestore: () => false,
    restoreSpawnPin: async () => undefined,
    restorePinGate: () => ({}),
    followDirSignedIn: () => false,
    accountFollow: { has: () => false },
    paneOrderSwaps: { begin: () => {}, end: () => null, cancel: () => {} },
    minimizedPanes: { value: new Set() },
    persistPaneMinimized: () => {},
    isPaneMuted: () => false, setPaneMuted: () => {}, persistPaneMuted: () => {},
    isPaneFavorite: () => false, setPaneFavorite: () => {}, persistPaneFavorite: () => {},
    onPaneFirstOutput: () => {},
    window: { setTimeout: () => 0 },
    waitForPanePrepSettled: async () => {},
    updateRestartSettleOf: () => 'up',
    waitUntil: async (check: () => boolean) => check(),
    UPDATE_RESTART_RETRY_WAIT_MS: 1, UPDATE_RESTART_SLOT_HOLD_MS: 1, UPDATE_RESTART_SETTLE_WAIT_MS: 1, UPDATE_RESTART_CONTINUE_WAIT_MS: 1,
    paneRefs: {},
    agentSpecs: AGENT_SPECS,
    updateRestartOutcome: () => ({ resumed: ['p'], failed: [] }),
    sendQuiet: async () => {},
    shellLayout: { value: { chrome: { statusbar: false } } },
    notifyRestore: { toast: () => {} },
    i18n: { global: { t: (key: string) => key } },
    messagingHoldKey: () => null,
    userDialogShown: () => false,
    acquireInjectionSlot: async () => {},
    releaseInjectionSlot: () => {},
    injectUnlessDialog: async (_id: string, text: string) => { sent.push(text); return true },
    // A launch that follows no update: one pane is on screen and picked, 'p' is not.
    updateRestartLaunchPromise: Promise.resolve(false),
    restoreSessions: new Map([['/w', { workspacePath: '/w', scope: 'single' }]]),
    coldRestoredThisPage: new Set(), spawnedFreshThisPage: new Set(),
    settingsReady: async () => {},
    settingsGet: (_key: string, fallback: unknown) => fallback,
    CURRENT_LAUNCH_ID_SETTING_KEY: '', PREVIOUS_LAUNCH_ID_SETTING_KEY: '', RESUME_INTERRUPTED_ON_LAUNCH_SETTING_KEY: '',
    noteColdRestore: () => false,
    normWs: (path: string) => path,
    currentWorkspace: { value: '/w' }, focusPaneId: { value: 'other' },
    tabVisiblePanes: { value: [{ id: 'other' }, { id: 'p' }] }, gridPagePanes: { value: [{ id: 'other' }] },
    interruptedRestoreTargetIds, normalizeResumeInterruptedOnLaunch, opensOnlyOnRequest, pendingRestorePaneIds,
    restoreScopeTargetIds, runWithConcurrency, wasLiveAtLastLaunch, renderInterruptedChildrenNotice,
    INTERRUPTED_RESUME_LIMIT, COLD_RESTORE_STARTING_LIMIT,
    startingSlots: { acquire: async () => () => {} },
    storedCommandLookup: { beginWave: () => ({ end: () => {} }) },
    revivalHolds: { hold: () => ({ release: () => {} }) },
    restoringPanePromises: new Map(),
    reconnectedCount: { value: 0 },
    paneEndedOrFailed: () => false,
    explicitRestoreDecision: () => 'resume',
    offerNewerAfterReopen: async () => {},
    NOTICE_SENDER: 'Navide',
    messaging: { sendMessage: (_from: string, to: string) => { told.push(to) } },
  }
  const picked = ast.statements.filter((n): n is ts.FunctionDeclaration => ts.isFunctionDeclaration(n) && NAMES.includes(n.name?.text ?? ''))
  const names = picked.map((n) => n.name!.text)
  const detected = ast.statements.find((n) => n.getText(ast).startsWith("backend.on('session.detected'")) as ts.ExpressionStatement
  const onDetected = (detected.expression as ts.CallExpression).arguments[1]
  const js = ts.transpileModule([...picked.map((n) => n.getText(ast)), `const onDetected = ${onDetected.getText(ast)}`].join('\n'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  const app = new Function(...Object.keys(scope), `${js}\nreturn { ${names.join(',')}, onDetected }`)(...Object.values(scope)) as {
    persistPaneTurnState: (id: string, status: string) => void
    noteTurnActivity: (id: string, ev: { detail?: string; text?: string }) => void
    performRealizeRestoredPane: (id: string, batch: boolean, opts: object) => Promise<string>
    advanceRestoreSession: (trigger: string, batch: object) => Promise<void>
    onDetected: (ev: { pane_id: string; session_id: string; started_over?: boolean }) => void
    resumeAfterUpdate: (workspace: string, rows: Map<string, unknown>, ids: string[], onScreen: boolean) => Promise<void>
  }
  return {
    /** An agent_active event, stamped the way the App's handler does. */
    active(detail: string, text = ''): void {
      paneLastActiveAt.set('p', Date.now())
      app.noteTurnActivity('p', { detail, text })
    },
    /** Claude's own word that /clear moved it to a new conversation. */
    told: (): void => app.onDetected({ pane_id: 'p', session_id: 'second', started_over: true }),
    /** A window reload: only the backend's last activity comes back. */
    reloaded(): void {
      delete pane.startedOver
      delete pane.startedOverAt
      paneTurnCompleteAt.delete('p')
    },
    ended: (): void => { paneTurnCompleteAt.set('p', Date.now()) },
    badge: (status: string): void => app.persistPaneTurnState('p', status),
    /** The App goes down for an update now and comes up again. `button`: the
     *  pane offers Continue (TerminalPane.continueButton.test.ts draws it). */
    async updated(): Promise<{ interrupted: boolean; sent: string[]; button: boolean }> {
      const saved = { pane_id: 'p', agent: 'claude', session_id: pane.pinnedSessionId, last_turn_state: written[written.length - 1] }
      const interrupted = wasInterruptedAtLaunch(saved)
      const batch = { workspacePath: '/w', usedFreshSessionIds: new Set() }
      panes.value = [{ id: 'p', agentKey: 'claude', realized: false, interruptedAtLaunch: interrupted || undefined, deferredRestore: { saved, workspacePath: '/w', batch } }]
      await app.resumeAfterUpdate('/w', new Map([['p', { name: 'p', manual: false, interrupted }]]), ['p'], true)
      await vi.advanceTimersByTimeAsync(0)
      return { interrupted, sent, button: panes.value[0].resumeContinueAvailable === true }
    },
    /** The App is closed now and opened again, no update in between. 'p' was
     *  dispatched by the other pane, the one the restore scope picks. */
    async relaunched(): Promise<{ marked: boolean; openedByItself: boolean; parentTold: boolean; button: boolean }> {
      const batch = { workspacePath: '/w', usedFreshSessionIds: new Set() }
      const placeholder = (id: string, session_id: unknown, last_turn_state: string): Record<string, unknown> => {
        const saved = { pane_id: id, agent: 'claude', session_id, last_turn_state }
        return {
          id, agentKey: 'claude', realized: false, workspacePath: '/w', messagingName: id,
          interruptedAtLaunch: wasInterruptedAtLaunch(saved) || undefined, deferredRestore: { saved, workspacePath: '/w', batch },
        }
      }
      panes.value = [placeholder('other', 'others', 'idle'), { ...placeholder('p', pane.pinnedSessionId, written[written.length - 1]), spawnedBy: 'other' }]
      const marked = panes.value[1].interruptedAtLaunch === true
      await app.advanceRestoreSession('cold', batch)
      expect(panes.value[0]).toMatchObject({ id: 'other2', realized: true }) // the scope's own pick came up
      const openedByItself = panes.value[1].realized === true
      if (!openedByItself) await app.performRealizeRestoredPane('p', false, { explicit: true }) // the user opens it
      return { marked, openedByItself, parentTold: told.length > 0, button: panes.value[1].resumeContinueAvailable === true }
    },
  }
}

describe('the next launch', () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(START) })
  afterEach(() => { vi.useRealTimers() })

  /** A turn that ran and ended, then five quiet seconds. */
  function afterATurn() {
    const h = harness()
    h.active('user', 'remember this word')
    h.badge('running')
    vi.advanceTimersByTime(6 * SECOND)
    h.ended()
    h.badge('idle')
    vi.advanceTimersByTime(5 * SECOND)
    return h
  }

  /** /clear, heard of the usual way, and the badge back at idle. */
  function cleared(order: 'notice first' | 'record first' | 'no notice' = 'notice first') {
    const h = afterATurn()
    if (order === 'notice first') h.told()
    h.active('user') // the command's record: a user record without words
    if (order === 'record first') h.told()
    h.badge('running')
    vi.advanceTimersByTime(11 * SECOND)
    h.badge('idle')
    return h
  }
  const CONTINUED = { interrupted: true, sent: ['update-restart.continue'], button: false }
  const LEFT_TO_THE_USER = { interrupted: false, sent: [], button: true }

  it.each(['notice first', 'record first'] as const)('sends nothing to a pane left alone after /clear, %s', async (order) => {
    expect(await cleared(order).updated()).toEqual(LEFT_TO_THE_USER)
  })

  it('tells a pane whose turn went quiet to go on, after a /clear too', async () => {
    const h = cleared()
    h.active('user', 'run the long job')
    h.badge('running')
    vi.advanceTimersByTime(60 * SECOND)
    h.badge('idle')
    expect(await h.updated()).toEqual(CONTINUED)
  })

  // First turns the agent works on whose record has no words, like /clear's
  // (test_quota_idle_pane_read_as_busy.py has the records).
  const WORDLESS = {
    'a finished background task woke it': [['background:end', 'task-1'], ['user', '']],
    'a skill was called': [['user', '']],
    'a picture alone was pasted': [['user', '']],
  }
  const wordless = Object.keys(WORDLESS) as (keyof typeof WORDLESS)[]
  function begun(h: ReturnType<typeof harness>, how: keyof typeof WORDLESS, answered = false) {
    for (const [detail, text] of WORDLESS[how]) h.active(detail, text)
    h.badge('running')
    if (answered) h.active('assistant')
    vi.advanceTimersByTime(11 * SECOND)
    h.badge('idle')
    return h
  }

  it.each(wordless)('tells a pane to go on, with no answer yet, when %s', async (how) => {
    expect(await begun(afterATurn(), how).updated()).toEqual(CONTINUED)
  })

  it('tells it so in a cleared conversation once a turn has run there', async () => {
    const h = cleared()
    h.active('user', 'start the job')
    vi.advanceTimersByTime(6 * SECOND)
    h.ended()
    vi.advanceTimersByTime(5 * SECOND)
    expect(await begun(h, 'a finished background task woke it').updated()).toEqual(CONTINUED)
  })

  it('tells it so as the first thing in a cleared conversation, once answered', async () => {
    expect(await begun(cleared(), 'a finished background task woke it', true).updated()).toEqual(CONTINUED)
  })

  // Known gap: until its first answer, a first turn without words (a skill, a
  // picture alone, a finished task) looks the same as the record /clear leaves.
  // Nothing is sent then; the pane is reopened with its Continue button.
  it.each(wordless)('known gap: leaves it to the Continue button when, first thing after /clear, %s', async (how) => {
    expect(await begun(cleared(), how).updated()).toEqual(LEFT_TO_THE_USER)
  })

  // Not knowing of the /clear, it does what it did before: once too many, never one too few.
  it('still tells a pane to go on when the notice of /clear never came', async () => {
    expect(await cleared('no notice').updated()).toEqual(CONTINUED)
  })

  it('still tells it so when the window was reloaded since', async () => {
    const h = cleared()
    h.reloaded()
    h.badge('idle')
    expect(await h.updated()).toEqual(CONTINUED)
  })

  it('tells a pane in the middle of a turn to go on', async () => {
    const h = afterATurn()
    h.active('user', 'run the long job')
    h.badge('running')
    expect(await h.updated()).toEqual(CONTINUED)
  })

  // Without an update nothing is sent to any pane; the same mark decides which
  // panes open by themselves and whether the dispatching pane is told.
  const LEFT_CLOSED = { marked: false, openedByItself: false, parentTold: false, button: true }

  it('no update: does not mark or open a pane left alone after /clear', async () => {
    expect(await cleared().relaunched()).toEqual(LEFT_CLOSED)
  })

  it.each(wordless)('no update, known gap: a pane has its Continue button once opened when, first thing after /clear, %s', async (how) => {
    expect(await begun(cleared(), how).relaunched()).toEqual(LEFT_CLOSED)
  })

  it.each(wordless)('no update: still marks and opens a pane, with no answer yet, when %s', async (how) => {
    expect(await begun(afterATurn(), how).relaunched()).toEqual({ marked: true, openedByItself: true, parentTold: true, button: true })
  })
})
