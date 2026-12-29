// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { transformWithEsbuild } from 'vite'
import { describe, expect, it, vi } from 'vitest'
import { screenShowsLimitMenu } from '../../lib/claudeLimitMenu'
import { screenShowsPaidMenu } from '../../lib/paneAnswerKeys'
import { diagnosePane, namedProblems, quotaStopOnScreen, rescueTellDue, screenSaysWorkDone, screenShowsResumeMenu, type RescueInput } from '../../lib/paneRescue'

// Pane rescue (plan_c798c5). Reads the source like the other App.*.test.ts
// files: mounting App starts its backend and terminal lifecycles. The pure
// judgement is pinned in lib/__tests__/paneRescue.test.ts, the backend half in
// backend/tests/test_mcp_rescue_pane.py and test_pane_rescue.py.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(start: string, end: string): string {
  const at = appSource.indexOf(start)
  expect(at, start).toBeGreaterThan(-1)
  return appSource.slice(at, appSource.indexOf(end, at))
}

const gone = block('async function paneLife(', '\n}\n')
const input = block('function paneRescueInput(', '\n}\n')
const missed = block('function paneMissedMessages(', '\n}\n')
const scan = block('async function scanPanesForRescue(', '\n}\n')
const rescue = block('async function rescuePane(', '\n}\n')
const watch = block('async function sweepPanesForRescue(', '\n}\n')
const record = block('function recordPaneRescue(', '\n}\n')
const panelHandler = block('async function rescueFromPanel(', '\n}\n')

describe('finding a stopped pane', () => {
  // 12-09 09:35, 發版準備-0255-續: the CLI exited after a message and the pane
  // read busy / waiting for 50 minutes. Its badge cannot be trusted.
  it('calls a CLI gone from its exit banner or its process tree, not its badge', () => {
    expect(gone).toContain('screenShowsCliExited(')
    expect(gone).toContain("'pane.reclaim_probe'")
    expect(gone).toContain('probe.no_session === true')
    expect(input).toContain('hasPty: !!ref?.sessionId && !life.gone')
  })

  // Review 12-09: a long command that prints nothing, or a dev server the user
  // ran after the CLI ended, is work a restart would cut off.
  it('asks the same process tree whether work still runs under the pane', () => {
    expect(gone).toContain('liveWork: workUnderPane(probe, tail)')
    expect(input).toContain('liveWork: life.liveWork')
    expect(rescue).toContain('await paneLife(pane, true)')
    expect(rescue).toContain("d.held ? 'live-work'")
  })

  it('asks about the terminal the pane shows, whichever pane id it is filed under', () => {
    expect(gone).toContain('terminal_session_id: ref.sessionId')
  })

  it('does not reopen a conversation another pane runs, unless that CLI ended too', () => {
    expect(input).toContain('openElsewhere: sessionRunningElsewhere(sessionHolders(), pane.id, pane.agentKey, paneResumeSessionId(pane), paneCliEnded)')
    const ended = block('function paneCliEnded(', '\n}\n')
    // Not paneIsDead: a pane still starting has no terminal yet, and is not an ended one.
    expect(ended).toContain('return paneEndedOrFailed(paneId) ||')
    expect(ended).toContain('seen!.ended || seen!.probe?.no_session === true')
  })

  // The panel's buttons and a chat's Bring back are the user's (trigger 'manual').
  it('holds back only the watch and agents, not the user', () => {
    expect(rescue).toContain("byUser: trigger === 'manual' }")
    expect(panelHandler).toContain("rescuePane(paneId, 'manual', opts)")
    expect(block('async function refreshPaneRescue(', '\n}\n')).toContain('scanPanesForRescue(undefined, true)')
    expect(watch).toContain('await scanPanesForRescue()')
    expect(block("registerCommand('ui.pane.rescueScan'", '\n})\n')).toContain('scanPanesForRescue(a.workspacePath)')
  })

  it('leaves the reopens of an account switch as they were', () => {
    for (const name of ['async function rebuildPaneViaResume(', 'async function remedyPane(',
      'async function resumePaneInPlace(', 'async function realizeRestoredPaneSettled(']) {
      expect(block(name, '\n}\n'), name).not.toMatch(/RunsElsewhere\(|sessionRunningElsewhere\(/)
    }
  })

  it('remembers a CLI the user ended', () => {
    expect(gone).toContain('if (gone && screenShowsUserExit(')
    expect(gone).toContain('rescueUserEnded.add(pane.id)')
  })

  it('leaves the limit menu of a pane the automatic switch still waits for', () => {
    expect(input).toContain('screenShowsLimitMenu(screen)\n      && !quotaFailover.paneAwaitsSwitch(pane.id)')
  })

  it.each([
    ['one the automatic switch waits for is listed as out of quota, with nothing done to it', true, { problems: ['quota'], waiting: ['quota'], remedies: [] }],
    ['any other one leaves the menu, as before', false, { problems: ['limit-menu'], waiting: [], remedies: ['leave-menu'] }],
  ])('on the limit menu, its flag cleared: %s', (_what, held, expected) => {
    const pane = { id: 'p1', agentKey: 'claude', realized: true, usageLimitAt: null }
    const scope: Record<string, unknown> = {
      panes: { value: [pane] }, paneRefs: { p1: { sessionId: 'term', status: 'running', displayStatus: 'awaiting' } },
      paneScreenAgentKey: () => 'claude', paneVisibleScreen: () => 'menu', screenShowsLimitMenu: (screen: string) => screen === 'menu',
      quotaFailover: { paneAwaitsSwitch: () => held }, messaging: { oldestQueuedAt: () => null, queuedCountFor: () => 0 },
      deliveryHoldKey: () => null, updatePromptState: () => 'none', paneTrustPrompt: () => 'none', screenShowsResumeMenu: () => false,
      waitsForSessionChoice: () => false, screenSaysWorkDone: () => false, RESCUE_DONE_SCREEN_LINES: 40, rescueWindowStallAt: 0,
      quotaStopOnScreen, screenShowsPaidMenu, paidGuard: { waits: () => false }, paneOwnReading: () => undefined, usageFor: () => undefined,
      sessionRunningElsewhere: () => false, sessionHolders: () => [], paneResumeSessionId: () => '', paneCliEnded: () => false,
    }
    const code = `${input}\n}\n${block('function limitMenuShown(', '\n}\n')}\n}`
    const js = ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
    const read = new Function(...Object.keys(scope), `${js}\nreturn paneRescueInput`)(...Object.values(scope)) as (p: unknown, life: unknown) => RescueInput
    expect(diagnosePane(read(pane, { gone: false, liveWork: false, userEnded: false, ptyQuietMs: null }))).toMatchObject(expected)
  })

  it('never lists a placeholder, a sign-in pane or a terminal', () => {
    expect(scan).toContain('p.realized && !p.isLogin && p.agentKey !== TERMINAL_AGENT_KEY')
  })

  it('reads the account dialog, the trust and update prompts, quota and a hung turn', () => {
    expect(input).toContain('accountDialog: !!pane.accountMismatch')
    expect(input).toContain('updatePrompt: updatePromptState(screenKey, screen)')
    expect(input).toContain('trustPrompt: pane.realized ? paneTrustPrompt(pane) : \'none\'')
    expect(input).toContain('quotaOut: pane.usageLimitAt != null || (quotaFailover.paneAwaitsSwitch(pane.id) && limitMenuShown(pane.id)) || quotaStop')
    expect(input).toContain('hungSince: pane.stuckSince ?? null')
    expect(input).toContain('taskDone: !opts.keep && !pane.loopActive && screenSaysWorkDone(tail)')
  })
})

describe('a pane out of quota with its flag down', () => {
  const NOTICE = "You've hit your sample limit\n"
  const MENU = `${NOTICE}What do you want to do?\n❯ 1. Stop and wait for limit to reset\n  2. Other\nEnter to confirm · Esc to cancel\n`
  const reading = (modelUsed: number) => ({
    status: 'ok', windows: [
      { kind: 'session', label: 's', usedPercent: 5, resetsAt: null },
      { kind: 'weekly-model', label: 'm', usedPercent: modelUsed, resetsAt: null },
    ],
  })

  /** paneRescueInput itself; every name it reads that is not given answers null. */
  function diagnosis(o: { screen: string; status?: string; own?: number; active?: number; limitAt?: number }) {
    const js = ts.transpileModule(`${input}\n}`, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
    const known: Record<string, unknown> = {
      paneRefs: { p: { sessionId: 's', status: 'running', displayStatus: o.status ?? 'idle' } },
      paneVisibleScreen: () => o.screen,
      messaging: { oldestQueuedAt: () => null, queuedCountFor: () => 0 },
      updatePromptState: () => 'none',
      paneTrustPrompt: () => 'none',
      paneOwnReading: () => (o.own === undefined ? undefined : { reading: reading(o.own) }),
      usageFor: () => (o.active === undefined ? undefined : reading(o.active)),
      quotaStopOnScreen, screenShowsLimitMenu, screenShowsPaidMenu, screenShowsResumeMenu, screenSaysWorkDone,
      paidGuard: { waits: () => false }, quotaFailover: { paneAwaitsSwitch: () => false },
    }
    const scope = new Proxy(known, {
      has: () => true,
      get: (_, key) => (typeof key === 'symbol' ? undefined
        : key in known ? known[key] : key in globalThis ? (globalThis as Record<string, unknown>)[key] : () => null),
    })
    const build = new Function('scope', `with (scope) { ${js}; return paneRescueInput }`)(scope) as
      (pane: unknown, life: unknown) => RescueInput
    return diagnosePane(build({ id: 'p', agentKey: 'claude', realized: true, usageLimitAt: o.limitAt ?? null },
      { gone: false, liveWork: false, userEnded: false, ptyQuietMs: null }))
  }
  const diagnose = (o: Parameters<typeof diagnosis>[0]) => diagnosis(o).problems

  it('is listed when its notice stands and one model is spent', () => {
    expect(diagnose({ screen: NOTICE, own: 100 })).toEqual(['quota'])
  })

  it('is not listed at work, or with nothing spent', () => {
    expect(diagnose({ screen: NOTICE, own: 100, status: 'running' })).toEqual([])
    expect(diagnose({ screen: NOTICE, own: 60 })).toEqual([])
  })

  it('is judged by its own account, not by the active one', () => {
    expect(diagnose({ screen: NOTICE, own: 60, active: 100 })).toEqual([])
    expect(diagnose({ screen: NOTICE, own: 100, active: 60 })).toEqual(['quota'])
    expect(diagnose({ screen: NOTICE, active: 100 })).toEqual(['quota'])
  })

  // Its messages wait on the menu, and the spent model may not be the pane's.
  it('stays a stale limit menu while the menu is up', () => {
    expect(diagnose({ screen: MENU, own: 100 })).toEqual(['limit-menu'])
  })

  // Waiting for the reset alone would tell nobody, and the menu would stay up.
  it('needs the user on a menu with a paid row, and nothing is done about it', () => {
    const PAID = 'What now?\n❯ 1. Wait\n  2. Buy more credits\nEsc to cancel\n'
    const found = { problems: ['quota', 'resume-menu'], needsUser: ['resume-menu'], waiting: ['quota'], remedies: [] }
    expect(diagnosis({ screen: `${NOTICE}${PAID}`, status: 'awaiting', own: 100 })).toMatchObject(found)
    expect(diagnosis({ screen: PAID, status: 'awaiting', limitAt: 1 })).toMatchObject(found)
  })
})

describe('bringing a pane back', () => {
  it('uses the paths that own each fix: the account answer, the toolbar rebuild, the prompts\' own keys', () => {
    expect(rescue).toContain('await resolvePaneAccountMismatch(current)')
    expect(rescue).toContain('await resumePaneInPlace(current, { reason: ')
    expect(rescue).not.toContain('rebuildPaneViaResume(')
    expect(rescue).toContain('await paneClearUpdatePrompt(current)')
    expect(rescue).toContain('await answerWorkspaceTrust(current)')
    expect(rescue).toContain('await leaveLimitMenuAfterSwitch(current, true)')
  })

  it('resumes on the pane\'s own session, never another conversation', () => {
    expect(rescue).not.toMatch(/resumePaneInPlace\([^)]*sessionId/)
  })

  it('brings a finished pane back when the user keeps it', () => {
    expect(appSource).toContain('@keep="(id: string) => rescueFromPanel(id, { keep: true })"')
    expect(panelHandler).toContain("await rescuePane(paneId, 'manual', opts)")
  })

  it('leaves a finished pane and what only the user can fix alone', () => {
    expect(rescue).toContain("if (d.suggestClose) return { ...result, ok: true, reason: 'work-done' }")
    expect(rescue).toContain("const reason = d.needsUser.length ? 'needs-user'")
  })

  it('tells a resumed pane to carry on, with its missed messages, through the queue', () => {
    expect(rescue).toContain("result.done.includes('reopen') || result.done.includes('answer-dialog')")
    expect(rescue).toContain('missedMessagesHandoff(missed, resumed,')
    expect(rescue).toContain("messaging.sendMessage(NOTICE_SENDER, target.messagingName as string, text, { kind: 'notice'")
    expect(rescue).not.toContain('injectPane(')
    expect(rescue).toContain('rescueHandedMessages.add(m.key)')
  })

  it('hands on failed messages only, not ones still queued, not handed before', () => {
    expect(missed).toContain("m.status === 'failed'")
    expect(missed).toContain('!rescueHandedMessages.has(m.uid)')
    expect(missed).toContain('!waiting.has(')
  })

  it('keeps a record of every rescue that found something', () => {
    expect(rescue).toContain('if (!skipped && (result.problems.length || result.suggestClose)) recordPaneRescue(pane, result, trigger, opts.by)')
  })

  it('keeps no record of a watch round that found the pane locked or busy', () => {
    expect(rescue).toContain("const skipped = trigger === 'auto' && (result.reason === 'locked' || result.reason === 'busy')")
    expect(watch).toContain("if (result.reason === 'locked' || result.reason === 'busy') {\n          rescueAttempts.set(row.paneId, tries)")
    expect(record).toContain("backend.send('pane_rescue.record'")
  })
})

describe('the rescue watch', () => {
  it('runs on its own timer, every pane of the window, behind a setting that is on by default', () => {
    expect(appSource).toContain('_paneRescueTimer = window.setInterval(() => void sweepPanesForRescue(), RESCUE_SWEEP_MS)')
    expect(appSource).toContain('window.clearInterval(_paneRescueTimer)')
    expect(watch).toContain('settingsGet<boolean>(PANE_RESCUE_AUTO_SETTING_KEY, true) === false')
  })

  it('acts only on a finding that has stood a while, and backs off a pane that keeps stopping', () => {
    expect(watch).toContain('now - seen.since < RESCUE_SETTLE_MS')
    expect(watch).toContain('rescueAllowed(tries, now)')
    expect(watch).toContain("recordPaneRescue(pane, rescueOutcome(row, false, 'backed-off'), 'auto')")
  })

  // Review 12-09: the window rule alone let the watch try again every 30
  // minutes, and tell the chat each time.
  it('gives up on a pane for the rest of the episode once it backs off', () => {
    expect(watch).toContain('if (seen.backedOff) continue')
    expect(watch).toContain('seen.backedOff = true')
    expect(watch).toContain('rescueSeen.set(row.paneId, { key, since: now, told: false, backedOff: false })')
    expect(panelHandler).toContain('forgetRescueHistory(paneId)')
  })

  it('stops trying a pane that has no conversation to resume', () => {
    expect(watch).toContain("if (result.reason === 'not-resumable') Object.assign(seen, { backedOff: true, told: true })")
  })

  it('leaves alone a CLI the user ended, or one ended before the window opened', () => {
    expect(watch).toContain("if (row.problems.includes('exited') && (row.userEnded || rescueDeadAtLoad.has(row.paneId))) continue")
    expect(watch).toContain('for (const id of ended) if (!rescueSeenRunning.has(id)) rescueDeadAtLoad.add(id)')
  })

  it('turned off, brings nothing back and only tells what the user has to know', () => {
    expect(input).toContain('silentStart: !!ref?.silentStart')
    expect(watch).toContain('if (off && !panes.value.some((p) => paneRefs[p.id]?.silentStart || ')
    expect(watch).toContain('if (r.tellAlways) return [r]')
  })

  it('forgets what it saw when it is turned off', () => {
    expect(watch).toContain('rescueSeen.clear()')
  })

  it('tells the user once per episode about what only they can settle', () => {
    expect(watch).toContain('!seen.told')
    expect(watch).toContain("row.suggestClose ? 'work-done' : 'needs-user'")
  })
})

describe('handing over what a pane missed', () => {
  // A chat's or an MCP client's words stay marked as outside content when they
  // are repeated to the pane, as they were on first delivery.
  it('fences a missed message that no pane of the user sent', () => {
    expect(missed).toContain('external: !m.fromAgent || isChannelTarget(m.from)')
    // What the fence does to the text is pinned in lib/__tests__/paneRescue.test.ts.
  })
})

describe('screenshot report #22 (0.2.55)', () => {
  it('does not reuse a process-tree reading from before the CLI ended', () => {
    expect(gone).toContain("const ended = banner || raw === 'exited' || raw === 'error'")
    expect(gone).toContain('reuseRescueProbe(cached, ended, Date.now())')
    expect(gone).toContain('rescueProbeCache.set(pane.id, { at: Date.now(), ended, probe })')
  })

  it('says why a pane did not come back', () => {
    expect(panelHandler).toContain("if (!result.ok && result.reason !== 'needs-user')")
    expect(panelHandler).toContain('reason: i18n.global.t(rescueFailureKey(result.reason))')
  })
})

// 12-10 16:52: a stalled window got working panes reported as stopped, and a
// pump that restarts nothing was told as "brought back".
describe('a stalled window is not a stopped pane', () => {
  it('skips a round, and forgets what it saw, when the window itself stalled', () => {
    expect(watch).toContain('if (windowStalled(sinceLast, await rescuePingMs())) {')
    expect(watch).toContain('rescueWindowStallAt = Date.now()')
    expect(appSource).toContain("await backend.send('ping', {}, RESCUE_SLOW_PING_MS)")
  })

  it('counts a queue\'s wait from no earlier than the last stall', () => {
    expect(input).toContain('queuedWaitMs: oldest === null ? null : Date.now() - Math.max(oldest, rescueWindowStallAt)')
    expect(input).toContain('messaging.oldestQueuedAt(pane.id)')
  })

  it('asks the backend how long the PTY was quiet before restarting a hung pane', () => {
    expect(gone).toContain('probe?.output_idle_s')
    expect(input).toContain('ptyQuietMs: life.ptyQuietMs')
  })

  it.each([true, false])('tells once, ten minutes on, of messages waiting for a pane to take the picked conversation (watch on: %s)', async (on) => {
    const { code } = await transformWithEsbuild(`${watch}\n}\nreturn sweepPanesForRescue`, 'watch.ts', { loader: 'ts' })
    const recordPaneRescue = vi.fn()
    let now = 1_000_000_000
    const scope: Record<string, unknown> = {
      Date: { now: () => now }, rescueSweeping: false, rescueLastRoundAt: 0, rescueWindowStallAt: 0,
      settingsGet: () => on, PANE_RESCUE_AUTO_SETTING_KEY: 'k', RESCUE_SETTLE_MS: 60_000, RESCUE_NOT_SWITCHED_MS: 600_000,
      panes: { value: [{ id: 'p', realized: true }] },
      paneRefs: {}, messaging: { queuedCountFor: () => 1, pump: vi.fn() }, waitsForSessionChoice: () => true,
      windowStalled: () => false, rescuePingMs: async () => 0, recordPaneRescue, rescuePane: vi.fn(),
      scanPanesForRescue: async () => [{ paneId: 'p', problems: ['session-not-switched'], needsUser: ['session-not-switched'], remedies: [], suggestClose: false }],
      rescueSeen: new Map(), rescueSeenRunning: new Set(), rescueDeadAtLoad: new Set(), rescuePumpedAt: new Map(),
      rescueInFlight: new Set(), rescueAttempts: new Map(), rescueTold: new Map(), rescueTellDue,
      rescueIdentity: (p: { id: string }) => p.id, rescueOutcome: (r: object, _ok: boolean, reason: string) => ({ ...r, reason }),
      pipelineLog: vi.fn(),
    }
    const sweep = new Function(...Object.keys(scope), code)(...Object.values(scope)) as () => Promise<void>
    // Just picked, whatever its messages waited before that: not told.
    for (const at of [0, 300_000, 599_000]) { now = 1_000_000_000 + at; await sweep() }
    expect(recordPaneRescue).not.toHaveBeenCalled()
    for (const at of [600_000, 900_000]) { now = 1_000_000_000 + at; await sweep() }
    expect(recordPaneRescue).toHaveBeenCalledExactlyOnceWith(
      expect.anything(), expect.objectContaining({ needsUser: ['session-not-switched'], reason: 'needs-user' }), 'auto')
  })

  it('hands on the newer conversation only when there is one to take and nothing is lost by it', async () => {
    const { code } = await transformWithEsbuild(`${record}\n}\nreturn recordPaneRescue`, 'record.ts', { loader: 'ts' })
    const row = (session_id: string, current_went_on = false) => ({ session_id, last_at: 'T', current_went_on })
    const choice = (newer: object[], needsUser = ['session-choice']): unknown => {
      const send = vi.fn(async (_type: string, _payload: { newer_choice: unknown }) => ({}))
      const scope: Record<string, unknown> = {
        backend: { send }, namedProblems, paneRescueName: () => 'x', i18n: { global: { t: (k: string) => k } }, paneResumeSessionId: () => 'old',
        newerSessions: new Map(newer.length ? [['old', { pane_id: 'p', current: { session_id: 'old', last_at: 'T' }, newer }]] : []),
      }
      const run = new Function(...Object.keys(scope), code)(...Object.values(scope)) as (...args: unknown[]) => void
      run({ workspacePath: '/w', agentKey: 'claude' }, { paneId: 'p', problems: [], done: [], needsUser }, 'auto')
      return send.mock.calls[0][1].newer_choice
    }
    expect(choice([row('new')])).toEqual({ current: 'old', newer: 'new', last_at: 'T' })
    for (const newer of [[], [row('new'), row('newer')], [row('new', true)]]) expect(choice(newer)).toBeNull()
    expect(choice([row('new')], ['session-not-switched'])).toBeNull()
  })

  it('turned off, brings nothing back and tells only of messages waiting for the user to pick a conversation', async () => {
    const { code } = await transformWithEsbuild(`${watch}\n}\nreturn sweepPanesForRescue`, 'watch.ts', { loader: 'ts' })
    const row = (paneId: string, problems: string[], needsUser: string[], remedies: string[] = []) =>
      ({ paneId, problems, needsUser, remedies, suggestClose: false })
    const waiting = new Set(['choosing'])
    const recordPaneRescue = vi.fn()
    const rescuePane = vi.fn()
    const scanPanesForRescue = vi.fn(async () => [
      row('choosing', ['update-prompt', 'session-choice'], ['session-choice'], ['skip-update']),
      row('ended', ['exited'], [], ['reopen']),
      row('menu', ['resume-menu'], ['resume-menu']),
    ])
    const scope: Record<string, unknown> = {
      rescueSweeping: false, rescueLastRoundAt: 0, rescueWindowStallAt: 0,
      settingsGet: () => false, PANE_RESCUE_AUTO_SETTING_KEY: 'k', RESCUE_SETTLE_MS: 0,
      panes: { value: ['choosing', 'ended', 'menu'].map((id) => ({ id, realized: true })) },
      paneRefs: {}, messaging: { queuedCountFor: () => 1, pump: vi.fn() }, waitsForSessionChoice: (id: string) => waiting.has(id),
      windowStalled: () => false, rescuePingMs: async () => 0, scanPanesForRescue, recordPaneRescue, rescuePane,
      rescueSeen: new Map(), rescueSeenRunning: new Set(), rescueDeadAtLoad: new Set(), rescuePumpedAt: new Map(),
      rescueInFlight: new Set(), rescueAttempts: new Map(), rescueTold: new Map(), rescueTellDue,
      rescueIdentity: (p: { id: string }) => p.id, rescueOutcome: (r: object, _ok: boolean, reason: string) => ({ ...r, reason }),
      pipelineLog: vi.fn(),
    }
    const sweep = new Function(...Object.keys(scope), code)(...Object.values(scope)) as () => Promise<void>
    for (let i = 0; i < 3; i++) await sweep()
    expect(rescuePane).not.toHaveBeenCalled()
    expect(recordPaneRescue).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ id: 'choosing' }), expect.objectContaining({ needsUser: ['session-choice'], reason: 'needs-user' }), 'auto')
    waiting.clear()
    await sweep()
    expect(scanPanesForRescue).toHaveBeenCalledTimes(3)
  })

  it('turned off, tells both a pane waiting for its conversation and a silent one', async () => {
    const { code } = await transformWithEsbuild(`${watch}\n}\nreturn sweepPanesForRescue`, 'watch.ts', { loader: 'ts' })
    const row = (paneId: string, problem: string, tellAlways?: boolean) =>
      ({ paneId, problems: [problem], needsUser: [problem], remedies: [], suggestClose: false, tellAlways })
    const recordPaneRescue = vi.fn()
    const scope: Record<string, unknown> = {
      rescueSweeping: false, rescueLastRoundAt: 0, rescueWindowStallAt: 0,
      settingsGet: () => false, PANE_RESCUE_AUTO_SETTING_KEY: 'k', RESCUE_SETTLE_MS: 0,
      panes: { value: ['choosing', 'silent', 'menu'].map((id) => ({ id, realized: true })) },
      paneRefs: { silent: { silentStart: true } }, messaging: { queuedCountFor: () => 0, pump: vi.fn() }, waitsForSessionChoice: () => false,
      windowStalled: () => false, rescuePingMs: async () => 0, recordPaneRescue, rescuePane: vi.fn(),
      scanPanesForRescue: async () => [row('choosing', 'session-choice'), row('silent', 'hung-busy', true), row('menu', 'resume-menu')],
      rescueSeen: new Map(), rescueSeenRunning: new Set(), rescueDeadAtLoad: new Set(), rescuePumpedAt: new Map(),
      rescueInFlight: new Set(), rescueAttempts: new Map(), rescueTold: new Map(), rescueTellDue,
      rescueIdentity: (p: { id: string }) => p.id, rescueOutcome: (r: object, _ok: boolean, reason: string) => ({ ...r, reason }),
      pipelineLog: vi.fn(),
    }
    const sweep = new Function(...Object.keys(scope), code)(...Object.values(scope)) as () => Promise<void>
    for (let i = 0; i < 3; i++) await sweep()
    expect(recordPaneRescue.mock.calls.map(([p]) => (p as { id: string }).id)).toEqual(['choosing', 'silent'])
  })

  it('pumps a stuck queue without a notice, and tells only one the pump did not move', () => {
    expect(watch).toContain("row.remedies.length === 1 && row.remedies[0] === 'pump'")
    expect(watch).toContain('now - pumpedAt >= RESCUE_PUMP_GIVE_UP_MS')
    expect(watch).toContain("recordPaneRescue(pane, rescueOutcome(row, false, 'queue-not-moving'), 'auto')")
  })
})
