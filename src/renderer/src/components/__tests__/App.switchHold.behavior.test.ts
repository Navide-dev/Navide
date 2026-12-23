// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import {
  createSwitchRestartCoalescer,
  orderSwitchRestarts,
  restartPaneForAccountSwitch,
  screenShowsLimit,
} from '../../lib/accountSwitchRestart'
import { createPaneContinueRegistry } from '../../lib/paneContinueRegistry'
import { createSwitchPendingHolds } from '../../lib/switchPendingHolds'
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
  }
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

describe('the delivery gate', () => {
  function gate(holds: ReturnType<typeof createSwitchPendingHolds>, key: string | null) {
    return appFunctions(['deliveryHoldKey'], {
      messagingHoldKey: () => key,
      switchPendingHolds: holds,
      hasQueuedModel: () => false,
      panes: ref([{ id: 'p', agentKey: 'claude' }]),
      quotaHoldsMessages: () => false,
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

  it('a push channel does not go around the hold', () => {
    expect(source).toContain('pushTarget: (paneId) => (panes.value.find((p) => p.id === paneId)?.isLogin || switchPendingHolds.has(paneId) ? null : pushTargetForMessaging(paneId)),')
  })
})
