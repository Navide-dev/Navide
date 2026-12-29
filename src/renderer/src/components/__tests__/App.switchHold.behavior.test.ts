// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { createPaidMenuGuard } from '../../lib/paidMenuGuard'
import { ref } from 'vue'
import { quotaHoldsMessages, screenShowsLimitMenu } from '../../lib/claudeLimitMenu'
import {
  createSwitchRestartCoalescer,
  orderSwitchRestarts,
  restartPaneForAccountSwitch,
  screenShowsLimit,
} from '../../lib/accountSwitchRestart'
import { createPaneContinueRegistry } from '../../lib/paneContinueRegistry'
import { createSwitchPendingHolds } from '../../lib/switchPendingHolds'
import { createSwitchPendingPanes } from '../../lib/switchPendingPanes'
import { QUOTA_READING_VETO, detectUsageLimit } from '../../lib/cliUsageLimit'
import { switchContinueText } from '../../lib/loopFailoverResume'
import { accountUsageFor } from '../../composables/useUsage'
import { _resetMessagingForTest, useAgentMessaging } from '../../composables/useAgentMessaging'

// 12-12 11:32: a chat message reached a pane the switch had planned to
// restart but not yet restarted; the old process answered it on the account
// that had just run out, and hit the limit again. These run the real App
// functions with IO replaced at the boundaries.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)

function appFunctions(names: string[], scope: Record<string, unknown>) {
  const selected = ast.statements.filter((node) => ts.isFunctionDeclaration(node) && names.includes(node.name?.text ?? ''))
  if (selected.length !== names.length) throw new Error('Missing App declaration')
  const js = ts.transpileModule(selected.map((node) => node.getText(ast)).join('\n'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  return new Function(...Object.keys(scope), `${js}\nreturn { ${names.join(',')} }`)(...Object.values(scope)) as Record<string, (...args: any[]) => any>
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

function harness(opts: {
  panes: Array<Record<string, any>>
  busy?: (id: string) => boolean
  failFor?: string
  queued?: Record<string, number>
  bound?: Set<string>
  messaging?: { queuedCountFor: (id: string) => number }
}) {
  const panes = ref(opts.panes)
  const holds = createSwitchPendingHolds()
  const jobs: Array<{ run: () => Promise<{ status: string }>; settle: (o: { status: string }) => void }> = []
  const heldDuringRebuild: Record<string, boolean> = {}
  const rebuilt: string[] = []
  let n = 0
  const scope: Record<string, unknown> = {
    panes,
    paneRefs: {},
    paneNeedsAccountRestart: () => true,
    switchMovesPane: () => true,
    accountFollow: new Map(),
    accountSwitchBusy: (id: string) => opts.busy?.(id) ?? false,
    accountSwitchQueue: { enqueue: (job: any) => jobs.push(job) },
    pipelineLog: () => {},
    paneResumeSessionId: () => 'sess',
    runAccountRestartBatch: async (ids: string[], run: (id: string) => Promise<unknown>) => { for (const id of ids) await run(id) },
    restartPaneForAccountSwitch,
    waitForSwitchRestartSlot: async () => {},
    switchRestartSlotDeps: {},
    countPanesBusyForRebuild: (ids: string[]) => ids.filter((id) => opts.busy?.(id)).length,
    rebuildPaneViaResume: async (id: string, o: { onReplaced: (id: string) => void }) => {
      rebuilt.push(id)
      heldDuringRebuild[id] = holds.has(id)
      if (id === opts.failFor) return 'not-resumable'
      const next = `${id}~${++n}`
      panes.value = panes.value.map((p) => (p.id === id ? { ...p, id: next } : p))
      o.onReplaced(next)
      return undefined
    },
    announceSwitchInterrupted: vi.fn(),
    carryLimitDismissal: vi.fn(),
    carriedLimitDismissals: new Map(),
    armPaneContinue: vi.fn(),
    announceResumedFromLimit: vi.fn(),
    switchContinueText,
    promptSafeAccountName: () => 'Account 10',
    cliProfilesApi: { defaultProfileId: () => 'a10' },
    notifyRestore: { toast: vi.fn() },
    i18n: { global: { t: (k: string) => k } },
    switchRestartedAt: new Map(),
    switchRestartStartedAt: new Map(),
    paneContinues: createPaneContinueRegistry(),
    paneVisibleScreen: () => '',
    screenShowsLimit,
    detectUsageLimit,
    QUOTA_READING_VETO,
    accountUsageFor,
    orderSwitchRestarts,
    useChannels: () => ({ bindingFor: (id: string) => (opts.bound?.has(id) ? { pane_id: id } : null) }),
    backend: {},
    messaging: opts.messaging ?? { queuedCountFor: (id: string) => opts.queued?.[id] ?? 0 },
    switchPendingHolds: holds,
    switchPending: createSwitchPendingPanes({ log: () => {}, attention: () => {} }),
    logSwitchPane: () => {},
    ...nothingToKeep,
    FOLLOW_SWITCH_AGENT: 'claude',
    switchPaneWaits: (id: string) => opts.busy?.(id) ?? false,
  }
  scope.rebuildCarrying = plainRebuild(scope)
  let round!: (agentKey: string, req: unknown) => Promise<void>
  scope.switchRestartCoalescer = createSwitchRestartCoalescer((agentKey, req) => round(agentKey, req))
  const fns = appFunctions(['restartAgentPanes', 'switchRestartRound', 'trackSwitchRestart', 'paneLimitOnScreen', 'paneOwnReading', 'paneQuotaReading'], scope)
  round = fns.switchRestartRound
  return {
    holds,
    jobs,
    rebuilt,
    heldDuringRebuild,
    switched: () => fns.restartAgentPanes('claude', { limitedAtSwitch: new Map(), coalesce: true }) as Promise<void>,
  }
}

describe('messages wait for a pane the switch has not reached yet', () => {
  it('holds every planned pane until its own restart is done', async () => {
    const h = harness({ panes: [{ id: 'a', agentKey: 'claude', usageLimitAt: null }, { id: 'b', agentKey: 'claude', usageLimitAt: null }] })
    await h.switched()
    // `b` was still waiting while `a` restarted: held then, released after.
    expect(h.heldDuringRebuild).toEqual({ a: true, b: true })
    expect(h.holds.has('a')).toBe(false)
    expect(h.holds.has('b')).toBe(false)
  })

  it('a pane at work stays held until its deferred restart has run', async () => {
    let busy = true
    const h = harness({ panes: [{ id: 'w', agentKey: 'claude', usageLimitAt: null }], busy: () => busy })
    await h.switched()
    expect(h.rebuilt).toEqual([])
    expect(h.holds.has('w')).toBe(true)
    busy = false
    const outcome = await h.jobs[0].run()
    h.jobs[0].settle(outcome)
    expect(h.rebuilt).toEqual(['w'])
    expect(h.holds.has('w')).toBe(false)
  })

  it('a restart that failed lets its messages go to the pane as it is', async () => {
    const h = harness({ panes: [{ id: 'f', agentKey: 'claude', usageLimitAt: null }], failFor: 'f' })
    await h.switched()
    expect(h.holds.has('f')).toBe(false)
  })

  it('panes with messages waiting restart ahead of the rest', async () => {
    const h = harness({
      panes: [
        { id: 'quiet', agentKey: 'claude', usageLimitAt: null },
        { id: 'receiving', agentKey: 'claude', usageLimitAt: null },
      ],
      queued: { receiving: 2 },
    })
    await h.switched()
    expect(h.rebuilt).toEqual(['receiving', 'quiet'])
  })

  it('with a message really waiting in the messaging queue, that pane restarts first', async () => {
    _resetMessagingForTest()
    const m = useAgentMessaging()
    try {
      // Nothing can be delivered, as for a pane the switch holds.
      m.configureMessaging({ now: () => 1_000_000, deliver: async () => true, isPaneIdle: () => false, idleHoldKey: () => 'starting' })
      m.registerPane('quiet', 'claude', 'quiet-pane')
      m.registerPane('receiving', 'claude', 'receiving-pane')
      m.sendMessage('quiet-pane', 'receiving-pane', 'run the e2e suite')
      m.pump()
      expect(m.queuedCountFor('receiving')).toBe(1)
      expect(m.queuedCountFor('quiet')).toBe(0)
      const h = harness({
        panes: [
          { id: 'quiet', agentKey: 'claude', usageLimitAt: null },
          { id: 'receiving', agentKey: 'claude', usageLimitAt: null },
        ],
        messaging: m,
      })
      await h.switched()
      expect(h.rebuilt).toEqual(['receiving', 'quiet'])
    } finally {
      _resetMessagingForTest()
    }
  })
})

/** A pane too short for all of it shows the end only: the header is above. */
const LIMIT_MENU = "You've hit your limit · resets 3pm\n ❯ 1. Stop and wait for limit to reset\n   2. Switch to usage credits\n Enter to confirm · Esc to cancel"

describe('the delivery gate', () => {
  function gate(holds: ReturnType<typeof createSwitchPendingHolds>, key: string | null, choosing = false, dialog = false, tail = '') {
    return appFunctions(['deliveryHoldKey', 'limitMenuShown'], {
      messagingHoldKey: () => key,
      switchPendingHolds: holds,
      waitsForSessionChoice: () => choosing,
      acpHandoffRefused: () => false, // no ACP pane here
      hasQueuedModel: () => false,
      panes: ref([{ id: 'p', agentKey: 'claude' }]),
      quotaHoldsMessages, screenShowsLimitMenu, paidMenuOnScreen: () => false, paidGuard: createPaidMenuGuard({ agentKey: () => 'claude', screens: () => [''], onLeft: () => {} }), userDialogShown: () => dialog, AWAITING_SCREEN_LINES: 25,
      paneRefs: { p: { readScreenTail: () => tail } },
      readStartupPrompt: () => null,
      screenShowsResumeMenu: () => false,
      screenShowsLoginStep: () => false,
      paneScreenAgentKey: () => undefined,
      paneVisibleScreen: () => '',
      paneAgentSpec: () => ({ acceptsMidTurnInput: true }),
    }).deliveryHoldKey
  }

  it('holds a planned pane that would otherwise take the message now', () => {
    const holds = createSwitchPendingHolds()
    holds.add('p')
    expect(gate(holds, null)('p')).toBe('starting')
    // Mid-turn input is not let through to the old process either.
    expect(gate(holds, 'mid-turn')('p')).toBe('mid-turn')
    holds.release('p')
    expect(gate(holds, null)('p')).toBeNull()
  })

  it('holds a pane whose conversation the user has yet to pick, mid-turn too, and says so', () => {
    const holds = createSwitchPendingHolds()
    for (const key of [null, 'mid-turn', 'settling']) expect(gate(holds, key, true)('p')).toBe('session-choice')
    expect(gate(holds, 'gone', true)('p')).toBe('gone')
    expect(gate(holds, null)('p')).toBeNull()
    // The two ways in that skip this gate. The pane's own input and the busy state do not ask.
    expect(source).toContain("=== 'stopped' || waitsForSessionChoice(paneId),")
    const own = source.slice(source.indexOf('function messagingHoldKey('), source.indexOf('function isPaneIdleForMessaging('))
    expect(own).not.toContain('waitsForSessionChoice')
  })

  it('holds a pane too short to show the whole usage-limit menu', () => {
    expect(gate(createSwitchPendingHolds(), null, false, false, LIMIT_MENU)('p')).toBe('quota')
  })

  it('holds a pane on a sign-in or payment dialog, and says so', () => {
    const holds = createSwitchPendingHolds()
    for (const key of [null, 'mid-turn', 'settling']) expect(gate(holds, key, false, true)('p')).toBe('user-dialog')
    expect(gate(holds, 'typing', false, true)('p')).toBe('typing')
  })

  it('a push channel does not go around the hold', () => {
    expect(source).toContain('pushTarget: (paneId) => (panes.value.find((p) => p.id === paneId)?.isLogin || switchPendingHolds.has(paneId) || waitsForSessionChoice(paneId) ? null : pushTargetForMessaging(paneId)),')
  })
})
