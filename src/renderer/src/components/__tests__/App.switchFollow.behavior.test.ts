// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick, reactive, ref, watch } from 'vue'
import {
  createSwitchRestartCoalescer,
  orderSwitchRestarts,
  restartPaneForAccountSwitch,
  screenShowsLimit,
  switchMovesPane,
  waitForSwitchRestartSlot,
} from '../../lib/accountSwitchRestart'
import { createAccountSwitchQueue } from '../../lib/accountSwitchQueue'
import { createPaneContinueRegistry } from '../../lib/paneContinueRegistry'
import { createSwitchPendingHolds } from '../../lib/switchPendingHolds'
import { createSwitchPendingPanes } from '../../lib/switchPendingPanes'
import { QUOTA_READING_VETO, detectUsageLimit } from '../../lib/cliUsageLimit'
import { switchContinueText } from '../../lib/loopFailoverResume'
import { accountUsageFor } from '../../composables/useUsage'
import { forcedRestartAgentKey, runAccountRestartBatch } from '../../composables/useCliProfiles'
import { askedByFormerRun, asksQuestionMenu } from '../../lib/paneAnswerKeys'
import { claudeComposerText } from '../../lib/claudeComposer'
import { VENDORS_WITHOUT_TURN_END, activityShowsTurn, consumedDeliveryInFlight, isInjectedMessageText, quietTurnInFlight } from '../../lib/agentMessaging'
import { reclaimDraftHeld } from '../../lib/idleReclaim'
import { leftoverStash } from '../../lib/leftoverStash'
import { richPaneState } from '../../lib/richPaneState'
import { leftoverToast } from '../../lib/leftoverToast'
import { readComposerLine } from '../../lib/richComposerReaders'
import { createSwitchConversations } from '../../lib/switchConversations'
import { workspaceBasename } from '../../lib/workspaceAlias'
import { createUnreadReplies, UNREAD_REPLY_WAIT_MS } from '../../lib/unreadReplies'
import { createMessagingTurnGate } from '../../lib/cliCoordination'
import { collectTurnMessages, isChannelTarget, parseMessages, type TurnMsgItem } from '../../lib/agentMessaging'
import { boxHoldsUnsent, createCarriedDrafts, draftOfPanes, readCarriedDraft, rebuiltPaneText, switchCarryText, withOwedCarry } from '../../lib/switchCarryOver'
import { screenShowsLimitMenu, screenShowsUserDialog } from '../../lib/claudeLimitMenu'
import { resumeMenuAutoOption } from '../../lib/resumeMenuAuto'
import { paneBusyForRebuild } from '../../platform/plugin-shell/lib/resume-command'
import { runFollowSwitchBatch } from '../../lib/accountFollowSwitch'

// 12-25: an account switch the user made (window or chat) reached only the
// panes that happened to be free; the rest were tried once and forgotten. The
// real App functions run here against a simulated pane: its badge, the text in
// its input box, its background tasks, and a rebuild that refuses what the
// real one refuses.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const NAMES = [
  'restartAgentPanes', 'switchRestartRound', 'trackSwitchRestart', 'paneLimitOnScreen', 'paneOwnReading',
  'paneQuotaReading', 'accountSwitchBusy', 'paneIsDead', 'logSwitchPane', 'panesOnCli', 'paneBackgroundTaskIds', 'paneHasBackgroundTasks',
  'switchNeedsUser', 'userDialogShown', 'injectUnlessDialog', 'paneContinueState', 'dropWaitingContinue', 'switchPaneWaits', 'switchMayForce', 'switchPendingChip', 'pressSwitchPending',
  'switchHoldsDraft', 'switchQuestionOpen', 'paneDraftHeldForReclaim', 'switchLeftBehind', 'newPanesStartOnKey', 'onKeyForNewPanes', 'followPanesLeftBehind', 'limitMenuShown', 'switchQuietTurn', 'noteTurnActivity', 'paneQuietTurnInFlight', 'watchNewerConversationsSettled',
  'switchDraft', 'writingInBox', 'partlySentFromBox', 'unsentOnCli', 'switchAsksQuestion', 'switchTurnRefused', 'parkedOnResumeMenu', 'switchStaysPut', 'switchMovesNow', 'switchTurnOpen', 'takeSwitchCarry', 'restoreSwitchCarry', 'paneTakesDraft', 'keepCarriedDraft', 'rebuildCarrying', 'switchPaneResult', 'switchPanesWaiting',
  'sendUnreadReplies', 'logKeptReplies', 'onTurnCompleteForMessaging', 'replyRecipient',
]

function compile(code: string): string {
  return ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
}

/** The named App functions; one App.vue does not have is left out, so the
 *  file also runs against the version before this change. */
function appFunctions(scope: Record<string, unknown>, names = NAMES) {
  const selected = ast.statements.filter((n): n is ts.FunctionDeclaration => ts.isFunctionDeclaration(n) && names.includes(n.name?.text ?? ''))
  const js = compile(selected.map((n) => n.getText(ast)).join('\n'))
  return new Function(...Object.keys(scope), `${js}\nreturn { ${selected.map((n) => n.name!.text).join(',')} }`)(...Object.values(scope)) as Record<string, (...args: any[]) => any>
}

function switchBroadcast(given: Record<string, unknown>) {
  // Every flag here was lit by the pane's own words, never by its account's reading alone.
  const scope = { limitOnlyRead: () => false, ...given }
  const registration = ast.statements.find((n) => ts.isExpressionStatement(n) && n.getText(ast).startsWith("backend.on('cli_profiles.changed'")) as ts.ExpressionStatement
  const callback = (registration.expression as ts.CallExpression).arguments[1]
  return new Function(...Object.keys(scope), `${compile(`const handler = ${callback.getText(ast)}`)}\nreturn handler`)(...Object.values(scope)) as (ev: unknown) => void
}

interface Term {
  turn?: boolean
  background?: boolean
  /** 30 minutes without activity: the badge no longer counts background work. */
  quiet?: boolean
  draft?: boolean
  /** What its input box shows instead of the typed text. */
  shows?: string
  /** Opening its replacement fails this many times, the old process gone. */
  opensFail?: number
  /** No reader for its input box: only the tracked keys tell of the draft. */
  unread?: boolean
  awaiting?: boolean
  /** A choice asked in the middle of a turn ('open'), or a question its
   *  finished turn ended with ('asked'). */
  question?: 'open' | 'asked'
  stopped?: boolean
  mismatch?: boolean
  /** What the next rebuilds answer, in order; 'throw' throws. */
  fails?: string[]
  alwaysFails?: string
  /** A failed rebuild had already ended the old process. */
  closes?: boolean
  dead?: boolean
  noSession?: boolean
  fixed?: boolean
  atLimit?: boolean
  /** Its screen shows the limit's own menu, which reads awaiting. */
  menu?: boolean
  /** On that menu, its badge still reads running. */
  menuRunning?: boolean
  /** On a dialog its badge does not show: it reads idle. */
  dialog?: boolean
  /** What its screen shows, word for word. */
  screen?: string
  /** Navide opened it, not the user. */
  byNavide?: boolean
  profileId?: string
  /** An automatic switch still waits for it (useQuotaFailover). */
  held?: boolean
  /** Its screen shows the limit sentence alone. */
  sentence?: boolean
  /** A newer conversation goes on without it: no automatic rebuild takes it. */
  newer?: boolean
  /** What happens on the pane while its rebuild reads the conversation. */
  meanwhile?: () => void
  /** What the backend says of a newer conversation; null: nothing. */
  asked?: boolean | null
  /** On a copy it has no name for yet: this many lookups go unanswered. */
  unanswered?: number
  lastKeyAt?: number
  /** Its CLI's last sign of work. */
  activeAt?: number
  /** A slash command or the like, with no turn after it. */
  nudgedAt?: number
  /** When its last turn ended. */
  endedAt?: number
  /** In a turn that prints nothing: the badge reads idle. */
  still?: boolean
}

const START = 1_800_000_000_000
const name = (id: string): string => id.split('~')[0]
const TYPED = 'half a line I typed'
const LIMIT_MENU = [
  "You've hit your limit · resets 4pm (Asia/Taipei)",
  'What do you want to do?',
  '❯ 1. Stop and wait for limit to reset',
  '  2. Wait here, then continue automatically at 4pm',
  '  3. Switch to usage credits',
  'Enter to confirm · Esc to cancel',
].join('\n')
const RULE = '─'.repeat(40)
const RESUME_MENU = [
  ' This session is 12h 3m old and 354.4k tokens.',
  ' Resuming the full session uses a lot of your usage limits. Resuming from a summary uses less.',
  ' ❯ 1. Resume from summary (instant, recommended)',
  '   2. Resume full session as-is',
  "   3. Don't ask me again",
  ' Enter to confirm · Esc to cancel',
].join('\n')

function harness(terms: Record<string, Term>, opts: { slots?: boolean; confirm?: () => boolean; sends?: boolean; newPanesOn?: string } = {}) {
  let live = 'a'
  let n = 0
  const panes = ref(Object.entries(terms).map(([id, t]) => ({
    id, agentKey: 'claude', agentLabel: 'Claude', messagingName: id, realized: true, profileId: t.profileId ?? 'a', workspacePath: '/ws/one',
    usageLimitAt: t.atLimit ? START : null, usageLimitUntil: t.atLimit ? START + 1 : null,
    sessionDriftNotice: t.newer,
  })))
  const display = (id: string): string => {
    const t = terms[name(id)]
    if (t.dead) return 'exited'
    if (t.stopped) return 'stopped'
    if (t.awaiting || t.question || t.menu) return 'awaiting'
    return (t.turn && !t.still) || t.menuRunning || (t.background && !t.quiet) ? 'running' : 'idle'
  }
  const hold = (id: string, o: { ignoreTyping?: boolean } = {}): string | null => {
    const t = terms[name(id)]
    if (t.stopped || t.awaiting || t.menu || t.mismatch) return 'not-ready'
    // A question passes the gate, and a turn quiet for two minutes no longer counts.
    if (t.question === 'open' && Date.now() - START < 120_000) return 'mid-turn'
    return t.draft && !o.ignoreTyping && !(t.unread && Date.now() - START >= 60_000) ? 'composer'
      : t.menuRunning ? 'mid-turn'
      : t.turn && !(t.still && Date.now() - (t.activeAt ?? START) >= 120_000) ? 'mid-turn'
      : Date.now() - (t.nudgedAt ?? 0) < 120_000 ? 'mid-turn' : null
  }
  const paneRefs = new Proxy({}, {
    get: (_t, id) => typeof id === 'string' && terms[name(id)] ? {
      sessionId: `term-${id}`, displayStatus: display(id), status: 'running', liveStatus: terms[name(id)].turn ? 'running' : 'idle',
      // Stops counting a minute after the last key; the typed text does not go away.
      hasDraft: !!terms[name(id)].draft && Date.now() - START < 60_000, lastUserKeyAt: terms[name(id)].lastKeyAt ?? (terms[name(id)].draft ? START : 0),
      draftText: () => (terms[name(id)].draft ? TYPED : ''), hasTrackedBackgroundTasks: () => !!terms[name(id)].background,
      awaitingKind: terms[name(id)].question === 'asked' ? 'question' : display(id) === 'awaiting' ? 'permission' : null,
      awaitingHeld: () => ({ since: 0, key: terms[name(id)].question === 'open' ? 'AskUserQuestion' : '' }),
      unsentPrompt: () => (terms[name(id)].draft ? TYPED : ''),
      trackedBackgroundTaskIds: () => (terms[name(id)].background ? [`task-${name(id)}`] : []),
      insertText: (text: string, o?: { byNavide?: boolean }) => { if (o?.byNavide) put.push([name(id), text]); return true },
    } : undefined,
  })
  const put: Array<[string, string]> = []
  const tries: Array<{ pane: string; at: number; forced: boolean }> = []
  /** `onLogin`: it said so, and gets no key chosen for new panes. */
  const moved: Array<{ pane: string; to: string; at: number; onLogin: boolean; reason?: string }> = []
  // The refusals of the real rebuildPaneViaResume, in its order.
  const byUser: Array<boolean | undefined> = []
  const rebuildPaneViaResume = async (id: string, o: { profileId?: string; reopenReason?: string; forceWhenRunning?: boolean; byUser?: boolean; heldBeforeKill?: () => boolean; onReplaced?: (id: string) => void }) => {
    const t = terms[name(id)]
    if (!panes.value.some((p) => p.id === id)) return 'missing-pane'
    if (display(id) === 'running' && !o.forceWhenRunning) return 'busy'
    byUser.push(o.byUser)
    tries.push({ pane: name(id), at: Date.now() - START, forced: !!o.forceWhenRunning })
    const fail = t.fails?.shift() ?? t.alwaysFails
    if (fail && t.closes) t.dead = true
    if (fail === 'throw') throw new Error('boom')
    if (fail) return fail
    if (!t.dead && panes.value.find((p) => p.id === id)?.sessionDriftNotice) return 'session-drifted'
    t.meanwhile?.()
    if (!o.forceWhenRunning && hold(id) !== null) return 'busy'
    if (o.heldBeforeKill?.()) return 'busy'
    if (t.opensFail) {
      t.opensFail--
      Object.assign(t, { dead: true, background: false, turn: false, draft: false, question: undefined })
      return 'spawn-failed'
    }
    Object.assign(t, { dead: false },  { background: false, turn: false, draft: false, awaiting: false, menu: false, question: undefined, stopped: false, screen: undefined })
    const next = `${name(id)}~${++n}`
    panes.value = panes.value.map((p) => (p.id === id ? { ...p, id: next, formerPaneIds: [id], profileId: live } : p))
    for (const [who, held] of names) if (held === id) names.set(who, next)
    moved.push({ pane: name(id), to: live, at: Date.now() - START, onLogin: o.profileId === '', reason: o.reopenReason })
    conversations.rekey(id, next)
    unreadReplies.rekey(id, next)
    turnTextGate.rekey?.(id, next)
    if (cutBackground.has(id)) cutBackground.set(next, cutBackground.get(id)!)
    cutBackground.delete(id)
    continues.rekey(id, next, Date.now())
    o.onReplaced?.(next)
    return undefined
  }
  const send = vi.fn(async (_type: string, _payload: Record<string, any>) => ({}))
  const toast = vi.fn()
  const confirm = vi.fn(async () => opts.confirm?.() ?? true)
  const attention = vi.fn()
  const openNewerCard = vi.fn()
  const holds = createSwitchPendingHolds()
  const conversations = createSwitchConversations()
  const continues = createPaneContinueRegistry()
  /** With `sends`, what App.vue's own armPaneContinue typed into the panes. */
  const sent: Array<[string, string]> = []
  const queue = createAccountSwitchQueue()
  const newerSessions = new Map<string, { follows?: boolean }>()
  /** The panes other panes are written to by name, by id. */
  const names = new Map([['boss', 'boss-pane']])
  const unreadReplies = createUnreadReplies((to, was) => fns.replyRecipient(to, was))
  const cutBackground = new Map<string, string[]>()
  const turnTextGate: { rekey?: (from: string, to: string) => void } = createMessagingTurnGate(START)
  /** What reached other panes: from, to, words, and whether the sender was restarted by then. */
  const replies: Array<[string, string, string, boolean]> = []
  /** What the messages panel lists as kept back: from, to, words, state. */
  const listed: Array<[string, string, string, string]> = []
  /** From when on a row counts as that same message, for each of `listed`. */
  const listedSince: number[] = []
  const paneTurnStartedAt = new Map<string, number>()
  /** Those it withdraws, as they go out after all: from, to, words. */
  const withdrawn: Array<[string, string, string]> = []
  let fns: Record<string, (...args: any[]) => any> = {}
  const pending = createSwitchPendingPanes({ log: (...a) => fns.logSwitchPane(...a), attention })
  const scope: Record<string, unknown> = {
    openNewerCard, panes, paneRefs, rebuildPaneViaResume, switchPending: pending, switchPendingHolds: holds, accountSwitchQueue: queue,
    paneNeedsAccountRestart: (p: { id: string }) => !terms[name(p.id)].noSession,
    paneCanRebuild: (p: { id: string }) => !terms[name(p.id)].noSession,
    accountFollow: { has: (id: string) => !terms[name(id)].fixed },
    switchMovesPane, FOLLOW_SWITCH_AGENT: 'claude', DEFAULT_SLOT_ID: '__default__',
    paneBusyForRebuild, messagingHoldKey: hold,
    countPanesBusyForRebuild: (ids: string[]) => ids.filter((id) => display(id) === 'running').length,
    pipelineLog: () => {}, paneResumeSessionId: () => 'sess', runAccountRestartBatch, restartPaneForAccountSwitch,
    waitForSwitchRestartSlot: opts.slots ? waitForSwitchRestartSlot : async () => {},
    // A pane counts as coming back for five seconds.
    switchRestartSlotDeps: {
      settling: () => moved.filter((m) => Date.now() - START - m.at < 5_000).length,
      now: Date.now,
      sleep: (ms: number) => new Promise((r) => setTimeout(r, ms)),
    },
    announceSwitchInterrupted: vi.fn(), carryLimitDismissal: vi.fn(),
    armPaneContinue: vi.fn((id: string, text: string) => { if (opts.sends) appFunctions({ ...scope, ...fns }, ['armPaneContinue']).armPaneContinue(id, text) }),
    paneContinueTimer: { id: null }, loopFailoverResumeArmed: new Map(), loopResumeSending: new Set(), LOOP_LIMIT_POLL_MS: 5000, acquireInjectionSlot: async () => {}, releaseInjectionSlot: () => {},
    injectPane: async (id: string, text: string) => { sent.push([name(id), text]); return true },
    announceResumedFromLimit: vi.fn(),
    carriedLimitDismissals: new Map(), switchContinueText, promptSafeAccountName: () => 'Account',
    cliProfilesApi: {
      defaultProfileId: () => live, loaded: ref(true), newPaneProfileId: () => opts.newPanesOn ?? live,
      profilesForAgent: () => [{ id: 'a' }, { id: 'b' }, { id: 'key', authKind: 'api-key' }],
    },
    accountLabel: (_api: unknown, _agent: string, id: string) => `Account ${id}`,
    notifyRestore: { toast, confirm }, i18n: { global: { t: (k: string) => k } },
    switchRestartedAt: new Map(), switchRestartStartedAt: new Map(), terminalTwins: () => [], joinedToTwin: () => false, leftByTwin: () => false, paneContinues: continues,
    paneOnPaidLimitMenu: () => false,
    screenShowsLimitMenu, screenShowsUserDialog, resumeMenuAutoOption, openedByNavide: { has: (id: string) => !!terms[name(id)].byNavide }, AWAITING_SCREEN_LINES: 25, boxHoldsUnsent, withOwedCarry,
    paneVisibleScreen: (id: string) => terms[name(id)].screen ?? (terms[name(id)].dialog ? ' Pick one\n ❯ 1. This\n   2. That\n Enter to confirm · Esc to cancel' : terms[name(id)].menu || terms[name(id)].menuRunning ? LIMIT_MENU : terms[name(id)].sentence ? LIMIT_MENU.split('\n')[0] : terms[name(id)].draft && !terms[name(id)].unread ? `${RULE}\n❯ ${terms[name(id)].shows ?? TYPED}\n${RULE}` : ''),
    paneScreenAgentKey: () => 'claude', paneNavideTypedLast: () => false, claudeComposerText, reclaimDraftHeld,
    paneLastActiveAt: { get: (id: string) => terms[name(id)].nudgedAt ?? terms[name(id)].activeAt ?? (terms[name(id)].question ? START : 0) },
    paneTurnActiveAt: { get: (id: string) => terms[name(id)].activeAt ?? 0 },
    paneTurnCompleteAt: { get: (id: string) => terms[name(id)].endedAt ?? (terms[name(id)].question === 'asked' ? START + 1 : 0) },
    VENDORS_WITHOUT_TURN_END, consumedDeliveryInFlight, quietTurnInFlight,
    paneTurnInterruptedAt: new Map(), paneConsumedDelivery: new Map(), paneLoggedTurnEndAt: new Map(),
    // Every flag here was lit by the pane's own words, never by its account's reading alone.
    limitOnlyRead: () => false,
    screenShowsLimit, detectUsageLimit, QUOTA_READING_VETO, accountUsageFor, orderSwitchRestarts,
    useChannels: () => ({ bindingFor: () => null }), backend: { send },
    messaging: { logKeptReply: (from: string, r: { to: string; text: string; state: string }, since: number) => { listedSince.push(since); listed.push([name(from), r.to, r.text, r.state]) }, withdrawKeptReplies: (from: string, sent: Array<{ target: string; content: string }>) => { for (const s of sent) if (listed.some((l) => l[0] === name(from) && l[1] === s.target && l[2] === s.content)) withdrawn.push([name(from), s.target, s.content]) }, paneIdOf: (who: string) => names.get(who) ?? null, queuedCountFor: () => 0, pump: () => {}, sendMessage: (from: string, to: string, text: string) => { replies.push([name(from), to, text, moved.some((m) => m.pane === name(from))]) } },
    TYPING_HOLD_MS: 4000, asksQuestionMenu, readComposerLine, draftOfPanes, readCarriedDraft, switchCarryText, leftoverStash, leftoverToast, richPaneState,
    carriedDrafts: createCarriedDrafts(), carriedDraftTimer: null, switchCutBackground: cutBackground, unrestoredCarries: new Map(),
    switchConversations: conversations, paneContinueTold: new Map(), newerSessions,
    unreadReplies, paneTurnStartedAt, sleep: (ms: number) => new Promise((r) => setTimeout(r, ms)),
    turnTextGate, TURN_TEXT_REPLAY_TOLERANCE_MS: 60_000,
    workspaceBasename, parseMessages, isBroadcastTarget: () => false, isChannelTarget, collectTurnMessages,
    settleSpawnReport: () => {}, handleSpawnRequestsForTurn: async () => {},
    newerLeftBehind: async (p: { id: string; sessionDriftNotice?: boolean }) => {
      if ((terms[name(p.id)].unanswered ?? 0) > 0) {
        terms[name(p.id)].unanswered!--
        conversations.note(p.id, 'sess', null)
        return true
      }
      const asked = terms[name(p.id)].asked === undefined ? false : terms[name(p.id)].asked!
      if (asked) p.sessionDriftNotice = true
      conversations.note(p.id, 'sess', asked)
      return !!asked
    },
    // The switch broadcast's own.
    paneRecoveryTargets: (s: { paneIds?: Set<string> }) => panes.value.filter((p) => !s.paneIds || s.paneIds.has(p.id)), watch, paneRecoveryTimers: new Map(),
    noteAccountSwitchStart: () => {}, schedulePaneRecoveryCheck: vi.fn(), verifiedHotSwitchedPanes: () => undefined,
    quotaFailover: { agentHasActiveTransaction: () => false, paneAwaitsSwitch: (id: string) => !!terms[name(id)].held }, forcedRestartAgentKey, harvestedLogins: () => [],
    clearPaneUsageLimits: () => { for (const p of panes.value) { p.usageLimitAt = null; p.usageLimitUntil = null } },
  }
  scope.switchRestartCoalescer = createSwitchRestartCoalescer((agentKey, req) => fns.switchRestartRound(agentKey, req))
  fns = appFunctions(scope)
  const broadcast = switchBroadcast({ ...scope, ...fns })
  const pane = (of: string) => panes.value.find((p) => name(p.id) === of)!
  return {
    openNewerCard, terms, panes, tries, byUser, moved, put, sent, continues, toast, confirm, send, holds, queue, pending, attention, scope, fns, pane, newerSessions, unreadReplies, replies, listed, listedSince, paneTurnStartedAt, withdrawn, names,
    state: (of: string) => pending.get(pane(of).id)?.state,
    chip: (of: string) => fns.switchPendingChip(pane(of)) as { state: string; account: string; press: () => void } | undefined,
    switchTo: async (to: string, ev: Record<string, unknown> = {}) => {
      live = to
      broadcast({ reason: 'set_default', agent_key: 'claude', forced: true, defaults: { claude: to }, ...ev })
      await vi.advanceTimersByTimeAsync(10)
    },
    /** The last text a pane was told, by its name. */
    told: (of: string) => vi.mocked(scope.armPaneContinue as (id: string, text: string) => void).mock.calls.filter(([id]) => name(id) === of).at(-1)?.[1],
    lines: () => send.mock.calls.filter(([type]) => type === 'project.log_event').map(([, payload]) => payload),
  }
}

const MINUTE = 60_000
const pass = (ms: number) => vi.advanceTimersByTimeAsync(ms)

beforeEach(() => { leftoverStash.reset(); for (const id of ['p', 'idle']) richPaneState.forget(id); vi.useFakeTimers(); vi.setSystemTime(START) })
afterEach(() => { vi.useRealTimers() })

describe('a pane at work when the user switches', () => {
  it('is listed, keeps its turn, and moves once the turn is over', async () => {
    const h = harness({ p: { turn: true } })
    await h.switchTo('b')
    expect(h.state('p')).toBe('waiting-turn')
    await pass(10 * MINUTE)
    expect(h.moved).toEqual([])
    h.terms.p.turn = false
    await pass(2_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.state('p')).toBeUndefined()
    expect(h.holds.has(h.pane('p').id)).toBe(false)
  })
})

describe('a pane the switch closed, a newer conversation there by the next try', () => {
  it('is opened all the same, badged and not called done', async () => {
    const h = harness({ p: { opensFail: 1 } })
    await h.switchTo('b')
    expect([h.terms.p.dead, h.moved]).toEqual([true, []])
    h.terms.p.asked = true
    await pass(MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: false, conversation: 'newer' })
  })
})

describe('a pane in a turn that prints nothing', () => {
  const quiet = (): Term => ({ turn: true, still: true, activeAt: START })

  // The user's own switch, and one nobody at the window made.
  it.each([{ forced: true }, { forced: false }])('keeps it past the two minutes the message gate counts, and moves once it ends (%j)', async (ev) => {
    const h = harness({ p: quiet() })
    await h.switchTo('b', ev)
    if (!ev.forced) h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' })
    await pass(20 * MINUTE)
    expect(h.moved).toEqual([])
    expect(h.terms.p.turn).toBe(true)
    expect(h.chip('p')).toMatchObject({ state: 'waiting-turn' })
    Object.assign(h.terms.p, { turn: false, endedAt: Date.now() })
    await pass(2_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('already silent for minutes when the switch comes, keeps it too', async () => {
    const h = harness({ p: { ...quiet(), activeAt: START - 5 * MINUTE } })
    await h.switchTo('b')
    await pass(10 * MINUTE)
    expect(h.moved).toEqual([])
  })

  it('whose end was never reported, moves half an hour after its last sign of work', async () => {
    const h = harness({ p: { activeAt: START } })
    await h.switchTo('b')
    await pass(29 * MINUTE)
    expect(h.moved).toEqual([])
    await pass(2 * MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  // The limit ended that turn, but nothing told of its end.
  it.each([true, false])('stopped at its usage limit in it, moves at once and carries on (switched by the user: %s)', async (forced) => {
    const h = harness({ p: { atLimit: true, sentence: true, activeAt: START } })
    await h.switchTo('b', { forced })
    if (!forced) h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' })
    await pass(10)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.told('p')).toBe(switchContinueText('Account', (key) => key))
  })

  it('is not what a slash command in a pane at rest leaves: that one moves within minutes', async () => {
    const h = harness({ p: { nudgedAt: START }, limited: { atLimit: true, nudgedAt: START + 5 } })
    await h.switchTo('b')
    expect(h.moved.map((m) => m.pane)).toEqual(['limited'])
    await pass(3 * MINUTE)
    expect(h.moved.map((m) => m.pane)).toEqual(['limited', 'p'])
  })

  it('is told from the activity events of the pane', () => {
    expect(source).toContain('paneLastActiveAt.set(ev.pane_id, Date.now())\n      noteTurnActivity(ev.pane_id, ev)\n')
    const [active, shown, ended, interrupted] = [new Map([['p', 0]]), new Map<string, number>(), new Map([['p', 10]]), new Map<string, number>()]
    const { noteTurnActivity } = appFunctions({
      paneLastActiveAt: active, paneTurnActiveAt: shown, paneTurnCompleteAt: ended, paneTurnInterruptedAt: interrupted, activityShowsTurn, panes: { value: [] },
    })
    const at = (ms: number, detail: string, text = ''): number | undefined => {
      active.set('p', ms)
      noteTurnActivity('p', { detail, text })
      return shown.get('p')
    }
    for (const detail of ['user', 'background:end', 'hook:subagent_stop']) expect(at(20, detail, detail === 'background:end' ? 'task' : '')).toBeUndefined()
    // A prompt opens a turn, and a tool's result, a record without text too, goes on with it.
    expect(at(30, 'user', 'do it')).toBe(30)
    expect(at(40, 'user')).toBe(40)
    ended.set('p', 50)
    expect(at(60, 'user')).toBe(40)
    // A slash command that does start one shows by what the agent does next.
    expect(at(70, 'assistant')).toBe(70)
    interrupted.set('p', 70)
    expect(at(80, 'user')).toBe(70)
  })

  it('stopped by the user in it, moves at once as before', async () => {
    const h = harness({ p: { stopped: true, activeAt: START } })
    await h.switchTo('b')
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })
})

describe('a pane with only background work left', () => {
  // Work in the background reports activity after the turn's end as well.
  it('that is still active, can be let go with "switch now" as before', async () => {
    const h = harness({ p: { background: true, activeAt: START } })
    await h.switchTo('b')
    expect(h.state('p')).toBe('background')
    h.chip('p')!.press()
    await pass(2_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  // The window's own switch and a chat button's: neither is `unattended`.
  it.each([{}, { unattended: false }])('is not restarted, not after the badge stops counting the work either (%j)', async (ev) => {
    const h = harness({ p: { background: true } })
    await h.switchTo('b', ev)
    expect(h.state('p')).toBe('background')
    await pass(31 * MINUTE)
    h.terms.p.quiet = true
    await pass(10 * MINUTE)
    expect(h.moved).toEqual([])
    expect(h.terms.p.background).toBe(true)
    expect(h.chip('p')).toMatchObject({ state: 'background', account: 'Account b' })
    // Told once, not at every look.
    expect(h.attention.mock.calls).toEqual([[1, 'claude', 'b']])
  })

  it('with the badge already quiet when the switch comes, is not restarted either', async () => {
    const h = harness({ p: { background: true, quiet: true } })
    await h.switchTo('b')
    await pass(5 * MINUTE)
    expect(h.moved).toEqual([])
    expect(h.state('p')).toBe('background')
  })

  it('moves when the work ends', async () => {
    const h = harness({ p: { background: true } })
    await h.switchTo('b')
    h.terms.p.background = false
    await pass(2_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('left behind by the automatic switch on the limit menu, waits for that work, not for a turn', async () => {
    const h = harness({ menu: { background: true, menuRunning: true, held: true }, turn: { background: true, turn: true, held: true } })
    await h.switchTo('b', { forced: false })
    expect(h.chip('menu')).toMatchObject({ state: 'background' })
    expect(h.chip('turn')).toMatchObject({ state: 'waiting-turn' })
    // Pressed and confirmed, it moves, though its badge still reads running.
    h.chip('menu')!.press()
    await pass(2_000)
    expect(h.confirm).toHaveBeenCalledTimes(1)
    expect(h.moved).toMatchObject([{ pane: 'menu', to: 'b' }])
  })

  it('on the limit menu, is not moved over text typed before the user confirmed', async () => {
    const h = harness({ p: { background: true, menuRunning: true, held: true } }, { confirm: () => { h.terms.p.draft = true; return true } })
    await h.switchTo('b', { forced: false })
    h.chip('p')!.press()
    await pass(MINUTE)
    expect(h.moved).toEqual([])
  })

  it('moves alone when the user presses "switch now"', async () => {
    const h = harness({ p: { background: true }, q: { background: true } })
    await h.switchTo('b')
    h.chip('p')!.press()
    await pass(2_000)
    expect(h.confirm).toHaveBeenCalledTimes(1)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.state('q')).toBe('background')
  })

  it('stays when the user presses it and then says no', async () => {
    const h = harness({ p: { background: true } }, { confirm: () => false })
    await h.switchTo('b')
    h.chip('p')!.press()
    await pass(MINUTE)
    expect(h.moved).toEqual([])
  })

  it('pressed after a new turn began, waits for that turn and then moves', async () => {
    const h = harness({ p: { background: true } })
    await h.switchTo('b')
    const chip = h.chip('p')!
    h.terms.p.turn = true
    chip.press()
    await pass(MINUTE)
    expect(h.moved).toEqual([])
    expect(h.state('p')).toBe('waiting-turn')
    h.terms.p.turn = false
    await pass(2_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('is let go when the user switches back before it ever left', async () => {
    const h = harness({ p: { background: true } })
    await h.switchTo('b')
    await h.switchTo('a')
    expect(h.state('p')).toBeUndefined()
    await pass(5 * MINUTE)
    expect(h.moved).toEqual([])
    expect(h.holds.has('p')).toBe(false)
  })
})

describe('a pane only the user can free', () => {
  // A permission, trust, sign-in or payment prompt is theirs to answer.
  it.each(['awaiting', 'mismatch'] as const)('is not restarted over %s, and moves by itself afterwards', async (what) => {
    const h = harness({ p: { [what]: true } })
    await h.switchTo('b')
    await pass(5 * MINUTE)
    expect(h.moved).toEqual([])
    expect(h.terms.p[what]).toBe(true)
    expect(h.state('p')).toBe(what === 'mismatch' ? 'waiting-turn' : 'needs-user')
    h.terms.p[what] = false
    await pass(MINUTE + 2_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  // Its input box cannot be read, so the rebuild itself stops seeing the text a minute after the last key.
  it('left behind with text in a CLI whose input box is not read, is not restarted a minute later either', async () => {
    const h = harness({ p: { draft: true, unread: true } })
    await h.switchTo('b', { forced: false })
    h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' })
    await pass(10 * MINUTE)
    expect(h.moved).toEqual([])
    expect(h.terms.p.draft).toBe(true)
    expect(h.state('p')).toBe('needs-user')
    h.terms.p.draft = false
    await pass(2_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('without a conversation to resume, is listed and never restarted', async () => {
    const h = harness({ p: { noSession: true } })
    await h.switchTo('b')
    expect(h.state('p')).toBe('no-resume')
    await pass(5 * MINUTE)
    expect(h.tries).toEqual([])
    expect(h.attention).toHaveBeenCalledTimes(1)
  })

  // Stopped by the user it reads "not ready" until they type: waiting would never end.
  it('stopped by the user and otherwise free, is restarted at once as before', async () => {
    const h = harness({ p: { stopped: true }, typed: { stopped: true, draft: true } })
    await h.switchTo('b')
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    await pass(10_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['p', 'typed'])
    expect(h.put).toEqual([['typed', TYPED]])
  })

  // Two minutes without a sign from the turn, and the message gate opens.
  it('left behind asked to choose in the middle of a turn, keeps the question until it is answered', async () => {
    const h = harness({ p: { fails: ['locked'] } })
    await h.switchTo('b', { forced: false })
    h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' })
    await pass(10)
    h.terms.p.question = 'open'
    await pass(10 * MINUTE)
    expect(h.moved).toEqual([])
    expect(h.terms.p.question).toBe('open')
    expect(h.state('p')).toBe('needs-user')
    h.terms.p.question = undefined
    await pass(2_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('with a question its finished turn ended with, moves at once as before', async () => {
    const h = harness({ p: { question: 'asked' } })
    await h.switchTo('b')
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('freed, moves at the next look instead of the next try', async () => {
    const h = harness({ p: { awaiting: true } })
    await h.switchTo('b')
    await pass(5 * MINUTE)
    h.terms.p.awaiting = false
    await pass(2_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })
})

describe('a restart that did not work', () => {
  it('is tried again after 2, 10, 60 and then every 60 seconds until it does', async () => {
    const h = harness({ p: { fails: ['locked', 'probe-failed', 'throw', 'locked'] } })
    await h.switchTo('b')
    expect(h.state('p')).toBe('queued')
    await pass(5 * MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    const waits = h.tries.slice(1).map((t, i) => t.at - h.tries[i].at)
    expect(waits).toHaveLength(4)
    // The queue looks every 2 seconds, so a try can come one look late.
    for (const [i, ms] of [2_000, 10_000, 60_000, 60_000].entries()) {
      expect(waits[i]).toBeGreaterThanOrEqual(ms)
      expect(waits[i]).toBeLessThanOrEqual(ms + 2_000)
    }
    // It is on its way, so it is not counted as a failure.
    expect(h.toast).not.toHaveBeenCalled()
    expect(h.state('p')).toBeUndefined()
  })

  // The user's own switch has no try limit, but one pane is not closed over and over.
  it('that had already closed the pane, is tried less often after five, until the pane is back', async () => {
    const h = harness({ p: { alwaysFails: 'throw', closes: true } })
    await h.switchTo('b')
    await pass(9 * MINUTE)
    expect(h.tries).toHaveLength(5)
    expect(h.chip('p')).toMatchObject({ state: 'failed' })
    expect(h.holds.has('p')).toBe(false)
    h.terms.p.alwaysFails = undefined
    await pass(5 * MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('for good, is listed for the user and counted', async () => {
    const h = harness({ p: { fails: ['not-resumable'] } })
    await h.switchTo('b')
    await pass(5 * MINUTE)
    expect(h.tries).toHaveLength(1)
    expect(h.state('p')).toBe('no-resume')
    expect(h.toast).toHaveBeenCalledTimes(1)
  })
})

describe('switches in quick succession', () => {
  it('three within a minute: once, onto the last account, with its messages let go', async () => {
    const h = harness({ p: { turn: true } })
    await h.switchTo('b')
    await pass(10_000)
    await h.switchTo('c')
    await pass(10_000)
    await h.switchTo('d')
    expect(h.pending.get('p')?.target).toBe('d')
    h.terms.p.turn = false
    await pass(5_000)
    expect(h.moved.map((m) => m.to)).toEqual(['d'])
    expect(h.state('p')).toBeUndefined()
    expect(h.holds.has('p')).toBe(false)
    expect(h.holds.has(h.pane('p').id)).toBe(false)
  })

  it.each([
    ['the user, then an agent', {}, { unattended: true }],
    ['an agent, then the user', { unattended: true }, {}],
  ])('%s: the background work is kept, and the newest account is the target', async (_who, first, second) => {
    const h = harness({ p: { background: true } })
    await h.switchTo('b', first)
    await pass(10_000)
    await h.switchTo('c', second)
    await pass(31 * MINUTE)
    h.terms.p.quiet = true
    await pass(MINUTE)
    expect(h.moved).toEqual([])
    expect(h.pending.get('p')).toMatchObject({ state: 'background', target: 'c' })
    h.chip('p')!.press()
    await pass(2_000)
    expect(h.moved).toMatchObject([{ to: 'c' }])
  })
})

describe('many panes', () => {
  it('come back at most three at a time, and one that keeps failing holds up no other', async () => {
    const terms: Record<string, Term> = {}
    for (let i = 0; i < 32; i++) terms[`p${i}`] = {}
    terms.p3 = { alwaysFails: 'probe-failed' }
    const h = harness(terms, { slots: true })
    await h.switchTo('b')
    await pass(3 * MINUTE)
    expect(h.moved).toHaveLength(31)
    for (const m of h.moved) {
      expect(h.moved.filter((o) => o.at <= m.at && m.at - o.at < 5_000).length).toBeLessThanOrEqual(3)
    }
    expect(h.tries.filter((t) => t.pane === 'p3').length).toBeGreaterThan(2)
    expect(h.state('p3')).toBe('queued')
  })

  it('in two windows, each window restarts its own once', async () => {
    const one = harness({ p: {} })
    const two = harness({ q: { turn: true } })
    await one.switchTo('b')
    await two.switchTo('b')
    two.terms.q.turn = false
    await pass(MINUTE)
    expect(one.moved.map((m) => m.pane)).toEqual(['p'])
    expect(two.moved.map((m) => m.pane)).toEqual(['q'])
  })
})

describe('what stays as it was', () => {
  it('a pane fixed to an account is neither listed nor moved, the built-in one included', async () => {
    const h = harness({ p: { fixed: true }, d: { fixed: true, profileId: '__default__' }, s: { fixed: true, noSession: true } })
    await h.switchTo('b')
    await pass(5 * MINUTE)
    expect(h.tries).toEqual([])
    for (const id of ['p', 'd', 's']) expect(h.pending.has(id)).toBe(false)
  })

  it('a pane the usage limit stopped restarts at once and carries on, background work or typed text or not', async () => {
    const h = harness({ p: { atLimit: true, sentence: true, background: true, turn: true }, q: { atLimit: true, draft: true, lastKeyAt: 1 } })
    await h.switchTo('b')
    expect(h.moved.map((m) => m.pane)).toEqual(['p', 'q'])
    expect(h.tries.every((t) => t.forced)).toBe(true)
    for (const id of ['p', 'q']) expect(h.told(id)).toContain(switchContinueText('Account', (key) => key))
    expect(h.told('p')).toContain('carry-background')
    expect(h.scope.announceSwitchInterrupted).not.toHaveBeenCalled()
  })

  it('text typed after the user switched goes along, waiting for a try or in the middle of one', async () => {
    const h = harness({ p: { atLimit: true, fails: ['locked'] }, q: { atLimit: true }, work: { atLimit: true, sentence: true, background: true, fails: ['locked'] } })
    h.terms.q.meanwhile = () => { Object.assign(h.terms.q, { draft: true, lastKeyAt: Date.now() + 1 }); h.terms.q.meanwhile = undefined }
    await h.switchTo('b')
    Object.assign(h.terms.p, { draft: true, lastKeyAt: Date.now() })
    await pass(2_000)
    // Not under their hands.
    expect(h.moved.map((m) => m.pane)).not.toContain('p')
    expect(h.moved.map((m) => m.pane)).not.toContain('q')
    await pass(5 * MINUTE)
    expect(h.moved.map((m) => m.pane).sort()).toEqual(['p', 'q', 'work'])
    expect(h.put.sort()).toEqual([['p', TYPED], ['q', TYPED]])
  })

  it('an automatic quota switch restarts and lists nothing here', async () => {
    const h = harness({ p: {}, q: { background: true } })
    await h.switchTo('b', { forced: false })
    await pass(5 * MINUTE)
    expect(h.tries).toEqual([])
    expect(h.pending.has('p') || h.pending.has('q')).toBe(false)
  })
})

// 12-26: nothing left for the user to do by hand. A switch waits for work that
// is running, not for what else a pane holds: that is taken along.
describe.each([['the user', {}], ['an agent', { unattended: true }]])('a switch asked for by %s', (_who, ask) => {
  it('moves the panes that run nothing at once, with what they held', async () => {
    const h = harness({ free: {}, typed: { draft: true }, asks: { question: 'open' } })
    await h.switchTo('b', ask)
    await pass(10_000)
    expect(h.moved.map((m) => m.pane).sort()).toEqual(['asks', 'free', 'typed'])
    expect(h.put).toEqual([['typed', TYPED]])
    expect(leftoverStash.entries.value).toEqual([])
    expect(h.told('free')).toBeUndefined()
    expect(h.told('asks')).toContain('carry-question')
    expect(h.scope.announceSwitchInterrupted).not.toHaveBeenCalled()
  })

  it('takes a pane parked on the resume menu along, and tells it nothing was cut off', async () => {
    const h = harness({ free: {}, menu: { awaiting: true, screen: RESUME_MENU, byNavide: true, activeAt: START } })
    await h.switchTo('b', ask)
    await pass(10_000)
    expect(h.moved.map((m) => m.pane).sort()).toEqual(['free', 'menu'])
    expect(h.told('menu')).toBeUndefined()
  })

  it.each([
    ['a permission box', ' Do you want to proceed?\n ❯ 1. Yes\n   2. No\n Esc to cancel'],
    ['a permission box under a quoted resume menu', `${RESUME_MENU}\n Do you want to proceed?\n ❯ 1. Yes\n   2. No\n Esc to cancel`],
    ['a menu that offers to pay', RESUME_MENU.replace("Don't ask me again", 'Switch to usage credits')],
  ])('leaves %s to the user and moves the others', async (_what, screen) => {
    const h = harness({ free: {}, asks: { awaiting: true, screen, byNavide: true } })
    await h.switchTo('b', ask)
    await pass(10_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['free'])
    expect(h.state('asks')).toBe('needs-user')
  })

  it.each([
    ['of a pane the user opened', {}],
    ['a key was pressed on, however long ago', { byNavide: true, lastKeyAt: START - 10 * MINUTE }],
  ] as const)('leaves the resume menu %s to the user', async (_which, how) => {
    const h = harness({ free: {}, menu: { awaiting: true, screen: RESUME_MENU, ...how } })
    await h.switchTo('b', ask)
    await pass(10_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['free'])
    expect(h.state('menu')).toBe('needs-user')
  })

  it('leaves the resume menu when a key is pressed on it just before its CLI would be stopped', async () => {
    const h = harness({ menu: { awaiting: true, screen: RESUME_MENU, byNavide: true } })
    const pressed = vi.fn(() => { h.terms.menu.lastKeyAt = Date.now() })
    h.terms.menu.meanwhile = pressed
    await h.switchTo('b', ask)
    await pass(10_000)
    expect(pressed).toHaveBeenCalled()
    expect(h.moved).toEqual([])
    expect(h.terms.menu.screen).toBe(RESUME_MENU)
  })

  // Who opened it changes nothing for the other menus.
  it.each<[string, Term]>([
    ['a question in the middle of a turn', { question: 'open' }],
    ['the limit menu', { atLimit: true, menu: true }],
  ])('treats %s as before in a pane Navide opened', async (_what, term) => {
    const h = harness({ user: { ...term }, navide: { ...term, byNavide: true } })
    await h.switchTo('b', ask)
    await pass(10_000)
    const times = (of: string) => h.moved.filter((m) => m.pane === of).length
    expect(times('user')).toBe(1)
    expect(times('navide')).toBe(times('user'))
    expect(h.told('navide')).toBe(h.told('user'))
  })

  it('leaves a question asked before it without an answer once the pane asks again', async () => {
    const h = harness({ asks: { question: 'open' } })
    const run = (): string => (h.scope.paneRefs as Record<string, { sessionId: string }>)[h.pane('asks').id].sessionId
    const old = { run: run() }
    expect(askedByFormerRun(old, run())).toBe(false)
    await h.switchTo('b', ask)
    await pass(10_000)
    h.terms.asks.question = 'open'
    expect(askedByFormerRun(old, run())).toBe(true)
    expect(askedByFormerRun({ run: run() }, run())).toBe(false)
  })

  it('at their limit moves them too, background work or not, and has them carry on', async () => {
    const h = harness({ work: { background: true, atLimit: true, sentence: true }, typed: { draft: true, atLimit: true }, asks: { question: 'open', atLimit: true } })
    await h.switchTo('b', ask)
    await pass(10_000)
    expect(h.moved.map((m) => m.pane).sort()).toEqual(['asks', 'typed', 'work'])
    for (const id of ['work', 'typed', 'asks']) expect(h.told(id)).toContain(switchContinueText('Account', (key) => key))
    expect(h.told('work')).toContain('carry-background')
    expect(h.told('asks')).toContain('carry-question')
    expect(h.scope.switchCutBackground).toEqual(new Map([[h.pane('work').id, ['task-work']]]))
  })

  it('with typed text or a question too, waits for the background work and not for the user', async () => {
    const h = harness({ typed: { draft: true, background: true }, asks: { question: 'asked', background: true } })
    await h.switchTo('b', ask)
    await pass(MINUTE)
    expect(h.moved).toEqual([])
    for (const id of ['typed', 'asks']) expect(h.chip(id)).toMatchObject({ state: 'background' })
    for (const id of ['typed', 'asks']) h.terms[id].background = false
    await pass(10_000)
    expect(h.moved.map((m) => m.pane).sort()).toEqual(['asks', 'typed'])
    expect(h.put).toEqual([['typed', TYPED]])
  })

  it('leaves background work running until it ends', async () => {
    const h = harness({ p: { background: true, quiet: true } })
    await h.switchTo('b', ask)
    await pass(10 * MINUTE)
    expect(h.moved).toEqual([])
    expect(h.chip('p')).toMatchObject({ state: 'background', account: 'Account b' })
    h.terms.p.background = false
    await pass(10_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.told('p')).toBeUndefined()
  })

  // An account that reads as spent does not stop a command that already runs.
  it('waits for background work on a spent account, until a turn of the pane is refused there', async () => {
    const h = harness({ p: { background: true } })
    await h.switchTo('b', ask)
    await pass(MINUTE)
    expect(h.moved).toEqual([])
    h.pane('p').usageLimitAt = Date.now()
    await pass(10 * MINUTE)
    expect(h.moved).toEqual([])
    h.terms.p.sentence = true
    await pass(10_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.told('p')).toContain('carry-background')
  })

  it('leaves a prompt that is no question to the user', async () => {
    const h = harness({ p: { awaiting: true }, q: { awaiting: true, atLimit: true } })
    await h.switchTo('b', ask)
    await pass(10 * MINUTE)
    expect(h.moved).toEqual([])
    for (const id of ['p', 'q']) expect(h.chip(id)).toMatchObject({ state: 'needs-user', account: 'Account b' })
  })

  it('lets a running turn end first, a silent one too', async () => {
    const h = harness({ p: { turn: true }, q: { turn: true, still: true, activeAt: START } })
    await h.switchTo('b', ask)
    await pass(10 * MINUTE)
    expect(h.moved).toEqual([])
    for (const id of ['p', 'q']) Object.assign(h.terms[id], { turn: false, endedAt: Date.now() })
    await pass(10_000)
    expect(h.moved.map((m) => m.pane).sort()).toEqual(['p', 'q'])
    expect(h.told('p')).toBeUndefined()
    expect(h.told('q')).toBeUndefined()
  })

  it('moves a pane at once when the old account runs out during the turn it waits for, and has it carry on', async () => {
    const h = harness({ p: { turn: true, activeAt: START } })
    await h.switchTo('b', ask)
    await pass(MINUTE)
    expect(h.moved).toEqual([])
    h.pane('p').usageLimitAt = Date.now()
    h.terms.p.menu = true
    await pass(10_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.told('p')).toBe(switchContinueText('Account', (key) => key))
  })

  it('tells a pane whose silent turn it no longer waits for that the turn was cut off', async () => {
    const h = harness({ p: { turn: true, still: true, activeAt: START } })
    await h.switchTo('b', ask)
    await pass(29 * MINUTE)
    expect(h.moved).toEqual([])
    await pass(2 * MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.told('p')).toContain('carry-turn')
  })

  it('waits for a line being typed, and leaves a pane whose paste cannot be read', async () => {
    const h = harness({ p: { draft: true, lastKeyAt: START }, paste: { draft: true, shows: 'see [Pasted text #1 +40 lines] and more' } })
    await h.switchTo('b', ask)
    await pass(2_000)
    expect(h.moved).toEqual([])
    await pass(5 * MINUTE)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(h.put).toEqual([['p', TYPED]])
    expect(h.terms.paste.draft).toBe(true)
    expect(h.chip('paste')).toMatchObject({ state: 'needs-user', account: 'Account b' })
  })

  // Written in the Formatted box: it is the pane's, not the CLI's line, and goes
  // along by itself (TerminalPane.formattedDraft). Only the writing is waited for.
  it.each([['the user', ask], ['nobody at the window', {}]] as const)('switched by %s, waits while the person writes in the Formatted box, and not for what waits there', async (_who, ev) => {
    const h = harness({ p: { lastKeyAt: 1 }, idle: { lastKeyAt: 1 } })
    for (const id of ['p', 'idle']) richPaneState.setDraft(id, { text: TYPED, inCli: '' })
    richPaneState.noteWriting('p')
    await h.switchTo('b', ev)
    expect(h.moved.map((m) => m.pane)).toEqual(['idle'])
    await pass(1_000)
    richPaneState.noteWriting('p')
    await pass(3_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['idle'])
    await pass(20_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['idle', 'p'])
    expect([h.put, h.sent]).toEqual([[], []])
  })

  // The tracked line counts for a minute after the last key; what is in the box
  // is not gone with it.
  describe.each([['just now', 5_000], ['minutes ago', 5 * MINUTE]])('typed %s', (_when, ago) => {
    it.each(['see [Pasted text #1 +40 lines] and more', '[Pasted text #1 +40 lines]', '[Image #1]', 'look at [Image #1]'])(
      'leaves a pane whose box shows %j, and lists it', async (shows) => {
        const h = harness({ p: { draft: true, shows } })
        await pass(ago)
        await h.switchTo('b', ask)
        await pass(10 * MINUTE)
        expect(h.moved).toEqual([])
        expect(h.terms.p.draft).toBe(true)
        expect(h.chip('p')).toMatchObject({ state: 'needs-user', account: 'Account b' })
        expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: false, state: 'needs-user' })
      })

    it('takes a line along that was edited in the middle', async () => {
      const h = harness({ p: { draft: true, shows: 'half of a line I wrote' } })
      await pass(ago)
      await h.switchTo('b', ask)
      await pass(10_000)
      expect(h.moved).toHaveLength(1)
      expect(h.put).toEqual([['p', 'half of a line I wrote']])
    })
  })

  it('keeps text it is not sure of in the Messages panel, not in the box', async () => {
    const h = harness({ p: { draft: true, unread: true } })
    await h.switchTo('b', ask)
    await pass(10_000)
    expect(h.moved).toHaveLength(1)
    expect(h.put).toEqual([])
    expect(leftoverStash.entries.value).toMatchObject([{ paneId: h.pane('p').id, text: TYPED }])
  })

  it('keeps the pane and what it held when the new process cannot be opened, and gives it back on the next try', async () => {
    const h = harness({ p: { draft: true, background: true, atLimit: true, sentence: true, opensFail: 1, lastKeyAt: 1 } })
    await h.switchTo('b', ask)
    expect(h.moved).toEqual([])
    expect(h.panes.value).toHaveLength(1)
    expect(leftoverStash.entries.value).toMatchObject([{ paneId: 'p', text: TYPED }])
    await pass(5 * MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(leftoverStash.entries.value).toMatchObject([{ paneId: h.pane('p').id, text: TYPED }])
    expect(h.told('p')).toContain('carry-background')
  })

  it('restarts a pane on the limit\'s own menu at once: that is no question to ask again', async () => {
    const h = harness({ p: { atLimit: true, menu: true } })
    await h.switchTo('b', ask)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.told('p')).toBe(switchContinueText('Account', (key) => key))
  })
})

// What a pane is told goes in only once it is back at its prompt: a second
// switch can come first. App.vue's own registry and sender run here.
describe('a second switch before a pane was told of the first', () => {
  const twice = async (h: ReturnType<typeof harness>): Promise<string> => {
    expect(h.sent).toEqual([])
    await h.switchTo('c')
    await pass(MINUTE)
    expect(h.moved.map((m) => m.to)).toEqual(['b', 'c'])
    expect(h.sent).toHaveLength(1)
    return h.sent[0][1]
  }

  it('still has it ask its question again, and speaks of no limit', async () => {
    const h = harness({ p: { question: 'open' } }, { sends: true })
    await h.switchTo('b')
    const text = await twice(h)
    expect(text).toContain('carry-question')
    expect(text).not.toContain('continue-switched')
    expect(h.scope.announceResumedFromLimit).not.toHaveBeenCalled()
  })

  it('still names the background work the first one stopped', async () => {
    const h = harness({ p: { background: true } }, { sends: true })
    await h.switchTo('b')
    h.chip('p')!.press()
    await pass(2_000)
    const text = await twice(h)
    expect(text).toContain('carry-background')
    expect(text).not.toContain('continue-switched')
    expect((h.scope.switchCutBackground as Map<string, string[]>).get(h.pane('p').id)).toEqual(['task-p'])
    expect(h.scope.announceResumedFromLimit).not.toHaveBeenCalled()
  })

  it('still names the background work a rebuild stopped', async () => {
    const h = harness({ p: {} }, { sends: true })
    ;(h.scope.armPaneContinue as (id: string, text: string) => void)('p', rebuiltPaneText(['bash-1'], (key) => key))
    h.continues.describe('p', false, { draft: null, question: false, background: ['bash-1'], inTurn: false })
    await h.switchTo('b')
    await pass(MINUTE)
    expect(h.moved).toHaveLength(1)
    expect(h.sent).toHaveLength(1)
    expect(h.sent[0][1]).toContain('carry-background')
    expect(h.sent[0][1]).not.toContain('continue-switched')
    expect(h.scope.announceResumedFromLimit).not.toHaveBeenCalled()
  })

  it('stopped at its limit on a question, still has it carry on and ask again', async () => {
    const h = harness({ p: { question: 'open', atLimit: true } }, { sends: true })
    await h.switchTo('b')
    const text = await twice(h)
    expect(text).toContain(switchContinueText('Account', (key) => key))
    expect(text).toContain('carry-question')
  })

  it('does not stop the background work begun since: it was at no limit', async () => {
    const h = harness({ p: { question: 'open' } }, { sends: true })
    await h.switchTo('b')
    h.terms.p.background = true
    await h.switchTo('c')
    await pass(MINUTE)
    expect(h.moved).toHaveLength(1)
    expect(h.chip('p')).toMatchObject({ state: 'background' })
  })
})

describe('"switch now" on a pane with background work', () => {
  it.each([
    ['typed text', { draft: true }],
    ['a question in the middle of a turn', { question: 'open' }],
    ['a question its turn ended with', { question: 'asked' }],
  ] as const)('and %s, moves it with that', async (what, holds) => {
    const h = harness({ p: { background: true, ...holds } })
    await h.switchTo('b')
    await pass(10_000)
    expect(h.moved).toEqual([])
    expect(h.chip('p')).toMatchObject({ state: 'background' })
    h.chip('p')!.press()
    await pass(5_000)
    expect(h.confirm).toHaveBeenCalledTimes(1)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.put).toEqual(what === 'typed text' ? [['p', TYPED]] : [])
    expect(h.told('p')).toContain('carry-background')
    if (what === 'a question in the middle of a turn') expect(h.told('p')).toContain('carry-question')
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ state: 'moved', stoppedTasks: ['task-p'] })
  })

  it('and typed text, still waits for a turn begun since', async () => {
    const h = harness({ p: { background: true, draft: true } })
    await h.switchTo('b')
    await pass(10_000)
    h.chip('p')!.press()
    h.terms.p.turn = true
    await pass(MINUTE)
    expect(h.moved).toEqual([])
    h.terms.p.turn = false
    await pass(10_000)
    expect(h.moved).toHaveLength(1)
    expect(h.put).toEqual([['p', TYPED]])
  })

  it('tells the pane what it stopped', async () => {
    const h = harness({ p: { background: true } })
    await h.switchTo('b')
    h.chip('p')!.press()
    await pass(2_000)
    expect(h.moved).toHaveLength(1)
    expect(h.told('p')).toContain('carry-background')
  })
})

describe('whether a restart was asked for at the window', () => {
  it('a switch by hand says so, at once or once a turn is over; an agent\'s does not', async () => {
    const byHand = harness({ idle: {}, busy: { turn: true } })
    await byHand.switchTo('b')
    byHand.terms.busy.turn = false
    await pass(MINUTE)
    expect(byHand.byUser).toEqual([true, true])
    const agent = harness({ idle: {}, busy: { turn: true } })
    await agent.switchTo('b', { unattended: true })
    agent.terms.busy.turn = false
    await pass(MINUTE)
    expect(agent.byUser).toEqual([undefined, undefined])
  })

  it('nor does the follow-up on a pane an automatic switch left behind', async () => {
    const h = harness({ p: { profileId: 'z' } })
    h.fns.followPanesLeftBehind({ reason: 'switch' })
    await pass(MINUTE)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(h.byUser).toEqual([undefined])
  })
})

describe('a pane left behind by a switch nobody at the window made', () => {
  it('says so in its header until it is on the account, and is not touched for it', async () => {
    const h = harness({
      busy: { turn: true }, asks: { awaiting: true }, idle: { alwaysFails: 'locked' }, fixed: { fixed: true },
    })
    const checks = h.scope.paneRecoveryTimers as Map<string, unknown>
    checks.set('switch:claude', {})
    await h.switchTo('b', { forced: false })
    const tries = h.tries.length
    expect(h.chip('busy')).toMatchObject({ state: 'waiting-turn', account: 'Account b' })
    expect(h.chip('asks')).toMatchObject({ state: 'needs-user', account: 'Account b' })
    expect(h.chip('idle')).toMatchObject({ state: 'queued', account: 'Account b' })
    expect(h.chip('fixed')).toBeUndefined()
    // Only a mark: no pane is listed, asked or tried again because of it.
    h.chip('idle')!.press()
    await pass(MINUTE)
    expect(h.tries).toHaveLength(tries)
    expect(h.confirm).not.toHaveBeenCalled()
    for (const id of ['busy', 'idle', 'fixed']) expect(h.pending.has(h.pane(id).id)).toBe(false)
    // With no check to come, nothing would move it: it no longer says it will.
    checks.clear()
    expect(h.chip('idle')).toMatchObject({ state: 'failed' })
    h.terms.idle.noSession = true
    expect(h.chip('idle')).toMatchObject({ state: 'no-resume' })
    h.terms.idle.noSession = false
    h.pane('idle').profileId = 'b'
    expect(h.chip('idle')).toBeUndefined()
  })

  it('is tried on after the check of that switch, and its background work is kept', async () => {
    const h = harness({
      failed: { fails: ['locked', 'locked'] }, work: { background: true }, asks: { awaiting: true, held: true }, fixed: { fixed: true }, typed: { draft: true },
    })
    await h.switchTo('b', { forced: false })
    h.fns.followPanesLeftBehind({ reason: 'restore' })
    expect(h.pending.has('failed')).toBe(false)
    h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' })
    await pass(10)
    expect(h.chip('failed')).toMatchObject({ state: 'queued' })
    expect(h.chip('work')).toMatchObject({ state: 'background' })
    expect(h.chip('typed')).toMatchObject({ state: 'needs-user' })
    await pass(5 * MINUTE)
    expect(h.moved.map((m) => m.pane)).toEqual(['failed'])
    expect(h.terms.work.background).toBe(true)
    expect(h.terms.typed.draft).toBe(true)
    // The automatic switch put this one aside and moves it itself.
    expect(h.pending.has('asks') || h.pending.has('fixed')).toBe(false)
    expect(h.chip('asks')).toMatchObject({ state: 'needs-user' })
    h.chip('work')!.press()
    await pass(2_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['failed', 'work'])
  })

  it('is left to the automatic switch while that waits for it, marked, and followed here once it stops waiting', async () => {
    const h = harness({ asks: { awaiting: true, held: true }, typed: { draft: true, held: true }, work: { background: true, quiet: true, held: true }, idle: { held: true } })
    await h.switchTo('b', { forced: false })
    const left = (released?: Set<string>) => h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' }, released)
    left()
    for (const id of ['asks', 'typed', 'work', 'idle']) expect(h.pending.has(id)).toBe(false)
    expect(h.chip('asks')).toMatchObject({ state: 'needs-user', account: 'Account b' })
    expect(h.chip('typed')).toMatchObject({ state: 'needs-user', account: 'Account b' })
    expect(h.chip('work')).toMatchObject({ state: 'background', account: 'Account b' })
    expect(h.chip('idle')).toMatchObject({ state: 'queued', account: 'Account b' })
    for (const id of ['asks', 'typed', 'work']) h.terms[id].held = false
    left(new Set(['asks', 'typed', 'work'].map((id) => h.pane(id).id)))
    await pass(5 * MINUTE)
    expect(h.moved).toEqual([])
    expect(['asks', 'typed', 'work', 'idle'].map((id) => h.pending.has(id))).toEqual([true, true, true, false])
    Object.assign(h.terms.asks, { awaiting: false })
    Object.assign(h.terms.typed, { draft: false })
    Object.assign(h.terms.work, { background: false })
    await pass(2_000)
    expect(h.moved.map((m) => m.pane).sort()).toEqual(['asks', 'typed', 'work'])
  })

  it('and listed already, is not moved here while the automatic switch waits for it', async () => {
    const h = harness({ p: { background: true } })
    await h.switchTo('b', { forced: false })
    h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' })
    Object.assign(h.terms.p, { background: false, held: true })
    await pass(5 * MINUTE)
    expect(h.tries).toEqual([])
    h.terms.p.held = false
    await pass(2_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('with background work, moves when the user presses "switch now" while the automatic switch waits for it', async () => {
    const h = harness({ p: { background: true, quiet: true, held: true }, q: { background: true, quiet: true, held: true } })
    await h.switchTo('b', { forced: false })
    h.chip('p')!.press()
    await pass(2_000)
    expect(h.confirm).toHaveBeenCalledTimes(1)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.terms.q.background).toBe(true)
  })

  it('and listed already, moves when the user presses "switch now" too', async () => {
    const h = harness({ p: { background: true, quiet: true } })
    await h.switchTo('b', { forced: false })
    h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' })
    h.terms.p.held = true
    await pass(MINUTE)
    expect(h.moved).toEqual([])
    h.chip('p')!.press()
    await pass(2_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('names the account in use after a second switch, and nothing once that is its own again', async () => {
    const h = harness({ p: { background: true } })
    await h.switchTo('b', { forced: false })
    h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' })
    expect(h.chip('p')).toMatchObject({ state: 'background', account: 'Account b' })
    await h.switchTo('c', { forced: false })
    expect(h.chip('p')).toMatchObject({ state: 'background', account: 'Account c' })
    await h.switchTo('a', { forced: false })
    expect(h.chip('p')).toBeUndefined()
    await pass(2_000)
    expect(h.pending.has('p')).toBe(false)
    expect(h.terms.p.background).toBe(true)
    expect(h.tries).toEqual([])
  })

  const checked = async (h: ReturnType<typeof harness>, to = 'b') => {
    await h.switchTo(to, { forced: false })
    // Its banner is still up; the broadcast clears the flag alone.
    for (const p of h.panes.value) if (h.terms[name(p.id)].atLimit) Object.assign(p, { usageLimitAt: START, usageLimitUntil: START + 1 })
    h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' })
    await pass(10)
  }

  it('on the limit\'s own menu, is tried on too: that waits for no answer', async () => {
    const h = harness({ p: { atLimit: true, menu: true, fails: ['locked'] } })
    await checked(h)
    expect(h.chip('p')).toMatchObject({ state: 'queued' })
    await pass(MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('stopped at its usage limit with typed text, keeps the text and moves once it is gone', async () => {
    const h = harness({ p: { atLimit: true, draft: true }, free: { atLimit: true } })
    await checked(h)
    await pass(5 * MINUTE)
    expect(h.moved.map((m) => m.pane)).toEqual(['free'])
    // At the limit and nothing to lose: over its busy checks, as before.
    expect(h.tries).toMatchObject([{ pane: 'free', forced: true }])
    expect(h.tries.some((t) => t.pane === 'p')).toBe(false)
    expect(h.terms.p.draft).toBe(true)
    expect(h.chip('p')).toMatchObject({ state: 'needs-user' })
    // Waiting for the user is no failure: it is still followed.
    h.terms.p.draft = false
    await pass(2_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['free', 'p'])
  })

  it.each([['typed text', { draft: true }], ['a question', { question: 'open' }]] as const)(
    'stopped at its usage limit, keeps %s that came while its restart was under way', async (_what, came) => {
      const h = harness({ p: { atLimit: true } })
      h.terms.p.meanwhile = () => { Object.assign(h.terms.p, came); h.terms.p.meanwhile = undefined }
      await checked(h)
      await pass(5 * MINUTE)
      expect(h.tries).toMatchObject([{ pane: 'p', forced: true }])
      expect(h.moved).toEqual([])
      expect(h.terms.p).toMatchObject(came)
      expect(h.state('p')).toBe('needs-user')
      Object.assign(h.terms.p, { draft: false, question: undefined })
      await pass(2_000)
      expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    })

  it.each([{}, { sentence: true }, { sentence: true, still: true }])('stopped at its usage limit, keeps the turn the user starts there by sending their text (%j)', async (now) => {
    const h = harness({ p: { atLimit: true, draft: true } })
    await checked(h)
    await pass(10_000)
    expect(h.state('p')).toBe('needs-user')
    Object.assign(h.terms.p, { draft: false, turn: true, activeAt: Date.now(), ...now })
    await pass(5 * MINUTE)
    expect(h.moved).toEqual([])
    expect(h.terms.p.turn).toBe(true)
    Object.assign(h.terms.p, { turn: false, sentence: false, endedAt: Date.now() })
    await pass(2 * MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.scope.armPaneContinue).not.toHaveBeenCalled()
  })

  it('stopped at its usage limit, keeps its background work until the user lets it go, and a question until it is answered', async () => {
    const h = harness({ work: { atLimit: true, background: true }, asks: { atLimit: true, fails: ['locked'] } })
    await checked(h)
    h.terms.asks.question = 'open'
    await pass(40 * MINUTE)
    expect(h.moved).toEqual([])
    expect(h.chip('work')).toMatchObject({ state: 'background' })
    expect(h.terms.work.background).toBe(true)
    expect(h.chip('asks')).toMatchObject({ state: 'needs-user' })
    expect(h.terms.asks.question).toBe('open')
    h.chip('work')!.press()
    h.terms.asks.question = undefined
    await pass(MINUTE)
    expect(h.moved.map((m) => m.pane).sort()).toEqual(['asks', 'work'])
  })

  it('stopped at its usage limit, keeps text typed while it waits for the next try', async () => {
    const h = harness({ p: { atLimit: true, fails: ['locked'] } })
    await checked(h)
    expect(h.tries).toHaveLength(1)
    h.terms.p.draft = true
    await pass(5 * MINUTE)
    expect(h.tries).toHaveLength(1)
    expect(h.terms.p.draft).toBe(true)
    expect(h.state('p')).toBe('needs-user')
  })

  it.each(['locked', 'probe-failed', 'throw'])('is tried five times over %s, then said to have failed and tried every ten minutes', async (failure) => {
    const h = harness({ p: { alwaysFails: failure } })
    await checked(h)
    await pass(9 * MINUTE)
    expect(h.tries).toHaveLength(5)
    expect(h.chip('p')).toMatchObject({ state: 'failed', account: 'Account b' })
    expect(h.attention).toHaveBeenCalledTimes(1)
    // Its messages do not wait for the later tries.
    expect(h.holds.has('p')).toBe(false)
    // Another check of the same switch neither starts over nor tells them again.
    h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' })
    await pass(30 * MINUTE)
    const waits = h.tries.slice(5).map((t, i) => t.at - h.tries[i + 4].at)
    expect(waits).toHaveLength(3)
    for (const ms of waits) {
      expect(ms).toBeGreaterThanOrEqual(10 * MINUTE)
      expect(ms).toBeLessThanOrEqual(10 * MINUTE + 2_000)
    }
    expect(h.attention).toHaveBeenCalledTimes(1)
    expect(h.chip('p')).toMatchObject({ state: 'failed' })
    h.terms.p.alwaysFails = undefined
    await pass(10 * MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.chip('p')).toBeUndefined()
  })

  it('out of quick tries, goes at once with the next switch', async () => {
    const h = harness({ p: { alwaysFails: 'locked' } })
    await checked(h)
    await pass(5 * MINUTE)
    h.terms.p.alwaysFails = undefined
    await checked(h, 'c')
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'c' }])
  })

  describe('tried every ten minutes', () => {
    const slow = async (term: Term) => {
      const h = harness({ p: { ...term, alwaysFails: 'locked' } })
      await checked(h)
      await pass(5 * MINUTE)
      expect(h.tries).toHaveLength(5)
      h.terms.p.alwaysFails = undefined
      return h
    }

    it.each(['draft', 'background', 'turn'] as const)('keeps its %s, and moves once that is gone', async (what) => {
      const h = await slow({ atLimit: true })
      Object.assign(h.terms.p, { [what]: true, activeAt: Date.now() })
      await pass(30 * MINUTE)
      expect(h.moved).toEqual([])
      expect(h.terms.p[what]).toBe(true)
      Object.assign(h.terms.p, { [what]: false, endedAt: Date.now() })
      await pass(2 * MINUTE)
      expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
      // It went on by itself after the limit: it is not told to carry on.
      expect(h.scope.armPaneContinue).not.toHaveBeenCalled()
    })

    it('still stopped at its limit, carries on once it is there', async () => {
      const h = await slow({ atLimit: true })
      await pass(10 * MINUTE)
      expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
      expect(h.scope.armPaneContinue).toHaveBeenCalledTimes(1)
    })

    it('stopped at the limit again by a message let through, carries on once it is there', async () => {
      const h = await slow({ atLimit: true })
      Object.assign(h.terms.p, { activeAt: Date.now(), endedAt: Date.now(), sentence: true })
      await pass(10 * MINUTE)
      expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
      expect(h.scope.armPaneContinue).toHaveBeenCalledTimes(1)
    })

    it.each(['quit by the user', 'fixed to an account', 'on the account already'])('%s, is left alone', async (what) => {
      const h = await slow({})
      if (what === 'quit by the user') h.terms.p.dead = true
      else if (what === 'fixed to an account') h.terms.p.fixed = true
      else h.pane('p').profileId = 'b'
      await pass(30 * MINUTE)
      expect(h.tries).toHaveLength(5)
      expect(h.pending.has('p')).toBe(false)
      expect(h.queue.size).toBe(0)
    })
  })

  it('out of quick tries, gets them again without an end once the user switches to that account', async () => {
    const h = harness({ p: { alwaysFails: 'locked' } })
    await checked(h)
    await pass(10 * MINUTE)
    await h.switchTo('b')
    await pass(10 * MINUTE)
    expect(h.tries.length).toBeGreaterThan(12)
    expect(h.chip('p')).toMatchObject({ state: 'queued' })
  })
})

describe('a pane held back for a newer conversation', () => {
  const settled = (h: ReturnType<typeof harness>, id = 'p'): void => { h.pane(id).sessionDriftNotice = false }

  it('stays on its account and says so, whoever switched, while the others move', async () => {
    const h = harness({ p: { newer: true }, free: {} })
    h.fns.watchNewerConversationsSettled()
    await h.switchTo('b')
    await pass(10 * MINUTE)
    expect(h.moved.map((m) => m.pane)).toEqual(['free'])
    // Asked once: only the user, or the conversation itself, settles it.
    expect(h.tries.filter((t) => t.pane === 'p')).toHaveLength(1)
    expect(h.chip('p')).toMatchObject({ state: 'newer-conversation', account: 'Account b' })
    // Its messages are not held for a move that may never come.
    expect(h.holds.has('p')).toBe(false)
    settled(h)
    await pass(2_000)
    expect(h.moved.map((m) => [m.pane, m.to])).toEqual([['free', 'b'], ['p', 'b']])
    expect(h.chip('p')).toBeUndefined()
  })

  it('left behind by the automatic switch, which lists nothing, moves too', async () => {
    const h = harness({ p: { newer: true } })
    h.fns.watchNewerConversationsSettled()
    await h.switchTo('b', { forced: false })
    expect(h.pending.has('p')).toBe(false)
    expect(h.chip('p')).toMatchObject({ state: 'newer-conversation' })
    settled(h)
    await pass(2_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('settled during a turn, waits for that and moves once', async () => {
    const h = harness({ p: { newer: true } })
    h.fns.watchNewerConversationsSettled()
    await h.switchTo('b')
    h.terms.p.turn = true
    settled(h)
    await pass(5 * MINUTE)
    expect(h.moved).toEqual([])
    expect(h.state('p')).toBe('waiting-turn')
    h.terms.p.turn = false
    await pass(MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  // Still the switch that was asked for: nothing is left for the user to do.
  it.each([{}, { unattended: true }])('settled with typed text or a question in it, moves with that (%j)', async (ask) => {
    const h = harness({ typed: { newer: true }, asks: { newer: true } })
    h.fns.watchNewerConversationsSettled()
    await h.switchTo('b', ask)
    h.terms.typed.draft = true
    h.terms.asks.question = 'open'
    for (const id of ['typed', 'asks']) settled(h, id)
    await pass(10_000)
    expect(h.moved.map((m) => m.pane).sort()).toEqual(['asks', 'typed'])
    expect(h.put).toEqual([['typed', TYPED]])
    expect(h.told('asks')).toContain('carry-question')
  })

  it('settled during a question after an automatic switch, is left to that switch', async () => {
    const h = harness({ p: { newer: true, question: 'open' } })
    h.fns.watchNewerConversationsSettled()
    await h.switchTo('b', { forced: false })
    settled(h)
    await pass(5 * MINUTE)
    expect(h.pending.has('p')).toBe(false)
    expect(h.tries).toEqual([])
  })

  it.each([{}, { forced: false }])('opens the card that asks which one when its mark is pressed, never the background-work question (%j)', async (ev) => {
    const h = harness({ p: { newer: true } })
    h.fns.watchNewerConversationsSettled()
    await h.switchTo('b', ev)
    h.chip('p')!.press()
    await pass(MINUTE)
    expect(h.openNewerCard.mock.calls).toEqual([['p']])
    expect(h.confirm).not.toHaveBeenCalled()
    expect(h.moved).toEqual([])
    // "Stay on this one" settles it as well: the sentence goes and the pane moves.
    settled(h)
    await pass(2_000)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
    expect(h.chip('p')).toBeUndefined()
  })

  it('settled while its own restart is under way, is not restarted a second time', async () => {
    const h = harness({ p: { turn: true, newer: true } })
    h.fns.watchNewerConversationsSettled()
    await h.switchTo('b')
    settled(h)
    h.terms.p.turn = false
    await pass(5 * MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it.each([{}, { slots: true }])('reopened by the answer itself, is left at that (%j)', async (opts) => {
    const h = harness({ p: { newer: true }, q: {} }, opts)
    h.fns.watchNewerConversationsSettled()
    await h.switchTo('b')
    // It ended after the switch: one ended before is reopened by the switch itself.
    h.terms.p.dead = true
    // "Stay on this one" on a pane whose CLI ended reopens it right there.
    settled(h)
    const id = h.pane('p').id
    h.terms.p.dead = false
    h.panes.value = h.panes.value.map((p) => (p.id === id ? { ...p, id: 'p~kept', profileId: 'b' } : p))
    await pass(5 * MINUTE)
    expect(h.moved.filter((m) => m.pane === 'p')).toEqual([])
    expect(h.pane('p').id).toBe('p~kept')
    expect(h.chip('p')).toBeUndefined()
    expect(h.toast).not.toHaveBeenCalled()
  })

  it('passed over because the look had no answer, is tried again like any other', async () => {
    const h = harness({ p: { fails: ['session-drifted', 'session-drifted'] } })
    h.fns.watchNewerConversationsSettled()
    await h.switchTo('b')
    expect(h.chip('p')).toMatchObject({ state: 'queued' })
    await pass(MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('settled with no switch behind it, or closed, starts nothing', async () => {
    const h = harness({ p: { newer: true }, q: { newer: true } })
    h.fns.watchNewerConversationsSettled()
    settled(h)
    h.panes.value = h.panes.value.filter((p) => p.id !== 'q')
    await pass(MINUTE)
    expect(h.tries).toEqual([])
  })
})

/** What the activity handler does with a turn end that hands such words on. */
function handedOn(h: ReturnType<typeof harness>, ev: {
  timestamp: string; msg_text?: string | null; msg_items?: TurnMsgItem[]; held_back_text?: string; held_back_items?: TurnMsgItem[]; held_back_since?: number; held_back_untold?: boolean
}): void {
  const start = source.indexOf('if (ev.msg_text !== undefined')
  expect(start).toBeGreaterThan(-1)
  const scope: Record<string, unknown> = {
    ...h.scope, ...h.fns, markerReply: false, paneTurnStartedAt: new Map([['p', START - 5_000]]), ev: { pane_id: 'p', session_id: 'copy', ...ev },
  }
  new Function(...Object.keys(scope), compile(source.slice(start, source.indexOf('// Auto-name fallback', start))))(...Object.values(scope))
}

describe('a prompt that may be an old one', () => {
  it.each([[true, 1], [false, 0]])('shows a message was taken in only when it is the one just typed (%s)', (typedLast, times) => {
    const clearDeliveredPending = vi.fn()
    const confirmDelivery = vi.fn()
    const setPaneAutoName = vi.fn()
    const paneConsumedDelivery = new Map()
    const text = '[Navide MSG] from: boss\nwater them'
    const scope: Record<string, unknown> = {
      ev: { pane_id: 'p', detail: 'user', text: '', timestamp: '', held_back_prompt: text }, replayedBeforeResume: false,
      messaging: { isTypedLast: () => typedLast, confirmDelivery, noteUserTurnTaken: vi.fn() }, paneRefs: { p: { clearDeliveredPending } },
      isInjectedMessageText, consumedRecordAt: () => 1, paneConsumedDelivery, setPaneAutoName, requestLlmPaneName: vi.fn(), deriveAutoName: (t: string) => t,
    }
    const start = source.indexOf('if (ev.held_back_prompt')
    expect(start).toBeGreaterThan(-1)
    new Function(...Object.keys(scope), compile(source.slice(start, source.indexOf("// A new turn re-arms 'done'", start))))(...Object.values(scope))
    expect(clearDeliveredPending).toHaveBeenCalledTimes(times)
    expect(confirmDelivery).toHaveBeenCalledTimes(times)
    expect(paneConsumedDelivery.size).toBe(times)
    expect(setPaneAutoName).not.toHaveBeenCalled()
  })
})

describe('what a pane last wrote to another pane', () => {
  const REPLY = '---MSG-START--- to: boss\nall done\n---MSG-END---'
  const stamp = (at: number): string => new Date(at).toISOString()

  it('goes out before the pane is restarted, and not again when the transcript brings it late', async () => {
    const h = harness({ p: {} })
    h.unreadReplies.note('p', REPLY, START - 1_000, START)
    await h.switchTo('b')
    await pass(UNREAD_REPLY_WAIT_MS - 1_000)
    expect(h.moved).toEqual([])
    await pass(2_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(h.replies).toEqual([['p', 'boss', 'all done', false]])
    h.fns.onTurnCompleteForMessaging(h.pane('p').id, REPLY, stamp(START))
    expect(h.replies).toHaveLength(1)
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: true, replyUnread: false })
    // The same words said again are a new message.
    h.fns.onTurnCompleteForMessaging(h.pane('p').id, REPLY, stamp(Date.now()))
    expect(h.replies).toHaveLength(2)
  })

  it('is taken from the transcript when that is read in time, and a pane with nothing unread waits for nothing', async () => {
    const h = harness({ free: {}, p: {} })
    h.unreadReplies.note('p', REPLY, START - 1_000, START)
    await h.switchTo('b')
    expect(h.moved.map((m) => m.pane)).toEqual(['free'])
    await pass(1_000)
    h.fns.onTurnCompleteForMessaging('p', REPLY, stamp(START))
    await pass(500)
    expect(h.moved.map((m) => m.pane)).toContain('p')
    expect(h.replies).toEqual([['p', 'boss', 'all done', false]])
  })

  it('goes out at once when the turn ended a while ago', async () => {
    const h = harness({ p: {} })
    h.unreadReplies.note('p', REPLY, START - 1_000, START)
    await pass(MINUTE)
    await h.switchTo('b')
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(h.replies).toEqual([['p', 'boss', 'all done', false]])
  })

  it('waits for the transcript when a hook hands it on', () => {
    const h = harness({ p: {} })
    handedOn(h, { timestamp: '', msg_text: REPLY })
    expect(h.replies).toEqual([])
    expect(h.unreadReplies.waitsUntil('p')).toBeGreaterThan(0)
  })

  it('stays marked in the result of the switch when the hook did not say it and the pane went on in a copy', async () => {
    const h = harness({ p: {} })
    handedOn(h, { timestamp: '', msg_text: null })
    await h.switchTo('b')
    await pass(UNREAD_REPLY_WAIT_MS + 1_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: false, replyUnread: true, replyUnknown: true })
    h.fns.onTurnCompleteForMessaging(h.pane('p').id, 'the next turn', stamp(Date.now()), [], false, 'copy')
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ replyUnread: true, replyUnknown: true })
    // Its own conversation brings it after all.
    h.fns.onTurnCompleteForMessaging(h.pane('p').id, REPLY, stamp(START), [], false, 'sess')
    expect(h.replies).toHaveLength(1)
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ replyUnread: false, replyUnknown: false })
  })

  it('goes out before a pane chosen to move to another account is stopped', async () => {
    const h = harness({ p: {} })
    handedOn(h, { timestamp: '', msg_text: REPLY })
    const { moveFollowPanes } = appFunctions({
      ...h.scope, ...h.fns, runFollowSwitchBatch, followPaneBusy: () => false,
    }, ['moveFollowPanes', 'rebuildTakingDraft', 'followPaneNow', 'chosenPaneHeld'])
    void moveFollowPanes(['p'], 'b', new Map())
    await pass(UNREAD_REPLY_WAIT_MS + 1_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(h.replies).toHaveLength(1)
    expect(h.replies[0][3]).toBe(false)
  })

  it('does not stop a chosen pane the user began to type in, or was asked in, while that was waited for', async () => {
    const h = harness({ p: {} })
    handedOn(h, { timestamp: '', msg_text: REPLY })
    let busy = false
    const { moveFollowPanes } = appFunctions({
      ...h.scope, ...h.fns, runFollowSwitchBatch, followPaneBusy: () => busy,
    }, ['moveFollowPanes', 'rebuildTakingDraft', 'followPaneNow', 'chosenPaneHeld'])
    void moveFollowPanes(['p'], 'b', new Map())
    await pass(1_000)
    busy = true
    await pass(MINUTE)
    expect(h.replies).toHaveLength(1)
    expect(h.moved).toEqual([])
    busy = false
    await pass(3_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(h.replies).toHaveLength(1)
  })

  it.each([[['copy', 'hook']], [['hook', 'copy']]])('goes out once when a copied conversation is known only after its turn (%s)', async (order) => {
    const h = harness({ p: {} })
    h.unreadReplies.note('session:copy', REPLY, 0, START - 1_000)
    for (const by of order) handedOn(h, { timestamp: by === 'copy' ? stamp(START - 1_000) : '', msg_text: REPLY })
    expect(h.replies).toHaveLength(1)
    expect(h.unreadReplies.waitsUntil('p')).toBe(0)
    await h.switchTo('b')
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(h.replies).toHaveLength(1)
  })

  it('is not sent again when the transcript brings it to the new pane before the restart is over', async () => {
    const h = harness({ p: {} })
    h.unreadReplies.note('p', REPLY, START - 1_000, START)
    await pass(UNREAD_REPLY_WAIT_MS)
    await h.fns.sendUnreadReplies('p')
    expect(h.replies).toHaveLength(1)
    // In the list under its new id; what is known of it is still under the old one.
    h.panes.value = h.panes.value.map((p) => ({ ...p, id: 'p~9', formerPaneIds: ['p'] }))
    h.fns.onTurnCompleteForMessaging('p~9', REPLY, stamp(START))
    expect(h.replies).toHaveLength(1)
  })

  it('is not sent again when a conversation nobody marked as a copy starts with it', async () => {
    const h = harness({ p: {} })
    h.fns.onTurnCompleteForMessaging('p', REPLY, stamp(START - 1_000))
    await h.switchTo('b')
    await pass(MINUTE)
    await h.switchTo('c')
    await pass(MINUTE)
    expect(h.moved.map((m) => m.to)).toEqual(['b', 'c'])
    h.fns.onTurnCompleteForMessaging(h.pane('p').id, REPLY, stamp(START - 1_000))
    expect(h.replies).toHaveLength(1)
    h.fns.onTurnCompleteForMessaging(h.pane('p').id, REPLY, stamp(START + 1_000))
    expect(h.replies).toHaveLength(2)
  })

  it('still goes to a pane that was restarted too', async () => {
    const h = harness({ q: {}, p: {} })
    h.names.set('boss', 'q')
    h.unreadReplies.note('p', REPLY, START - 1_000, START)
    await h.switchTo('b')
    await pass(UNREAD_REPLY_WAIT_MS + 1_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['q', 'p'])
    expect(h.replies).toHaveLength(1)
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: true, replyUnread: false })
  })

  it.each([
    ['another pane has the name by now', 'boss', 'somebody-else', 'boss-pane'],
    ['this window cannot say which pane it is', 'elsewhere/boss', undefined, null],
  ])('is kept back and said to be so when %s', async (_why, to, holder, paneId) => {
    const h = harness({ p: {}, q: {} })
    const reply = REPLY.replace('boss', to)
    h.unreadReplies.note('p', reply, START - 1_000, START)
    h.paneTurnStartedAt.set('p', START - 1_000)
    if (holder) h.names.set(to, holder)
    // Not yet: no switch restarted it.
    expect(h.fns.switchPaneResult(h.pane('p')).replyUnread).toBe(false)
    await h.switchTo('b')
    await pass(UNREAD_REPLY_WAIT_MS + 2 * MINUTE)
    expect(h.moved.map((m) => m.pane).sort()).toEqual(['p', 'q'])
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({
      done: false, state: 'moved', replyUnread: true, replyUnknown: false, unsentReplies: [{ to, paneId, text: 'all done', state: 'not-sent' }],
    })
    expect(h.fns.switchPaneResult(h.pane('q'))).toMatchObject({ done: true, replyUnread: false })
    expect(h.listed).toEqual([['p', to, 'all done', 'not-sent']])
    expect(h.listedSince).toEqual([START - 1_000]) // since its turn began, not since the switch
    // Read late after all: by its name as ever, unless that is known to be another pane's.
    h.fns.onTurnCompleteForMessaging(h.pane('p').id, reply, stamp(START))
    expect(h.replies).toEqual(holder ? [] : [['p', to, 'all done', true]])
    expect(h.withdrawn).toEqual(holder ? [] : [['p', to, 'all done']])
    expect(h.fns.switchPaneResult(h.pane('p')).replyUnread).toBe(!!holder)
    h.fns.onTurnCompleteForMessaging(h.pane('p').id, reply, stamp(START))
    expect(h.replies).toHaveLength(holder ? 0 : 1)
    await h.switchTo('c')
    await pass(MINUTE)
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: true, replyUnread: false, unsentReplies: [] })
  })

  it('goes out when it names a pane of this window with its folder', async () => {
    const h = harness({ p: {}, q: {} })
    const at = (path: string, only: string): void => {
      h.panes.value = h.panes.value.map((p) => (p.id === only ? { ...p, workspacePath: path, messagingName: 'worker' } : p))
    }
    at('/work/shop/', 'q')
    expect(h.fns.replyRecipient('shop/worker')).toBe('q')
    expect(h.fns.replyRecipient('other/worker')).toBe(null)
    h.names.set('shop/worker', 'boss-pane') // a pane may be called that itself
    expect(h.fns.replyRecipient('shop/worker')).toBe('boss-pane')
    h.names.delete('shop/worker')
    at('/else/shop', 'p')
    expect(h.fns.replyRecipient('shop/worker')).toBe(null)
  })

  it('is still said to be kept back after the restart was tried twice', async () => {
    const h = harness({ p: {} })
    h.unreadReplies.note('p', REPLY.replace('boss', 'elsewhere/boss'), START - 1_000, START)
    await pass(UNREAD_REPLY_WAIT_MS)
    await h.fns.sendUnreadReplies('p')
    await h.switchTo('b')
    await pass(MINUTE)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: false, replyUnread: true, unsentReplies: [{ to: 'elsewhere/boss' }] })
    expect(h.listed).toHaveLength(1)
    await h.switchTo('c')
    await pass(MINUTE)
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: true, replyUnread: false, unsentReplies: [] })
  })

  it('goes out once when it was sent ahead, read late, and brought again by a copy', async () => {
    const h = harness({ p: {} })
    h.unreadReplies.note('p', REPLY, START - 1_000, START)
    await pass(UNREAD_REPLY_WAIT_MS)
    await h.switchTo('b')
    await pass(MINUTE)
    expect(h.replies).toHaveLength(1)
    for (let i = 0; i < 2; i++) h.fns.onTurnCompleteForMessaging(h.pane('p').id, REPLY, stamp(START))
    expect(h.replies).toHaveLength(1)
  })

  it('goes out for each of two turns that said the same, none of them read in time', async () => {
    const h = harness({ p: {} })
    h.unreadReplies.note('p', REPLY, START - 3_000, START - 2_000)
    h.unreadReplies.note('p', REPLY, START - 1_000, START)
    await pass(UNREAD_REPLY_WAIT_MS)
    await h.switchTo('b')
    await pass(MINUTE)
    expect(h.replies).toHaveLength(2)
    for (const at of [START - 2_000, START]) h.fns.onTurnCompleteForMessaging(h.pane('p').id, REPLY, stamp(at))
    expect(h.replies).toHaveLength(2)
  })

  it('of a copied conversation is kept back when the name went to another pane before it was known', () => {
    const h = harness({ p: {} })
    const start = source.indexOf("if (ev?.event_type === 'turn_complete' && !ev.pane_id")
    const scope: Record<string, unknown> = { ...h.scope, ev: { event_type: 'turn_complete', session_id: 'copy', text: REPLY } }
    new Function(...Object.keys(scope), compile(source.slice(start, source.indexOf('if (!ev?.pane_id) return', start))))(...Object.values(scope))
    h.names.set('boss', 'somebody-else')
    handedOn(h, { timestamp: stamp(START), msg_text: REPLY })
    expect(h.replies).toEqual([])
    expect(h.fns.switchPaneResult(h.pane('p')).replyUnread).toBe(true)
    expect(h.listed).toEqual([['p', 'boss', 'all done', 'not-sent']])
    // A backend that starts anew reads the transcript again.
    h.fns.onTurnCompleteForMessaging('p', REPLY, stamp(START))
    expect(h.replies).toEqual([])
    expect(h.withdrawn).toEqual([])
  })

  it.each([[START - 7_000, START - 7_000], [undefined, 0]])('that may be an old one is listed as failed, and stays so when it is brought again (turn begun %s)', (began, since) => {
    const h = harness({ p: {} })
    const words = `${REPLY}\nand one last thing`
    for (let i = 0; i < 2; i++) handedOn(h, { timestamp: stamp(START), held_back_text: words, held_back_since: began })
    expect(h.replies).toEqual([])
    expect(h.withdrawn).toEqual([])
    expect(h.listed[0]).toEqual(['p', 'boss', 'all done', 'unconfirmed'])
    expect(new Set(h.listedSince)).toEqual(new Set([since]))
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ replyUnread: true, unsentReplies: [{ to: 'boss' }] })
  })

  it('that may be an old one is listed again for another turn that said the same', () => {
    const h = harness({ p: {} })
    for (const began of [START - 7_000, START - 1_000]) handedOn(h, { timestamp: stamp(START), held_back_text: REPLY, held_back_since: began })
    expect(h.listedSince).toEqual([START - 7_000, START - 1_000])
    expect(h.fns.switchPaneResult(h.pane('p')).unsentReplies).toHaveLength(2)
  })

  // Told of by the backend, unless it was read again after a restart.
  it.each([[true, ['telegram:alice', 'mobile:p1', 'boss']], [undefined, ['boss']]])('that may be an old one is listed for a chat and a phone when nobody told them (%s)', (untold, listed) => {
    const h = harness({ p: {} })
    const words = [...['telegram:alice', 'mobile:p1'].map((to) => REPLY.replace('boss', to)), REPLY].join('\n\n')
    handedOn(h, { timestamp: stamp(START), held_back_text: words, held_back_untold: untold })
    expect(h.replies).toEqual([])
    expect(h.listed).toEqual(listed.map((to) => ['p', to, 'all done', 'unconfirmed']))
    expect(h.fns.switchPaneResult(h.pane('p')).unsentReplies.map((r: { to: string }) => r.to)).toEqual(listed)
  })

  it('that may be an old one is listed for the pane restarted while it was found out', async () => {
    const h = harness({ p: {} })
    await h.switchTo('b')
    expect(h.pane('p').id).not.toBe('p')
    handedOn(h, { timestamp: stamp(START), held_back_text: REPLY })
    expect(h.replies).toEqual([])
    expect(h.listed).toEqual([['p', 'boss', 'all done', 'unconfirmed']])
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ replyUnread: true, unsentReplies: [{ to: 'boss' }] })
    expect(h.unreadReplies.unsent('p')).toBeUndefined()
  })

  /** The other ways a pane is reopened on another account, as App.vue has them. */
  function reopens(h: ReturnType<typeof harness>, follows: string[] = [], rebuild?: unknown) {
    const stopped: string[] = []
    const following = new Set(follows)
    const scope: Record<string, unknown> = {
      ...h.scope, ...h.fns, reopeningForUser: new Set(), runFollowSwitchBatch, followPaneBusy: () => false,
      accountFollow: Object.assign(following, { remove: (id: string) => following.delete(id) }), paneAccountFixed: (p: { id: string }) => !following.has(p.id), followDirSignedIn: () => true,
      rebuildPaneViaResume: async (id: string, o: { heldBeforeKill?: () => boolean; onReplaced?: (id: string) => void }) => {
        if (o.heldBeforeKill?.()) return 'busy'
        stopped.push(id)
        h.terms[name(id)].draft = false // its box ends with it
        o.onReplaced?.(id)
        return undefined
      },
      ...(rebuild ? { rebuildPaneViaResume: rebuild } : {}),
      claudeKeyActive: () => false, limitLeftIdle: () => false, dirSignedIn: () => true, followSwitchRows: () => [{ paneId: 'p', checked: true }],
      tellPanesOffLogin: () => false, followSessions: () => new Map(), followAccountLabel: (id: string) => id, subtreeFixTarget: () => 'b', descendantPaneIds: () => ['p'],
      subtreeFixRows: () => [{ paneId: 'p', checked: true }], followPaneInput: (p: object) => p, acp: { owns: () => false },
      followDialogRows: (rows: unknown) => rows, askFollowDialog: async () => ({ paneIds: ['p'] }),
    }
    const fns = appFunctions(scope, ['reopenForUser', 'rebuildTakingDraft', 'chosenPaneHeld', 'followPaneNow', 'toggleAccountPin', 'moveFixedAccountPane', 'fixDescendantsToAccount', 'moveFollowPanes', 'unpinAllAccountPanes', 'offerFollowSwitch'])
    let text = ''
    ast.forEachChild(function visit(node) {
      if (ts.isPropertyAssignment(node) && node.name.getText(ast) === 'continueWith') text = node.initializer.getText(ast)
      node.forEachChild(visit)
    })
    const all: Record<string, unknown> = { ...scope, ...fns }
    const continueWith = new Function(...Object.keys(all), `${compile(`const f = ${text}`)}\nreturn f`)(...Object.values(all)) as (id: string, to: string) => Promise<void>
    return { stopped, following, fns, continueWith }
  }
  type Reopens = ReturnType<typeof reopens>

  describe.each<[string, string[], (r: Reopens) => unknown]>([
    ['unpinned', [], (r) => r.fns.toggleAccountPin('p')],
    ['pinned', ['p'], (r) => r.fns.toggleAccountPin('p')],
    ['moved to another account of its own', [], (r) => r.fns.moveFixedAccountPane('p', 'b')],
    ['continued on another account', [], (r) => r.continueWith('p', 'b')],
  ])('goes out before a pane is %s', (_how, follows, press) => {
    it('and the pane is left as it is when the user began to type meanwhile', async () => {
      const h = harness({ p: {} })
      handedOn(h, { timestamp: '', msg_text: REPLY })
      const r = reopens(h, follows)
      void press(r)
      await pass(1_000)
      expect(r.stopped).toEqual([])
      h.terms.p.draft = true
      await pass(UNREAD_REPLY_WAIT_MS)
      expect(h.replies).toHaveLength(1)
      expect(r.stopped).toEqual([])
      expect([...r.following]).toEqual(follows)
      expect(h.toast).toHaveBeenCalledWith('paneMenu.why.reclaim-draft', { type: 'info' })
    })

    it('and text it held before does not keep it', async () => {
      const h = harness({ p: { draft: true } })
      handedOn(h, { timestamp: '', msg_text: REPLY })
      const r = reopens(h, follows)
      void press(r)
      void press(r)
      await pass(UNREAD_REPLY_WAIT_MS + 1_000)
      expect(h.replies).toHaveLength(1)
      expect(r.stopped).toEqual(['p'])
      expect(h.toast).not.toHaveBeenCalled()
    })
  })

  // Every way a Claude pane is moved by hand but the switch of account itself.
  describe.each<[string, string[], string, (r: Reopens) => unknown]>([
    ['unpinned', [], 'p', (r) => r.fns.toggleAccountPin('p')],
    ['pinned', ['p'], 'p', (r) => r.fns.toggleAccountPin('p')],
    ['moved to another account of its own', [], 'p', (r) => r.fns.moveFixedAccountPane('p', 'b')],
    ['continued on another account', [], 'p', (r) => r.continueWith('p', 'b')],
    ['made to follow with all others', [], 'p', (r) => r.fns.unpinAllAccountPanes()],
    ['moved after a switch, ticked in its list', [], 'p', (r) => r.fns.offerFollowSwitch('a', 'b')],
    ['fixed with its parent', ['p'], 'top', (r) => r.fns.fixDescendantsToAccount('top')],
  ])('text typed in a pane %s', (_how, follows, parent, press) => {
    /** The pane is `p`; `waits` is what the header line goes by. */
    function pressed(term: Term) {
      const h = harness(parent === 'p' ? { p: term } : { top: {}, p: term })
      const waits = () => [h.pane('p').id, 'p'].some((id) => (h.scope.carriedDrafts as ReturnType<typeof createCarriedDrafts>).has(id))
      const seen: boolean[] = []
      const real = h.scope.rebuildPaneViaResume as (id: string, o: Record<string, any>) => Promise<string | undefined>
      const r = reopens(h, follows, (id: string, o: Record<string, any>) => real(id, {
        ...o,
        forceWhenRunning: true,
        heldBeforeKill: () => {
          const held = o.heldBeforeKill?.()
          seen.push(waits())
          if (!held) leftoverStash.clearPane(id) // as spawnPane does with what the replaced pane had
          return held
        },
      }))
      const again = async () => { void r.fns.moveFixedAccountPane(h.pane('p').id, 'b'); await pass(MINUTE / 2) }
      return { h, seen, waits, again, go: async () => { void press(r); await pass(MINUTE / 2) } }
    }

    it('is back in its box, unsent, and the pane says so until it is', async () => {
      const { h, seen, waits, go } = pressed({ draft: true })
      let back = false
      const drafts = h.scope.carriedDrafts as ReturnType<typeof createCarriedDrafts>
      const { arm } = drafts
      drafts.arm = (id, text, now) => { arm(id, text, now); back = drafts.has(id) }
      await go()
      expect(h.moved).toHaveLength(1)
      expect([seen, back]).toEqual([[true], true])
      expect(h.put).toEqual([['p', TYPED]])
      expect(waits()).toBe(false)
      expect(leftoverStash.entries.value).toEqual([])
      expect(h.scope.armPaneContinue).not.toHaveBeenCalled()
    })

    it('goes to Messages when the pane does not open again', async () => {
      const { h, waits, go } = pressed({ draft: true, opensFail: 1 })
      await go()
      expect(leftoverStash.entries.value).toMatchObject([{ paneId: 'p', text: TYPED }])
      expect(h.put).toEqual([])
      expect(waits()).toBe(false)
    })

    it.each([[undefined, 'p~1'], [1, 'p']])('leaves what Messages had of the pane there (failed opens: %s)', async (opensFail, on) => {
      const { go } = pressed({ draft: true, opensFail })
      leftoverStash.add('p', 'P', 'kept before')
      await go()
      expect(leftoverStash.entries.value.map((e) => [e.paneId.replace(/~\d+$/, '~1'), e.paneName, e.text]))
        .toEqual([[on, 'P', 'kept before'], ...(opensFail ? [['p', 'p', TYPED]] : [])])
    })

    it('that could not go back in the box is still in Messages after the pane is moved once more', async () => {
      const { h, go, again } = pressed({ draft: true, unread: true })
      await go()
      expect(leftoverStash.entries.value).toMatchObject([{ paneId: h.pane('p').id, text: TYPED }])
      await again()
      expect(h.moved).toHaveLength(2)
      expect(leftoverStash.entries.value).toMatchObject([{ paneId: h.pane('p').id, text: TYPED }])
    })

    it('is not made up when there was none', async () => {
      const { h, seen, waits, go } = pressed({})
      await go()
      expect(h.moved).toHaveLength(1)
      expect([seen, h.put, leftoverStash.entries.value, waits()]).toEqual([[false], [], [], false])
    })
  })

  it('goes out before a sub-pane is fixed with its parent, which waits for what is typed meanwhile', async () => {
    const h = harness({ top: {}, p: {} })
    handedOn(h, { timestamp: '', msg_text: REPLY })
    const r = reopens(h, ['p'])
    void r.fns.fixDescendantsToAccount('top')
    await pass(1_000)
    h.terms.p.draft = true
    await pass(MINUTE / 2)
    expect(h.replies).toHaveLength(1)
    expect(r.stopped).toEqual([])
    expect([...r.following]).toEqual(['p'])
    h.terms.p.draft = false
    await pass(3_000)
    expect(r.stopped).toEqual(['p'])
    expect([...r.following]).toEqual([])
  })

  it('goes out before an agent unpins a pane, which takes along what is typed meanwhile', async () => {
    const h = harness({ p: {} })
    handedOn(h, { timestamp: '', msg_text: REPLY })
    const following = new Set<string>()
    const { unfixAgentPaneAccount } = appFunctions({
      ...h.scope, ...h.fns, accountFollow: Object.assign(following, { remove: (id: string) => following.delete(id) }), paneAccountFixed: (p: { id: string }) => !following.has(p.id),
      tellPanesOffLogin: () => false,
    }, ['unfixAgentPaneAccount', 'agentMoveWaits'])
    const done = unfixAgentPaneAccount('p')
    await pass(1_000)
    h.terms.p.draft = true
    await pass(MINUTE / 2)
    expect(await done).toBeUndefined()
    expect(h.replies).toHaveLength(1)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(h.put).toEqual([['p', TYPED]])
  })

  it('leaves a pane an agent unpins fixed while a turn is running in it', async () => {
    const h = harness({ p: { turn: true } })
    const following = new Set<string>()
    const { unfixAgentPaneAccount } = appFunctions({
      ...h.scope, ...h.fns, accountFollow: Object.assign(following, { remove: (id: string) => following.delete(id) }), paneAccountFixed: () => true,
    }, ['unfixAgentPaneAccount', 'agentMoveWaits'])
    expect(await unfixAgentPaneAccount('p')).toBe('busy')
    expect(h.moved).toEqual([])
    expect([...following]).toEqual([])
  })

  it('is not sent on a guess when the transcript went on without it, and said to be unconfirmed', async () => {
    const h = harness({ p: {} })
    h.unreadReplies.note('p', `${REPLY}\n${REPLY.replace('boss', 'telegram:alice')}`, START - 1_000, START)
    h.fns.onTurnCompleteForMessaging('p', 'and on to the next thing', stamp(START + 1_000))
    await h.switchTo('b')
    await pass(MINUTE)
    expect(h.replies).toEqual([])
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({
      done: false, replyUnread: true, replyUnknown: false, unsentReplies: [{ to: 'boss', text: 'all done', state: 'unconfirmed' }],
    })
    expect(h.listed).toEqual([['p', 'boss', 'all done', 'unconfirmed']])
  })

  it('goes out after all when it was unconfirmed and the transcript does bring it', async () => {
    const h = harness({ p: {} })
    h.unreadReplies.note('p', REPLY, START - 1_000, START)
    h.fns.onTurnCompleteForMessaging('p', 'and on to the next thing', stamp(START + 1_000))
    await h.switchTo('b')
    await pass(MINUTE)
    expect(h.fns.switchPaneResult(h.pane('p')).replyUnread).toBe(true)
    for (let i = 0; i < 2; i++) h.fns.onTurnCompleteForMessaging(h.pane('p').id, REPLY, stamp(START))
    expect(h.replies).toEqual([['p', 'boss', 'all done', true]])
    expect(h.listed).toEqual([['p', 'boss', 'all done', 'unconfirmed']])
    expect(h.withdrawn).toEqual([['p', 'boss', 'all done']])
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: true, replyUnread: false, unsentReplies: [] })
  })

  it('is not sent again when a copy first brings an older turn that said the same', async () => {
    const h = harness({ p: {} })
    h.fns.onTurnCompleteForMessaging('p', REPLY, stamp(START - 10_000))
    h.unreadReplies.note('p', REPLY, START - 1_000, START)
    await pass(UNREAD_REPLY_WAIT_MS)
    await h.switchTo('b')
    await pass(MINUTE)
    expect(h.replies).toHaveLength(2)
    for (const at of [START - 10_000, START]) h.fns.onTurnCompleteForMessaging(h.pane('p').id, REPLY, stamp(at))
    expect(h.replies).toHaveLength(2)
  })

  it('is said to be unread when nobody told what it was', async () => {
    const h = harness({ p: {} })
    h.unreadReplies.note('p', null, START - 1_000, START)
    await h.switchTo('b')
    await pass(UNREAD_REPLY_WAIT_MS + 1_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: false, state: 'moved', replyUnread: true, replyUnknown: true, unsentReplies: [] })
    // No failure is listed: the workspace's log says which pane it was.
    expect(h.listed).toEqual([])
    expect(h.lines().filter((l: any) => l.details.line.includes('p: its last words are not known'))).toHaveLength(1)
    h.fns.onTurnCompleteForMessaging(h.pane('p').id, REPLY, stamp(START))
    expect(h.replies).toHaveLength(1)
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: true, replyUnread: false })
  })
})

describe('what a pane wrote to another pane before its last words', () => {
  const to = (who: string, words: string): string => `---MSG-START--- to: ${who}\n${words}\n---MSG-END---`
  const stamp = (at: number): string => new Date(at).toISOString()
  const item = (text: string, at = START - 500): TurnMsgItem => ({ text, timestamp: stamp(at) })
  /** Where the turn wrote: before its last words, in them, or both. */
  const TURNS: Array<[string, string, TurnMsgItem[], string[]]> = [
    ['before them', '', [item(to('boss', 'early'))], ['early']],
    ['in them', to('boss', 'last'), [], ['last']],
    ['in both', to('boss', 'last'), [item(to('boss', 'early'))], ['early', 'last']],
    ['the same in both', to('boss', 'early'), [item(to('boss', 'early'))], ['early']],
  ]
  const said = (h: ReturnType<typeof harness>): string[] => h.replies.map((r) => r[2])

  it.each(TURNS)('goes out once before the restart, read late or not (%s)', async (_where, text, items, words) => {
    const h = harness({ p: {} })
    h.unreadReplies.note('p', text, START - 1_000, START, items)
    await h.switchTo('b')
    await pass(UNREAD_REPLY_WAIT_MS + 1_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(said(h)).toEqual(words)
    // The transcript's own, late, in one go; then a copy of the conversation.
    for (let i = 0; i < 2; i++) h.fns.onTurnCompleteForMessaging(h.pane('p').id, text || 'all done', stamp(START), items)
    expect(said(h)).toEqual(words)
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: true, replyUnread: false })
  })

  it.each(TURNS)('is taken from the transcript when that is in time, also in two halves (%s)', async (_where, text, items, words) => {
    const h = harness({ p: {} })
    h.unreadReplies.note('p', text, START - 1_000, START, items)
    h.fns.onTurnCompleteForMessaging('p', '', stamp(START - 10), items)
    h.fns.onTurnCompleteForMessaging('p', text || 'all done', stamp(START), items)
    expect(said(h)).toEqual(words)
    expect(h.unreadReplies.waitsUntil('p')).toBe(0)
    await h.switchTo('b')
    await pass(MINUTE)
    expect(said(h)).toEqual(words)
  })

  it.each(TURNS)('is not waited for when the transcript was ahead of the hook (%s)', (_where, text, items, words) => {
    const h = harness({ p: {} })
    h.fns.onTurnCompleteForMessaging('p', text || 'all done', stamp(START), items)
    h.unreadReplies.note('p', text, START - 1_000, START, items)
    expect(h.unreadReplies.waitsUntil('p')).toBe(0)
    expect(said(h)).toEqual(words)
  })

  it.each(TURNS)('goes out once of a conversation known only after its turn (%s)', async (_where, text, items, words) => {
    const h = harness({ p: {} })
    h.unreadReplies.note('session:copy', text || 'all done', 0, START, items)
    handedOn(h, { timestamp: stamp(START), msg_text: text, msg_items: items })
    expect(said(h)).toEqual(words)
    h.fns.onTurnCompleteForMessaging('p', text || 'all done', stamp(START), items)
    expect(said(h)).toEqual(words)
  })

  it('is two messages when an earlier turn had said the same', async () => {
    const h = harness({ p: {} })
    const [old, now] = [item(to('boss', 'early'), START - 9_000), item(to('boss', 'early'))]
    h.fns.onTurnCompleteForMessaging('p', 'all done', stamp(START - 8_000), [old])
    h.unreadReplies.note('p', '', START - 1_000, START, [now])
    await h.switchTo('b')
    await pass(UNREAD_REPLY_WAIT_MS + 1_000)
    expect(said(h)).toEqual(['early', 'early'])
    h.fns.onTurnCompleteForMessaging(h.pane('p').id, 'all done', stamp(START - 8_000), [old])
    h.fns.onTurnCompleteForMessaging(h.pane('p').id, 'all done', stamp(START), [now])
    expect(said(h)).toEqual(['early', 'early'])
  })

  it.each(['restarted', 'claimed'])('keeps back only the one whose name is another pane\'s by now (%s)', async (how) => {
    const h = harness({ p: {} })
    h.names.set('peer', 'peer-pane')
    const both = item(`${to('boss', 'for boss')}\n${to('peer', 'for peer')}`)
    h.unreadReplies.note(how === 'claimed' ? 'session:copy' : 'p', '', START - 1_000, START, [both])
    h.names.set('peer', 'somebody-else')
    if (how === 'claimed') handedOn(h, { timestamp: stamp(START), msg_text: '', msg_items: [both] })
    else {
      await h.switchTo('b')
      await pass(UNREAD_REPLY_WAIT_MS + 1_000)
    }
    expect(said(h)).toEqual(['for boss'])
    expect(h.fns.switchPaneResult(h.pane('p')).unsentReplies).toMatchObject([{ to: 'peer', text: 'for peer', state: 'not-sent' }])
    for (let i = 0; i < 2; i++) h.fns.onTurnCompleteForMessaging(h.pane('p').id, '', stamp(START), [both])
    expect(said(h)).toEqual(['for boss'])
  })

  it('stays listed as not sent when the turn it was kept back from is read again', () => {
    const h = harness({ p: {} })
    h.names.set('peer', 'peer-pane')
    const both = item(`${to('boss', 'for boss')}\n${to('peer', 'for peer')}`)
    h.unreadReplies.note('session:copy', '', START - 1_000, START, [both])
    h.names.set('peer', 'somebody-else')
    handedOn(h, { timestamp: stamp(START), msg_text: '', msg_items: [both] })
    expect(h.listed).toEqual([['p', 'peer', 'for peer', 'not-sent']])
    for (const text of ['', 'all done']) h.fns.onTurnCompleteForMessaging('p', text, stamp(START), [both])
    expect(said(h)).toEqual(['for boss'])
    expect(h.withdrawn).toEqual([])
  })

  it('is listed and not sent when it may be an old one, once for a turn end in two halves', () => {
    const h = harness({ p: {} })
    const early = [item(to('boss', 'early'))]
    for (const text of ['', to('boss', 'last')]) handedOn(h, { timestamp: stamp(START), held_back_text: text, held_back_items: early })
    expect(h.replies).toEqual([])
    expect(h.listed).toEqual([['p', 'boss', 'early', 'unconfirmed'], ['p', 'boss', 'last', 'unconfirmed']])
    expect(h.fns.switchPaneResult(h.pane('p')).unsentReplies).toHaveLength(2)
  })

  it.each([undefined, START - 7_000])('is not left as unsent when only the first half of its turn end was held back (turn begun %s)', (began) => {
    const h = harness({ p: {} })
    const early = [item(to('boss', 'early'))]
    handedOn(h, { timestamp: stamp(START - 100), held_back_text: '', held_back_items: early, held_back_since: began })
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ replyUnread: true, unsentReplies: [{ to: 'boss', text: 'early' }] })
    for (let i = 0; i < 2; i++) h.fns.onTurnCompleteForMessaging('p', to('boss', 'last'), stamp(START), early)
    expect(said(h)).toEqual(['early', 'last'])
    expect(h.withdrawn).toEqual([['p', 'boss', 'early']])
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ replyUnread: false, unsentReplies: [] })
  })

  it.each([[true, ['telegram:alice', 'boss']], [undefined, ['boss']]])('is listed for a chat too when nobody told it, once each (untold %s)', (untold, listed) => {
    const h = harness({ p: {} })
    const early = [item(to('telegram:alice', 'early')), item(to('boss', 'early'))]
    for (let i = 0; i < 2; i++) handedOn(h, { timestamp: stamp(START), held_back_text: '', held_back_items: early, held_back_untold: untold })
    expect(h.replies).toEqual([])
    expect(h.listed).toEqual(listed.map((name) => ['p', name, 'early', 'unconfirmed']))
  })

  it('stays listed when a later turn says the same words', () => {
    const h = harness({ p: {} })
    handedOn(h, { timestamp: stamp(START), held_back_text: '', held_back_items: [item(to('boss', 'early'))] })
    h.fns.onTurnCompleteForMessaging('p', to('boss', 'early'), stamp(START + 60_000))
    expect(said(h)).toEqual(['early'])
    expect(h.fns.switchPaneResult(h.pane('p')).unsentReplies).toHaveLength(1)
  })
})

describe('what is said of a switch afterwards', () => {
  it('is done for a pane on its newest conversation only', async () => {
    const h = harness({ p: {}, q: { asked: null }, r: { asked: true } })
    await h.switchTo('b')
    await pass(MINUTE)
    // Asked for every pane, marked or not; one with a newer conversation is left alone.
    expect(h.moved.map((m) => m.pane).sort()).toEqual(['p', 'q'])
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: true, state: 'moved', told: 'none', conversation: 'latest' })
    expect(h.fns.switchPaneResult(h.pane('q'))).toMatchObject({ done: false, state: 'moved', conversation: 'unknown' })
    expect(h.fns.switchPaneResult(h.pane('r'))).toMatchObject({ done: false, state: 'newer-conversation', conversation: 'newer' })
  })

  it('does not name the background work of the switch before', async () => {
    const h = harness({ p: { background: true } }, { sends: true })
    await h.switchTo('b')
    h.chip('p')!.press()
    await pass(MINUTE)
    expect(h.sent).toHaveLength(1)
    expect(h.fns.switchPaneResult(h.pane('p')).stoppedTasks).toEqual(['task-p'])
    await h.switchTo('c')
    await pass(MINUTE)
    expect(h.moved.map((m) => m.to)).toEqual(['b', 'c'])
    expect(h.fns.switchPaneResult(h.pane('p')).stoppedTasks).toEqual([])
  })

  it('asks again for a pane on a new copy when the first lookup goes unanswered', async () => {
    const h = harness({ p: { unanswered: 1 }, never: { unanswered: Infinity } })
    await h.switchTo('b')
    expect(h.moved).toEqual([])
    expect(h.state('p')).toBe('queued')
    await pass(MINUTE)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: true, state: 'moved', conversation: 'latest' })
    await pass(30 * MINUTE)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(h.fns.switchPaneResult(h.pane('never'))).toMatchObject({ done: false, state: 'queued', conversation: 'unknown' })
  })

  it('has nobody pick a conversation the pane moves to by itself', async () => {
    const h = harness({ p: { newer: true } })
    ;(h.scope.cliProfilesApi as { defaultProfileId: () => string }).defaultProfileId = () => 'b'
    expect(h.chip('p')).toMatchObject({ state: 'newer-conversation' })
    expect(h.fns.switchPanesWaiting('claude')).toMatchObject([{ waiting_for: 'newer-conversation' }])
    h.newerSessions.set('sess', { follows: true })
    expect(h.chip('p')!.state).not.toBe('newer-conversation')
    expect(h.fns.switchPanesWaiting('claude')).toEqual([])
  })

  it('names the background work a pane waits for, and what was stopped for it', async () => {
    const h = harness({ p: { background: true } })
    await h.switchTo('b')
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: false, state: 'background', waitingTasks: ['task-p'], stoppedTasks: [] })
    h.chip('p')!.press()
    await pass(2_000)
    expect(h.fns.switchPaneResult(h.pane('p'))).toMatchObject({ done: true, state: 'moved', waitingTasks: [], stoppedTasks: ['task-p'] })
  })

  it('tells the agent that asked which panes wait and for what', async () => {
    const h = harness({
      free: {}, turn: { turn: true }, work: { background: true }, asks: { question: 'open' }, prompt: { awaiting: true }, fixed: { fixed: true },
    })
    ;(h.scope.cliProfilesApi as { defaultProfileId: () => string }).defaultProfileId = () => 'b'
    expect(h.fns.switchPanesWaiting('claude')).toEqual([
      { pane: 'turn', waiting_for: 'turn' },
      { pane: 'work', waiting_for: 'background', tasks: ['task-work'] },
      { pane: 'prompt', waiting_for: 'user' },
    ])
  })
})

describe('background work a restart stopped', () => {
  it('is said on the pane until the turn after the one that carries it on', async () => {
    const h = harness({ p: { atLimit: true, sentence: true, background: true } })
    await h.switchTo('b')
    const id = h.pane('p').id
    expect(h.chip('p')).toMatchObject({ state: 'background-stopped', account: 'Account b' })
    h.pending.turn(id, 'agent_active', 'user')
    h.pending.turn(id, 'turn_complete')
    // The log's own lines of that turn can come after its end.
    h.pending.turn(id, 'agent_active', 'assistant')
    h.pending.turn(id, 'agent_active', 'background:end')
    expect(h.state('p')).toBe('background-stopped')
    h.pending.turn(id, 'agent_active', 'user')
    expect(h.chip('p')).toBeUndefined()
  })

  it('is dismissed by a press, without a question', async () => {
    const h = harness({ p: { atLimit: true, sentence: true, background: true } })
    await h.switchTo('b')
    h.chip('p')!.press()
    expect(h.chip('p')).toBeUndefined()
    expect(h.confirm).not.toHaveBeenCalled()
  })
})

describe('the log', () => {
  it('has every pane\'s listing, reason and result in its own workspace, without account names', async () => {
    const h = harness({ p: { fails: ['locked', 'locked', 'locked'] } })
    await h.switchTo('b')
    await pass(3 * MINUTE)
    const lines = h.lines()
    expect(lines.every((l) => l.workspace_path === '/ws/one' && l.event_type === 'orchestrator_log')).toBe(true)
    const text = lines.map((l) => l.details.line as string)
    expect(text.filter((l) => l.includes('reason=locked'))).toHaveLength(1)
    expect(text.at(-1)).toMatch(/moved after=\d+s target=b try=3$/)
    expect(text.join('\n')).not.toMatch(/@|Account/)
  })

  it('has an agent\'s switch too', async () => {
    const h = harness({ p: {} })
    await h.switchTo('b', { unattended: true })
    expect(h.lines().map((l) => l.details.line)).toEqual([
      '⟳ account-switch p queued target=b try=0', expect.stringMatching(/^⟳ account-switch \S+ moved after=0s target=b try=0$/),
    ])
  })
})

describe('a pane on a dialog its badge does not show', () => {
  it('is left to the user by a follow-up nobody asked for, and moves once it is closed', async () => {
    const h = harness({ p: { turn: true, held: true } })
    await h.switchTo('b', { forced: false })
    h.terms.p.turn = false
    h.terms.p.held = false
    h.terms.p.dialog = true
    h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' })
    await pass(2 * MINUTE)
    expect(h.moved).toEqual([])
    expect(h.state('p')).toBe('needs-user')
    h.terms.p.dialog = false
    await pass(MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('is left to the user by a switch the user asked for too, and moves once it is closed', async () => {
    const h = harness({ p: { dialog: true } })
    await h.switchTo('b')
    await pass(MINUTE)
    expect(h.moved).toEqual([])
    h.terms.p.dialog = false
    await pass(MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })
})

describe('a switch that restarts no pane by itself', () => {
  // What an automatic switch sends; a quiet one by hand names no panes at all.
  it.each([[[], 1], [undefined, 0]])('has the panes of this window looked at when it was automatic (%j)', async (hotSwitchedPanes, looks) => {
    const h = harness({ p: {} })
    await h.switchTo('b', { forced: false, hotSwitchedPanes })
    expect(vi.mocked(h.scope.schedulePaneRecoveryCheck as (...args: unknown[]) => void).mock.calls)
      .toEqual(Array(looks).fill(['switch', { agentKey: 'claude', bulk: true }]))
  })
})

describe('a dialog the badge does not show, in a switch somebody asked for', () => {
  it.each([['the user', {}], ['an agent', { unattended: true }]])('keeps only its own pane when %s switches', async (_who, ask) => {
    const h = harness({ p: { dialog: true }, limited: { dialog: true, atLimit: true }, free: {} })
    await h.switchTo('b', ask)
    await pass(10 * MINUTE)
    expect(h.moved.map((m) => m.pane)).toEqual(['free'])
    // Not even begun: it waits as any other prompt does.
    expect(h.tries.map((t) => t.pane)).toEqual(['free'])
    for (const id of ['p', 'limited']) expect(h.chip(id)).toMatchObject({ state: 'needs-user', account: 'Account b' })
  })

  it.each([['the user asked for', true], ['nobody asked for', false]])('that opens while the pane is being reopened keeps it too, in a switch %s', async (_who, asked) => {
    const h = harness({ p: {} })
    h.terms.p.meanwhile = () => { h.terms.p.dialog = true; h.terms.p.meanwhile = undefined }
    await h.switchTo('b', asked ? {} : { forced: false })
    if (!asked) h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' })
    await pass(5 * MINUTE)
    expect(h.moved).toEqual([])
    expect(h.state('p')).toBe('needs-user')
    h.terms.p.dialog = false
    await pass(MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b' }])
  })

  it('keeps a pane an agent unpins as it is', async () => {
    const h = harness({ p: { dialog: true } })
    const following = new Set<string>()
    const { unfixAgentPaneAccount } = appFunctions({
      ...h.scope, ...h.fns, accountFollow: Object.assign(following, { remove: (id: string) => following.delete(id) }), paneAccountFixed: () => true,
    }, ['unfixAgentPaneAccount', 'agentMoveWaits'])
    expect(await unfixAgentPaneAccount('p')).toBe('busy')
    expect(h.moved).toEqual([])
    expect([...following]).toEqual([])
  })
})

// followPaneBusy is the real one here: the badge and the message gate read all of these as free.
describe('a pane chosen to move along', () => {
  const chosen = (h: ReturnType<typeof harness>) => {
    const { moveFollowPanes } = appFunctions({
      ...h.scope, ...h.fns, runFollowSwitchBatch,
    }, ['moveFollowPanes', 'rebuildTakingDraft', 'followPaneNow', 'chosenPaneHeld', 'followPaneBusy'])
    void moveFollowPanes(['p'], 'b', new Map())
  }
  const HELD: Array<[string, Partial<Term>, Partial<Term>]> = [
    ['background work that has been quiet for long', { background: true, quiet: true }, { background: false }],
    ['a dialog the badge does not show', { dialog: true }, { dialog: false }],
  ]

  it.each(HELD)('waits for %s', async (_what, held, over) => {
    const h = harness({ p: { ...held } })
    chosen(h)
    await pass(10 * MINUTE)
    expect(h.moved).toEqual([])
    Object.assign(h.terms.p, over)
    await pass(5_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
  })

  it.each(HELD)('stays, and that is said, after 30 minutes of %s', async (_what, held, over) => {
    const h = harness({ p: { ...held } })
    chosen(h)
    await pass(31 * MINUTE)
    expect(h.toast).toHaveBeenCalledWith('account-follow.done-partial', { type: 'error' })
    Object.assign(h.terms.p, over)
    await pass(MINUTE)
    expect(h.moved).toEqual([])
  })

  it('waits for a turn that prints nothing', async () => {
    const h = harness({ p: { turn: true, still: true, activeAt: START } })
    chosen(h)
    await pass(10 * MINUTE)
    expect(h.moved).toEqual([])
    Object.assign(h.terms.p, { turn: false, endedAt: Date.now() })
    await pass(5_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
  })

  it('does not wait for a turn its usage limit ended', async () => {
    const h = harness({ p: { turn: true, still: true, activeAt: START, sentence: true } })
    chosen(h)
    await pass(3 * MINUTE)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
  })
})

// The quota badge's "Switch account", and a pane fixed to an account that ran out.
describe('a pane moved off the account whose limit it ran into', () => {
  const move = (h: ReturnType<typeof harness>, atLimit = true) => {
    const rebuild = vi.fn(h.scope.rebuildPaneViaResume as (id: string, opts: Record<string, unknown>) => Promise<string | undefined>)
    const { moveFollowPanes } = appFunctions({
      ...h.scope, ...h.fns, runFollowSwitchBatch, rebuildPaneViaResume: rebuild, limitBackedByErroredTurn: () => false, foundLimitStopped: new Map(), paneOnPaidLimitMenu: () => false, quotaQuestionSaidAt: new Map(),
    }, ['moveFollowPanes', 'rebuildTakingDraft', 'followPaneNow', 'chosenPaneHeld', 'followPaneBusy', 'limitLeftIdle', 'limitStoppedCli', 'quotaQuestionGoes', 'quotaAnswerBegun', 'quotaDraftGoes', 'quotaPaneHold', 'paneInTurn'])
    void moveFollowPanes(['p'], 'b', new Map(), undefined, undefined, atLimit)
    return rebuild
  }

  it.each([
    ['running', { background: true, sentence: true }],
    ['quiet for long', { background: true, quiet: true, sentence: true }],
  ])('goes at once from background work %s, and its CLI is told what ended', async (_what, term) => {
    const h = harness({ p: term })
    const rebuild = move(h)
    await pass(5_000)
    expect(h.moved.map((m) => m.pane)).toEqual(['p'])
    expect(rebuild.mock.lastCall![1]).toMatchObject({ tellStopped: true })
  })

  it.each([
    ['only its account is spent', { background: true, atLimit: true }],
    ['it is at work again', { background: true, sentence: true, turn: true, activeAt: START }],
    ['the user typed in it', { background: true, sentence: true, draft: true }],
    ['the user has a dialog open in it', { background: true, dialog: true, atLimit: true }],
  ])('waits while %s', async (_what, term) => {
    const h = harness({ p: term })
    move(h)
    await pass(10 * MINUTE)
    expect(h.moved).toEqual([])
  })

  it('waits when it only goes along with a switch the user made', async () => {
    const h = harness({ p: { background: true, sentence: true } })
    move(h, false)
    await pass(10 * MINUTE)
    expect(h.moved).toEqual([])
  })
})

describe('a window reload in the middle of a switch', () => {
  it('follows the panes still on the old account again, each once, and leaves the rest', async () => {
    const statement = ast.statements.find((n) => ts.isExpressionStatement(n) && n.getText(ast).includes('switchReloadSeen'))
    expect(statement, 'App.vue looks at reattached panes').toBeDefined()
    // `follower` came back without an account of its own, as a restore leaves it.
    const h = harness({
      follower: { turn: true }, moved: {}, pinned: { fixed: true }, quiet: { background: true, quiet: true }, asks: {}, free: {},
    })
    await h.switchTo('b', { forced: false })
    await pass(3 * MINUTE)
    for (const p of h.panes.value) p.profileId = ''
    const refs = reactive<Record<string, Record<string, unknown>>>({})
    const known = reactive(new Set<string>())
    const restart = vi.fn(h.fns.restartAgentPanes)
    const scope: Record<string, unknown> = {
      ...h.scope, ...h.fns, watch, paneRefs: refs, backgroundTasksKnown: known, switchReloadSeen: new Set(), restartAgentPanes: restart,
    }
    new Function(...Object.keys(scope), compile(statement!.getText(ast)))(...Object.values(scope))
    refs.follower = { attachedProfileId: 'a' }
    refs.moved = { attachedProfileId: 'b' }
    refs.pinned = { attachedProfileId: 'a' }
    for (const id of ['quiet', 'asks', 'free']) refs[id] = { attachedProfileId: 'a' }
    await nextTick()
    // Not before the backend said which background work still runs.
    expect(restart).not.toHaveBeenCalled()
    for (const id of ['follower', 'moved', 'pinned', 'quiet', 'asks', 'free']) known.add(id)
    await nextTick()
    await pass(1_000)
    // `asks` read idle until this first look at its screen.
    expect(h.tries).toEqual([])
    h.terms.asks.question = 'open'
    await pass(5_000)
    expect(h.state('follower')).toBe('waiting-turn')
    expect(h.moved.map((m) => m.pane)).toEqual(['free'])
    h.terms.follower.turn = false
    await pass(10 * MINUTE)
    expect(h.moved.map((m) => m.pane)).toEqual(['free', 'follower'])
    expect(h.state('quiet')).toBe('background')
    expect(h.terms.quiet.background).toBe(true)
    expect(h.state('asks')).toBe('needs-user')
    expect(h.terms.asks.question).toBe('open')
    expect(restart).toHaveBeenCalledTimes(1)
  })

  // In 0.2.59 a reload restarted none of them, so none may begin to charge now.
  it('puts one on the old account on the login while the key is what new panes start on, and leaves one on the key', async () => {
    const statement = ast.statements.find((n) => ts.isExpressionStatement(n) && n.getText(ast).includes('switchReloadSeen'))
    const h = harness({ old: {}, onKey: {} }, { newPanesOn: 'key' })
    const refs = reactive<Record<string, Record<string, unknown>>>({ old: { attachedProfileId: 'a' }, onKey: { attachedProfileId: 'key' } })
    const known = reactive(new Set<string>())
    const restart = vi.fn(h.fns.restartAgentPanes)
    // The switch to b was made before the reload.
    const cliProfilesApi = { ...(h.scope.cliProfilesApi as object), defaultProfileId: () => 'b' }
    const scope: Record<string, unknown> = {
      ...h.scope, ...h.fns, cliProfilesApi, watch, paneRefs: refs, backgroundTasksKnown: known, switchReloadSeen: new Set(), restartAgentPanes: restart,
    }
    new Function(...Object.keys(scope), compile(statement!.getText(ast)))(...Object.values(scope))
    for (const id of ['old', 'onKey']) known.add(id)
    await nextTick()
    await pass(10 * MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'old', onLogin: true }])
  })
})

describe('a pane on another account while an API key is what new panes start on', () => {
  it('follows onto the login, not onto that key, and has its mark meanwhile', async () => {
    const h = harness({ p: { turn: true } }, { newPanesOn: 'key' })
    // The check itself runs a while later; what it leaves behind is followed.
    vi.mocked(h.scope.schedulePaneRecoveryCheck as () => void)
      .mockImplementation(() => h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' }))
    await h.switchTo('b', { forced: false, hotSwitchedPanes: [] })
    expect(h.fns.switchPendingChip(h.pane('p'))).toMatchObject({ account: 'Account b' })
    h.terms.p.turn = false
    await pass(MINUTE)
    expect(h.moved).toMatchObject([{ pane: 'p', to: 'b', onLogin: true }])
  })

  it('is left alone when it is on that key', async () => {
    const h = harness({ p: {} }, { newPanesOn: 'key' })
    await h.switchTo('b', { unattended: false, forced: false })
    await pass(MINUTE)
    const tries = h.tries.length
    h.pane('p').profileId = 'key'
    expect(h.fns.switchLeftBehind(h.pane('p'))).toBe(false)
    h.fns.followPanesLeftBehind({ reason: 'switch', agentKey: 'claude' })
    await pass(5 * MINUTE)
    expect(h.tries).toHaveLength(tries)
  })

  // They named the account: a pane that ran on that key goes there too.
  it.each([
    ['the old account', 'a', false], ['the old account', 'a', true], ['that key', 'key', false], ['that key', 'key', true],
  ])('goes to the account switched to from %s, at once or after its turn (%s, by an agent: %s)', async (_what, from, unattended) => {
    const h = harness({ now: { profileId: from }, later: { turn: true, profileId: from } }, { newPanesOn: 'key' })
    await h.switchTo('b', { unattended })
    expect(h.moved).toMatchObject([{ pane: 'now', to: 'b', onLogin: true, reason: 'account-switch' }])
    h.terms.later.turn = false
    await pass(MINUTE)
    expect(h.moved[1]).toMatchObject({ pane: 'later', to: 'b', onLogin: true, reason: 'account-switch' })
  })

  it('keeps the account the user fixed it to while it waited', async () => {
    const h = harness({ p: { turn: true } }, { newPanesOn: 'key' })
    await h.switchTo('b')
    h.terms.p.fixed = true
    h.terms.p.turn = false
    await pass(MINUTE)
    for (const m of h.moved) expect(m.onLogin).toBe(false)
  })

  it('is left behind once the key itself is in use, or new panes start on a subscription', async () => {
    const onKey = harness({ p: {} }, { newPanesOn: 'key' })
    await onKey.switchTo('key', { unattended: false, forced: false })
    onKey.pane('p').profileId = 'a'
    onKey.pending.drop(onKey.pane('p').id)
    expect(onKey.fns.switchLeftBehind(onKey.pane('p'))).toBe(true)
    const plain = harness({ p: {} }, { newPanesOn: 'b' })
    await plain.switchTo('b', { unattended: false, forced: false })
    plain.pane('p').profileId = 'a'
    plain.pending.drop(plain.pane('p').id)
    expect(plain.fns.switchLeftBehind(plain.pane('p'))).toBe(true)
  })
})
