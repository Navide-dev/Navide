// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { reactive, ref } from 'vue'
import { createPaneContinueRegistry } from '../../lib/paneContinueRegistry'
import {
  createSwitchRestartCoalescer,
  orderSwitchRestarts,
  restartPaneForAccountSwitch,
  screenShowsLimit,
} from '../../lib/accountSwitchRestart'
import { leaveLimitMenuAndResume, typeContinueWhenReady } from '../../lib/claudeLimitMenu'
import { QUOTA_READING_VETO, detectUsageLimit } from '../../lib/cliUsageLimit'
import { switchContinueText } from '../../lib/loopFailoverResume'
import { createCarriedDrafts } from '../../lib/switchCarryOver'
import { createSwitchConversations } from '../../lib/switchConversations'
import { createUnreadReplies } from '../../lib/unreadReplies'
import { rekeyChildren } from '../../lib/paneLineage'
import { accountUsageFor } from '../../composables/useUsage'
import { useAgentMessaging } from '../../composables/useAgentMessaging'
import { createSwitchPendingHolds } from '../../lib/switchPendingHolds'
import { createSwitchPendingPanes } from '../../lib/switchPendingPanes'

// 12-12 (plan tg_6e9f17, n1): three account switches from a chat within 61 s
// left the panes stopped at the limit sitting idle. These run the real App
// functions with IO replaced at the boundaries.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)

function transpile(code: string): string {
  return ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
}

function appFunctions(names: string[], scope: Record<string, unknown>) {
  const selected = ast.statements.filter((node) => ts.isFunctionDeclaration(node) && names.includes(node.name?.text ?? ''))
  if (selected.length !== names.length) throw new Error('Missing App declaration')
  const js = transpile(selected.map((node) => node.getText(ast)).join('\n'))
  return new Function(...Object.keys(scope), `${js}\nreturn { ${names.join(',')} }`)(...Object.values(scope)) as Record<string, (...args: any[]) => any>
}

function fnBody(name: string): string {
  const node = ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === name)!
  return node.getText(ast)
}

const LIMIT_MENU = [
  "You've hit your limit · resets 4pm",
  'What do you want to do?',
  '❯ 1. Stop and wait for limit to reset',
  '  2. Wait here, then continue automatically at 4pm',
  '  3. Switch to usage credits',
  'Enter to confirm · Esc to cancel',
].join('\n')

afterEach(() => {
  vi.useRealTimers()
})

describe('fix 1: the continue owed to a pane follows it through a rebuild', () => {
  it('a second switch rebuilding the pane before it came back still gets it its continue', async () => {
    vi.useFakeTimers()
    const status: Record<string, string> = { p1: 'running' }
    const panes = ref<Array<Record<string, any>>>([{ id: 'p1', usageLimitAt: null }])
    const inject = vi.fn(async () => true)
    const fns = appFunctions(['armPaneContinue', 'injectUnlessDialog', 'paneContinueState', 'rekeyLineage'], {
      panes,
      paneRefs: new Proxy({}, { get: (_t, id: string) => ({ displayStatus: status[id] }) }),
      terminalTwins: () => [], joinedToTwin: () => false, leftByTwin: () => false, paneContinues: createPaneContinueRegistry(),
      paneContinueTimer: { id: null }, paneContinueTold: new Map(),
      carriedDrafts: createCarriedDrafts(), switchCutBackground: new Map(), switchConversations: createSwitchConversations(), unreadReplies: createUnreadReplies(), turnTextGate: { rekey: () => {} },
      messagingHoldKey: () => null, userDialogShown: () => false, loopFailoverResumeArmed: new Map(),
      acquireInjectionSlot: async () => {},
      releaseInjectionSlot: () => {},
      injectPane: inject,
      LOOP_LIMIT_POLL_MS: 5000,
      runSlots: { rekey: () => {} },
      resumeOpenSwitch: () => {},
      accountFollow: { rekey: () => {} },
      panesFixedOffLogin: new Set(),
      rekeyChildren,
      spawnHistory: ref([]),
    })
    fns.armPaneContinue('p1', 'carry on')
    await vi.advanceTimersByTimeAsync(5000)
    // The next switch rebuilds it: the old id retires, the new one comes up.
    panes.value = []
    await vi.advanceTimersByTimeAsync(5000)
    panes.value = [{ id: 'p2', usageLimitAt: null }]
    fns.rekeyLineage('p1', 'p2')
    status.p2 = 'idle'
    await vi.advanceTimersByTimeAsync(10_000)
    expect(inject).toHaveBeenCalledTimes(1)
    expect(inject).toHaveBeenCalledWith('p2', 'carry on', 'failover-continue', true, expect.any(Function), {})
  })
})

describe('a continue that a menu of the user\'s kept out', () => {
  async function armed(status: string) {
    vi.useFakeTimers()
    const pane: Record<string, any> = { id: 'p1', usageLimitAt: null, resumeContinueAvailable: false }
    const message = { status }
    const queueFirst = vi.fn(() => message)
    const inject = vi.fn(async (_id: string, _text: string, _label: string, _lines: boolean, _abort: unknown, seen: Record<string, unknown>) => {
      seen.limitMenu = true
      return false
    })
    const fns = appFunctions(['armPaneContinue', 'injectUnlessDialog', 'paneContinueState'], {
      panes: ref([pane]), paneRefs: { p1: { displayStatus: 'idle' } }, queueFirst, injectPane: inject,
      terminalTwins: () => [], joinedToTwin: () => false, leftByTwin: () => false, paneContinues: createPaneContinueRegistry(), paneContinueTimer: { id: null }, paneContinueTold: new Map(),
      messagingHoldKey: () => null, userDialogShown: () => false, loopFailoverResumeArmed: new Map(),
      acquireInjectionSlot: async () => {}, releaseInjectionSlot: () => {}, LOOP_LIMIT_POLL_MS: 5000,
    })
    fns.armPaneContinue('p1', 'carry on')
    await vi.advanceTimersByTimeAsync(20_000)
    expect(queueFirst.mock.calls).toEqual([[expect.objectContaining({ id: 'p1' }), 'carry on']])
    expect(inject).toHaveBeenCalledTimes(1)
    return { pane, message, state: () => fns.paneContinueState('p1') }
  }

  it('waits in the queue, and is told as sent once it went in', async () => {
    const h = await armed('queued')
    expect([h.state(), h.pane.resumeContinueAvailable]).toEqual(['pending', false])
    h.message.status = 'delivering'
    expect(h.state()).toBe('pending')
    h.message.status = 'delivered'
    expect(h.state()).toBe('sent')
    h.message.status = 'failed'
    expect(h.state()).toBe('failed')
  })

  it.each([
    ['says only to carry on: withdrawn', 'carry on', [[7]]],
    ['also says what was cut off: kept', 'carry on\nbash-1 was stopped', []],
  ])('is still known after the next restart; one that %s once the pane is told to carry on again', async (_what, content, withdrawn) => {
    const told = new Map<string, unknown>([['p1', { id: 7, status: 'queued', content }]])
    const cancelMessage = vi.fn()
    const armPaneContinue = vi.fn()
    const nothing = { rekey: () => {} }
    const fns = appFunctions(['rekeyLineage', 'paneContinueState', 'dropWaitingContinue', 'armFailoverContinue'], {
      panes: ref([{ id: 'p2' }]), paneContinueTold: told, messaging: { cancelMessage }, armPaneContinue,
      terminalTwins: () => [], joinedToTwin: () => false, leftByTwin: () => false, paneContinues: createPaneContinueRegistry(), runSlots: nothing, accountFollow: nothing, carriedDrafts: nothing,
      switchConversations: nothing, unreadReplies: nothing, turnTextGate: nothing, resumeOpenSwitch: () => {},
      panesFixedOffLogin: new Set(), switchCutBackground: new Map(), rekeyChildren, spawnHistory: ref([]),
      cliProfilesApi: {}, promptSafeAccountName: () => 'B', failoverContinueText: () => 'carry on, on B',
      i18n: { global: { t: (key: string) => key } }, announceResumedFromLimit: () => {},
    })
    fns.rekeyLineage('p1', 'p2')
    expect(fns.paneContinueState('p2')).toBe('pending')
    fns.armFailoverContinue('p2', { agentKey: 'claude', fromSlotId: 'a', toSlotId: 'b' })
    expect(cancelMessage.mock.calls).toEqual(withdrawn)
    expect(armPaneContinue).toHaveBeenCalledWith('p2', 'carry on, on B')
  })

  it('leaves the Continue button when it cannot wait there', async () => {
    const h = await armed('failed')
    expect([h.state(), h.pane.resumeContinueAvailable]).toEqual(['failed', true])
  })
})

// What a followed pane waits for is App.switchFollow.behavior's; nothing here has any.
const nothingToKeep = {
  newerLeftBehind: async () => false,
  userDialogShown: () => false, paneHasBackgroundTasks: () => false, switchQuestionOpen: () => false, switchNeedsUser: () => false,
  switchHoldsDraft: () => false, writingInBox: () => false, switchMayForce: () => false, paneIsDead: () => false, limitMenuShown: () => false,
  paneTurnActiveAt: new Map(), switchQuietTurn: () => false, paneLastActiveAt: new Map(),
  // Nor is anything taken along: an agent's switch waits as any other here.
  switchStaysPut: () => false, switchMovesNow: () => false,
}
type Rebuild = (id: string, opts: any) => Promise<string | undefined>
const plainRebuild = (scope: Record<string, unknown>): Rebuild => (id, opts) => (scope.rebuildPaneViaResume as Rebuild)(id, opts)

/** restartAgentPanes as a switch's broadcast reaches it, with the real
 *  coalescer, round, restart tracking and ordering. */
function switchHarness(opts: {
  panes: Array<Record<string, any>>
  screens?: Record<string, string>
  busy?: (id: string) => boolean
  bound?: Set<string>
  rebuildGate?: () => Promise<void>
}) {
  const panes = ref(opts.panes)
  let n = 0
  const rebuilt: string[] = []
  const armPaneContinue = vi.fn()
  const scope: Record<string, unknown> = {
    panes,
    paneRefs: {},
    paneNeedsAccountRestart: () => true,
    switchMovesPane: () => true,
    accountFollow: new Map(),
    accountSwitchBusy: (id: string) => opts.busy?.(id) ?? false,
    accountSwitchQueue: { enqueue: vi.fn() },
    pipelineLog: () => {},
    paneResumeSessionId: () => 'sess',
    runAccountRestartBatch: async (ids: string[], run: (id: string) => Promise<unknown>) => { for (const id of ids) await run(id) },
    restartPaneForAccountSwitch,
    waitForSwitchRestartSlot: async () => {},
    switchRestartSlotDeps: {},
    countPanesBusyForRebuild: (ids: string[]) => ids.filter((id) => opts.busy?.(id)).length,
    rebuildPaneViaResume: async (id: string, o: { onReplaced: (id: string) => void }) => {
      rebuilt.push(id)
      await opts.rebuildGate?.()
      const next = `${id.split('~')[0]}~${++n}`
      panes.value = panes.value.map((p) => (p.id === id ? { ...p, id: next } : p))
      o.onReplaced(next)
      return undefined
    },
    announceSwitchInterrupted: vi.fn(),
    carryLimitDismissal: vi.fn(),
    carriedLimitDismissals: new Map(),
    armPaneContinue, dropWaitingContinue: () => {},
    announceResumedFromLimit: vi.fn(),
    switchContinueText,
    promptSafeAccountName: () => 'Account 10',
    cliProfilesApi: { defaultProfileId: () => 'a10' },
    notifyRestore: { toast: vi.fn() },
    i18n: { global: { t: (k: string) => k } },
    switchRestartedAt: new Map(),
    switchRestartStartedAt: new Map(),
    terminalTwins: () => [], joinedToTwin: () => false, leftByTwin: () => false, paneContinues: createPaneContinueRegistry(),
    paneVisibleScreen: (id: string) => opts.screens?.[id] ?? '',
    screenShowsLimit,
    detectUsageLimit,
    QUOTA_READING_VETO,
    accountUsageFor,
    orderSwitchRestarts,
    useChannels: () => ({ bindingFor: (id: string) => (opts.bound?.has(id) ? { pane_id: id } : null) }),
    backend: {},
    messaging: useAgentMessaging(),
    switchPendingHolds: createSwitchPendingHolds(),
    switchPending: createSwitchPendingPanes({ log: () => {}, attention: () => {} }),
    logSwitchPane: () => {},
    ...nothingToKeep,
    FOLLOW_SWITCH_AGENT: 'claude',
    switchPaneWaits: (id: string) => opts.busy?.(id) ?? false,
  }
  scope.rebuildCarrying = plainRebuild(scope)
  let round!: (agentKey: string, req: unknown) => Promise<void>
  scope.switchRestartCoalescer = createSwitchRestartCoalescer((agentKey, req) => round(agentKey, req))
  const final = appFunctions(['restartAgentPanes', 'switchRestartRound', 'trackSwitchRestart', 'paneLimitOnScreen', 'paneOwnReading', 'paneQuotaReading'], scope)
  round = final.switchRestartRound
  return {
    panes,
    rebuilt,
    armPaneContinue,
    switched: (limited: Map<string, number | null> = new Map()) =>
      final.restartAgentPanes('claude', { limitedAtSwitch: limited, coalesce: true }) as Promise<void>,
  }
}

describe('fix 2: switches in quick succession restart each pane once more at most', () => {
  it('three switches within a minute: a pane not yet restarted goes once, onto the last account', async () => {
    let release!: () => void
    let gated = true
    const h = switchHarness({
      panes: [{ id: 'a', agentKey: 'claude', usageLimitAt: null }, { id: 'b', agentKey: 'claude', usageLimitAt: null }],
      rebuildGate: () => (gated ? new Promise<void>((r) => { release = () => { gated = false; r() } }) : Promise.resolve()),
    })
    const first = h.switched()
    await Promise.resolve()
    // Two more switches land while the first round is restarting `a`.
    await new Promise((r) => setTimeout(r, 2))
    const second = h.switched()
    const third = h.switched()
    await new Promise((r) => setTimeout(r, 2))
    release()
    await Promise.all([first, second, third])
    // `a` came back before the later switches arrived, so it goes once more;
    // `b` restarted after them and is not restarted again. Before the fix
    // every switch ran its own round over every pane.
    expect(h.rebuilt.filter((id) => id.startsWith('b'))).toEqual(['b'])
    expect(h.rebuilt.filter((id) => id.startsWith('a'))).toHaveLength(2)
    expect(h.rebuilt).toHaveLength(3)
  })

  it('a switch in the same millisecond as a restart takes that pane along once more', async () => {
    // Before the harness: the coalescer keeps the clock it is made with.
    const now = vi.spyOn(Date, 'now').mockReturnValue(1_000)
    let release!: () => void
    let gated = true
    const h = switchHarness({
      panes: [{ id: 'a', agentKey: 'claude', usageLimitAt: null }, { id: 'b', agentKey: 'claude', usageLimitAt: null }],
      rebuildGate: () => (gated ? new Promise<void>((r) => { release = () => { gated = false; r() } }) : Promise.resolve()),
    })
    try {
      const first = h.switched()
      await new Promise((r) => setTimeout(r, 2))
      const second = h.switched()
      // `b` begins a millisecond later: it already lands on the new account.
      now.mockReturnValue(1_001)
      release()
      await Promise.all([first, second])
      expect(h.rebuilt).toEqual(['a', 'b', 'a~1'])
    } finally {
      now.mockRestore()
    }
  })
})

describe('fix 3: a pane on the limit screen whose flag an earlier switch cleared', () => {
  it('is restarted at once and told to carry on', async () => {
    const h = switchHarness({
      panes: [{ id: 'p', agentKey: 'claude', usageLimitAt: null, profileId: 'a12' }],
      screens: { p: LIMIT_MENU },
      // Its turn never ended: the limit stopped it.
      busy: () => true,
    })
    await h.switched()
    expect(h.rebuilt).toEqual(['p'])
    expect(h.armPaneContinue).toHaveBeenCalledWith('p~1', switchContinueText('Account 10', (key) => key))
  })
})

describe('fix 5: restart order', () => {
  it('panes the limit stopped first, then chat-bound ones, then the rest', async () => {
    const h = switchHarness({
      panes: [
        { id: 'idle', agentKey: 'claude', usageLimitAt: null },
        { id: 'bound', agentKey: 'claude', usageLimitAt: null },
        { id: 'limited', agentKey: 'claude', usageLimitAt: null },
      ],
      bound: new Set(['bound']),
    })
    await h.switched(new Map([['limited', 1234]]))
    expect(h.rebuilt).toEqual(['limited', 'bound', 'idle'])
  })
})

describe('fix 4: the leave-menu continue is retried until the pane takes it, within a bound', () => {
  function leaveMenuHarness(results: boolean[]) {
    let screen = LIMIT_MENU
    const pane: Record<string, any> = { id: 'p', realized: true, agentKey: 'claude', isLogin: false, resumeContinueAvailable: false }
    const inject = vi.fn(async () => results.shift() ?? false)
    const fns = appFunctions(['leaveLimitMenuAfterSwitch', 'injectUnlessDialog'], {
      panes: ref([pane]),
      paneRefs: { p: { sessionId: 't1', readScreenTail: () => screen } },
      continueInFlight: new Set(),
      leaveLimitMenuAndResume,
      typeContinueWhenReady,
      AWAITING_SCREEN_LINES: 30,
      backend: { send: async () => { screen = '> ' } },
      messagingHoldKey: () => null, userDialogShown: () => false,
      acquireInjectionSlot: async () => {},
      releaseInjectionSlot: () => {},
      injectPane: inject,
      settingsGet: () => 'continue',
      LOOP_RESUME_SETTING_KEY: 'k',
      DEFAULT_LOOP_RESUME: 'continue',
    })
    return { pane, inject, fns }
  }

  it('a first typing that did not take is tried again, and the outcome says it went in', async () => {
    vi.useFakeTimers()
    const h = leaveMenuHarness([false, true])
    const done = h.fns.leaveLimitMenuAfterSwitch('p', true)
    await vi.advanceTimersByTimeAsync(10_000)
    expect(await done).toBe('resumed')
    expect(h.inject).toHaveBeenCalledTimes(2)
    expect(h.pane.resumeContinueAvailable).toBe(false)
  })

  it('gives up at its bound, says so, and leaves the Continue button', async () => {
    vi.useFakeTimers()
    const h = leaveMenuHarness([])
    const done = h.fns.leaveLimitMenuAfterSwitch('p', true)
    await vi.advanceTimersByTimeAsync(120_000)
    expect(await done).toBe('resume-failed')
    expect(h.pane.resumeContinueAvailable).toBe(true)
  })

  it('the rescue reports whether the continue went in, not just that the menu was left', () => {
    const body = fnBody('rescuePane')
    expect(body).toContain("result.continued = (await leaveLimitMenuAfterSwitch(current, true)) === 'resumed'")
    expect(fnBody('recordPaneRescue')).toContain('continued: result.continued ?? null')
  })
})

describe('fix 7: a restore in the middle of a rebuild leaves no leftover placeholder', () => {
  function superseded(state: { rebuilding?: string[]; panes?: Array<Record<string, any>> }) {
    return appFunctions(['restoreRecordSuperseded'], {
      rebuildingPanes: reactive(new Set(state.rebuilding ?? [])),
      panes: ref(state.panes ?? []),
    }).restoreRecordSuperseded
  }

  it('skips the old id while its rebuild runs, by pane id or session', () => {
    expect(superseded({ rebuilding: ['old', 'sess-1'] })({ pane_id: 'old', session_id: 'sess-1' })).toBe(true)
    expect(superseded({ rebuilding: ['sess-1'] })({ pane_id: 'old', session_id: 'sess-1' })).toBe(true)
  })

  it('skips an id the replacement already carries as a former one (a late peek)', () => {
    expect(superseded({ panes: [{ id: 'new', formerPaneIds: ['old'] }] })({ pane_id: 'old', session_id: 'sess-1' })).toBe(true)
  })

  it('still restores a record nothing replaced', () => {
    expect(superseded({ rebuilding: ['x'], panes: [{ id: 'new', formerPaneIds: ['other'] }] })({ pane_id: 'old', session_id: 'sess-1' })).toBe(false)
  })

  it('the cold restore consults it before making a placeholder', () => {
    const body = fnBody('restoreWorkspacePanes')
    const check = body.indexOf('if (restoreRecordSuperseded(saved)) continue')
    expect(check).toBeGreaterThan(-1)
    expect(check).toBeLessThan(body.indexOf('const placeholder: ActivePane'))
  })
})
