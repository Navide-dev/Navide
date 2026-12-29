// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { spawnOrHandBack } from '../../lib/paneRevival'
import { createSwitchConversations } from '../../lib/switchConversations'
import { createUnreadReplies } from '../../lib/unreadReplies'
import { resumeMenuAutoOption } from '../../lib/resumeMenuAuto'
import { rebuiltPaneText } from '../../lib/switchCarryOver'
import {
  acquirePaneRebuildLock,
  cancelStalePendingCreate,
  normalizeResumeSessionId,
  paneBusyForRebuild,
} from '../../platform/plugin-shell/lib/resume-command'

// Several account switches in a row, on the real App functions: each reopens the
// pane on the conversation the last account left off in. What the backend finds
// is in backend/tests/test_switches_in_a_row.py; here it is told.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const NAMES = ['panesOnCli', 'paneBackgroundTaskIds', 'rebuildPaneViaResume', 'newerLeftBehind', 'askForCopy', 'followStopped', 'paneResumeSessionId', 'switchPaneResult', 'paneContinueState', 'freePickedSession', 'conversationHolder', 'parkedOnResumeMenu', 'noteConversation']

interface Pane { id: string; agentKey: string; pinnedSessionId: string; chosenSessionId?: string;accountCopiedFrom?: string; sessionDriftNotice?: boolean; followsNewer?: boolean }

function app(scope: Record<string, unknown>) {
  const functions = ast.statements.filter((n) => ts.isFunctionDeclaration(n) && NAMES.includes(n.name?.text ?? ''))
  if (functions.length !== NAMES.length) throw new Error('Missing App declaration')
  const detected = ast.statements.find((n) => ts.isExpressionStatement(n) && n.getText(ast).startsWith("backend.on('session.detected'")) as ts.ExpressionStatement
  const handler = (detected.expression as ts.CallExpression).arguments[1].getText(ast)
  const js = ts.transpileModule(`${functions.map((n) => n.getText(ast)).join('\n')}\nconst sessionDetected = ${handler}`,
    { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  return new Function(...Object.keys(scope), `${js}\nreturn { ${NAMES.join(',')}, sessionDetected }`)(...Object.values(scope)) as Record<string, (...args: any[]) => any>
}

type Asked = { exists: boolean; session_id: string; newer: boolean | null; follows?: boolean }

const RESUME_MENU = [
  ' This session is 12h 3m old and 354.4k tokens.',
  ' Resuming the full session uses a lot of your usage limits. Resuming from a summary uses less.',
  ' ❯ 1. Resume from summary (instant, recommended)',
  '   2. Resume full session as-is',
  "   3. Don't ask me again",
  ' Enter to confirm · Esc to cancel',
].join('\n')

/** One claude pane on conversation "old", and a backend that knows each copy something was said in.
 *  With `stopped`, "new" went on from "old" while the pane runs: what is answered once it is stopped. */
function harness(newer: boolean | null = false, stopped?: (limit: number, detected: () => void) => Promise<Asked | null>) {
  const panes = ref<Pane[]>([{ id: 'p0', agentKey: 'claude', agentLabel: 'Claude', realized: true, origin: 'manual', workspacePath: '/ws', pinnedSessionId: 'old' } as Pane])
  const copies = new Map<string, string>()
  const resumed: string[] = []
  const openedOn: string[] = []
  let account = 'a'
  const killed: string[] = []
  const sent: [string, Record<string, unknown>][] = []
  const rebuildingPanes = new Set<string>()
  let refuseSpawn = 0
  let whileStopping: () => unknown = () => {}
  const ref0 = { displayStatus: 'idle', status: 'running', lastUserKeyAt: 0, serializeScrollback: async () => '' }
  const openedByNavide = new Set<string>()
  let screen = ''
  const queues: string[] = []
  const switchConversations = createSwitchConversations()
  const pane = () => panes.value[0]
  const nothing = () => {}
  const fns = app({
    panes, switchConversations, unreadReplies: createUnreadReplies(), normalizeResumeSessionId, paneBusyForRebuild, acquirePaneRebuildLock,
    cancelStalePendingCreate, spawnOrHandBack, rebuiltPaneText,
    sendQuiet: async (type: string, asked: { session_id: string; pane_id: string; stay?: boolean }, limit = 0) => {
      sent.push([type, asked])
      if (type !== 'agent.session_exists') return {}
      if (stopped && asked.session_id === 'old') {
        if (asked.stay) return { exists: true, session_id: 'old', newer: true, follows: false }
        return killed.includes(asked.pane_id) ? stopped(limit, () => fns.sessionDetected({ pane_id: asked.pane_id, session_id: 'new' }))
          : { exists: true, session_id: 'old', newer: true, follows: true }
      }
      return { exists: true, session_id: copies.get(asked.session_id) ?? asked.session_id, newer }
    },
    onKill: async (id: string) => { killed.push(id); await whileStopping() },
    spawnPane: async (o: { resumeSessionId: string; commandOverride: string; profileId: string }) => {
      expect(o.commandOverride).toBe(`claude --resume ${o.resumeSessionId}`)
      expect(rebuildingPanes.has(o.resumeSessionId)).toBe(true)
      if (refuseSpawn-- > 0) return null
      resumed.push(o.resumeSessionId)
      openedOn.push(o.profileId)
      const id = `p${resumed.length}`
      panes.value = [{ ...pane(), id, pinnedSessionId: o.resumeSessionId, accountCopiedFrom: undefined, sessionDriftNotice: undefined, followsNewer: undefined, chosenSessionId: undefined }]
      return id
    },
    rekeyLineage: (from: string, to: string) => switchConversations.rekey(from, to),
    canResumeSession: async () => true,
    buildResumeCommand: (_agent: string, sessionId: string) => `claude --resume ${sessionId}`,
    paneRefs: new Proxy({}, { get: () => ref0 }), openedByNavide, resumeMenuAutoOption, paneScreenAgentKey: () => 'claude', paneVisibleScreen: () => screen,
    accountFollow: { has: () => true, remove: nothing },
    messaging: { handOverQueue: (from: string, to: string) => { queues.push(`${from}>${to}`) }, parkWhileEnding: async (id: string, hold: string, end: () => Promise<void>) => { await end(); queues.push(`${id}>${hold}`) } }, unregisterPaneMessaging: (id: string) => { queues.push(`${id} failed`) }, paneOrderSwaps: { begin: nothing, end: () => null, cancel: nothing },
    terminalTwins: () => [], joinedToTwin: () => false, paneContinues: { has: () => false, text: () => '' }, paneContinueTold: new Map(), switchCutBackground: new Map(),
    acp: { owns: () => false }, agentSpecs: [], skipFlagFor: () => '', loginPaneRestartable: () => false, paneCliEnded: () => false, paneIsDead: (id: string) => killed.includes(id), paneStays: (id: string) => panes.value.some((p) => p.id === id), paneAlive: (id: string) => panes.value.some((p) => p.id === id),
    accountSpawnPin: () => account, followDirSignedIn: () => true, switchPendingChip: () => null,
    newerSessions: new Map(), findNewerSessions: async () => {}, rebuildingPanes, FOLLOW_SWITCH_AGENT: 'claude',
    stagesApi: { stages: ref([]) }, spawnHistory: ref([]), i18n: { global: { t: (key: string) => key } },
    isPaneMuted: () => false, isPaneFavorite: () => false, setPaneMuted: nothing, setPaneFavorite: nothing,
    persistPaneMuted: nothing, persistPaneFavorite: nothing, persistPaneOrder: nothing, persistPaneSession: nothing, offerNewerAfterReopen: nothing,
    rebuildPaneClean: nothing, noteAccountPicked: nothing, armPaneContinue: nothing, messagingHoldKey: () => null,
    quotaFailover: { commitStands: async () => true }, tellReopenedOnKey: nothing,
    noteCopyMoved: nothing, migrateTerminalPtyKey: nothing, syncViews: nothing, pipelineLog: nothing, notifyRestore: { toast: nothing, confirm: async () => false },
  })
  return {
    resumed, openedOn, killed, pane, sent, rebuildingPanes, queues,
    rebuild: (opts: Record<string, unknown>): Promise<string | undefined> => fns.rebuildPaneViaResume(pane().id, { suppressBusyToast: true, ...opts }),
    refuseSpawn: (times: number) => { refuseSpawn = times },
    close: () => { panes.value = [] },
    /** Another look at the pane, or the event of its move, while its CLI stops. */
    movedWhileStopping: (by: 'look' | 'event') => {
      whileStopping = () => by === 'look' ? fns.newerLeftBehind(pane(), true) : fns.sessionDetected({ pane_id: pane().id, session_id: 'new' })
    },
    result: () => fns.switchPaneResult(pane()) as { done: boolean; conversation: string },
    /** As restartAgentPanes does for a pane that follows the account. */
    switchAccount: async (to = account): Promise<string | undefined> => {
      account = to
      return await fns.newerLeftBehind(pane(), true)
        ? 'session-drifted' : fns.rebuildPaneViaResume(pane().id, { suppressBusyToast: true, automatic: true, forAccount: true })
    },
    /** As quotaRestartPane does. */
    quotaSwitch: (to: string): Promise<string | undefined> => {
      account = to
      return fns.rebuildPaneViaResume(pane().id, { suppressBusyToast: true, automatic: true, offerContinue: true, preserveScrollback: true, quotaCommit: { toSlotId: to } })
    },
    /** Navide opened it and it is on the resume menu; `lastRead` runs as the rebuild reads its scrollback. */
    onResumeMenu: (lastRead: () => void) => {
      openedByNavide.add(pane().id)
      screen = RESUME_MENU
      Object.assign(ref0, { displayStatus: 'awaiting', serializeScrollback: async () => { lastRead(); return '' } })
    },
    pressKey: () => { ref0.lastUserKeyAt = Date.now() },
    parked: (): boolean => fns.parkedOnResumeMenu(pane().id),
    /** The dialog was answered: the pane goes on in a copy it has no name for yet. */
    copied: () => { pane().accountCopiedFrom = pane().pinnedSessionId },
    /** The first thing said in the copy; the window is `told` of it, or asks first. */
    said: (from: string, copy: string, told: boolean) => {
      copies.set(from, copy)
      if (told) fns.sessionDetected({ pane_id: pane().id, session_id: copy })
    },
  }
}

describe('a switch while a conversation file cannot be read', () => {
  // The user's and an agent's switch go through restartAgentPanes, the automatic one through quotaRestartPane.
  it.each(['switchAccount', 'quotaSwitch'] as const)('moves the pane, and does not say it is on its newest conversation (%s)', async (by) => {
    const w = harness(null)
    expect(await w[by]('b')).toBeUndefined()
    expect(w.openedOn).toEqual(['b'])
    expect(w.result()).toMatchObject({ done: false, conversation: 'unknown' })
    const readable = harness()
    expect(await readable[by]('b')).toBeUndefined()
    expect(readable.result()).toMatchObject({ done: true, conversation: 'latest' })
  })
})

// restartAgentPanes asks the same once more right before the kill (App.switchFollow).
describe('a pane on the resume menu, in the rebuild itself', () => {
  it.each([true, false])('is stopped only when no key was pressed up to then (pressed: %s)', async (pressed) => {
    const w = harness()
    w.onResumeMenu(() => { if (pressed) w.pressKey() })
    expect(w.parked()).toBe(true)
    const failure = await w.rebuild({ automatic: true, forAccount: true, forceWhenRunning: true, preserveScrollback: true, heldBeforeKill: () => !w.parked() })
    expect([failure, w.killed]).toEqual(pressed ? ['busy', []] : [undefined, ['p0']])
  })
})

describe('a switch of a pane the user picked another conversation for', () => {
  it.each(['switchAccount', 'quotaSwitch'] as const)('goes there, and is done (%s)', async (by) => {
    const w = harness()
    w.pane().chosenSessionId = 'picked'
    expect(await w[by]('b')).toBeUndefined()
    expect([w.resumed, w.openedOn]).toEqual([['picked'], ['b']])
    expect(w.pane().chosenSessionId).toBeUndefined()
    expect(w.result()).toMatchObject({ done: true, conversation: 'latest' })
  })

  // It was on the picked one already, the pick still set, and that one went on in another.
  it.each([
    ['switchAccount', 'once its CLI is stopped'], ['quotaSwitch', 'once its CLI is stopped'],
    ['switchAccount', 'before that'], ['quotaSwitch', 'before that'],
  ] as const)('does not go back to it from where it went on (%s, known %s)', async (by, known) => {
    const w = known === 'before that' ? harness() : harness(false, async () => ({ exists: true, session_id: 'new', newer: false, follows: false }))
    if (known === 'before that') {
      w.copied()
      w.said('old', 'new', false)
    }
    w.pane().chosenSessionId = 'old'
    expect(await w[by]('b')).toBeUndefined()
    expect([w.resumed, w.openedOn]).toEqual([['new'], ['b']])
    expect(w.pane().chosenSessionId).toBeUndefined()
    expect(w.result()).toMatchObject({ done: true, conversation: 'latest' })
  })
})

describe('a switch while a copied conversation cannot be told', () => {
  it('leaves the pane for another try, not for a pick the user does not have', async () => {
    const w = harness(null)
    w.copied()
    expect(await w.quotaSwitch('b')).toBe('probe-failed')
    expect(w.killed).toEqual([])
    expect(w.pane().sessionDriftNotice).toBeUndefined()
  })
})

describe('a running pane whose conversation went on elsewhere', () => {
  const moved: Asked = { exists: true, session_id: 'new', newer: false, follows: false }
  const asks = (w: ReturnType<typeof harness>) => w.sent.filter(([type]) => type === 'agent.session_exists')

  it.each(['switchAccount', 'quotaSwitch'] as const)('is opened there once its CLI is stopped (%s)', async (by) => {
    const w = harness(false, async () => moved)
    expect(await w[by]('b')).toBeUndefined()
    expect([w.killed, w.resumed, w.openedOn]).toEqual([['p0'], ['new'], ['b']])
    // What a later restore reads names the new one too.
    expect(w.sent.find(([type]) => type === 'manual_pane.spawn')?.[1])
      .toMatchObject({ pane_id: 'p1', previous_pane_id: 'p0', session_id: 'new', command: 'claude --resume new' })
    expect(w.pane().sessionDriftNotice).toBeUndefined()
    expect(w.result()).toMatchObject({ done: true, conversation: 'latest' })
    expect([...w.rebuildingPanes]).toEqual([])
  })

  it.each<[string, () => Promise<Asked | null>]>([
    ['no answer in time', async () => null],
    ['both went on by then', async () => ({ exists: true, session_id: 'old', newer: true, follows: false })],
    ['the new one cannot be opened', async () => ({ ...moved, exists: false })],
  ])('is opened where it was, badged and not called done, when that did not work: %s', async (_why, stopped) => {
    const w = harness(false, stopped)
    expect(await w.switchAccount('b')).toBeUndefined()
    expect([w.killed, w.resumed, w.openedOn]).toEqual([['p0'], ['old'], ['b']])
    expect(w.pane().sessionDriftNotice).toBe(true)
    expect(w.result()).toMatchObject({ done: false, conversation: 'newer' })
    expect([...w.rebuildingPanes]).toEqual([])
  })

  it('is opened there when only the event of its move came in time', async () => {
    const w = harness(false, async (_limit, detected) => { detected(); return null })
    expect(await w.switchAccount('b')).toBeUndefined()
    expect(w.resumed).toEqual(['new'])
  })

  it.each(['look', 'event'] as const)('is opened there when it was moved while its CLI was stopping (%s)', async (by) => {
    const w = harness(false, async () => moved)
    w.movedWhileStopping(by)
    expect(await w.switchAccount('b')).toBeUndefined()
    expect([w.killed, w.resumed, w.openedOn]).toEqual([['p0'], ['new'], ['b']])
    expect(w.pane().sessionDriftNotice).toBeUndefined()
    expect(w.result()).toMatchObject({ done: true, conversation: 'latest' })
    expect([...w.rebuildingPanes]).toEqual([])
  })

  it('is tried again there after a CLI that did not start', async () => {
    const w = harness(false, async () => moved)
    w.refuseSpawn(1)
    expect(await w.rebuild({ automatic: true, forAccount: true, keepOnSpawnFailure: true })).toBe('spawn-failed')
    expect([w.pane().id, w.pane().pinnedSessionId]).toEqual(['p0', 'new'])
    expect([...w.rebuildingPanes]).toEqual([])
    expect(await w.rebuild({ automatic: true, forAccount: true, keepOnSpawnFailure: true })).toBeUndefined()
    expect(w.resumed).toEqual(['new'])
  })

  it('is not opened when it was closed while that was asked', async () => {
    const w = harness(false, async () => { w.close(); return moved })
    expect(await w.rebuild({ automatic: true, forAccount: true })).toBe('missing-pane')
    expect(w.resumed).toEqual([])
    // What was queued for it is told it closed, not left waiting under an id nobody has.
    expect(w.queues).toEqual(['p0>rebuild-hold:p0', 'rebuild-hold:p0>p0', 'p0 failed'])
    expect([...w.rebuildingPanes]).toEqual([])
  })

  it('is not looked for when another conversation was named', async () => {
    const w = harness(false, async () => moved)
    w.pane().followsNewer = true
    expect(await w.rebuild({ automatic: true, profileId: 'b', sessionId: 'named' })).toBeUndefined()
    expect(w.resumed).toEqual(['named'])
    expect(asks(w)).toEqual([])
  })

  it('is moved there with an account named for it', async () => {
    const w = harness(false, async () => moved)
    expect(await w.rebuild({ profileId: 'b' })).toBeUndefined()
    expect(w.resumed).toEqual(['new'])
  })

  // The options "Rebuild pane" and cli_rebuild_pane pass (App.sessionDrift, App.paneRebuild).
  // The last is what resumePaneInPlace passes for cli_open_agent(session_id).
  it.each([
    ['the user rebuilds it', false, { suppressBusyToast: false, tellStopped: true }],
    ['the user rebuilds it, its CLI gone', true, { suppressBusyToast: false, tellStopped: true }],
    ['an agent rebuilds it', false, { tellStopped: true, forceWhenRunning: true }],
    ['an agent rebuilds it, its CLI gone', true, { tellStopped: true, forceWhenRunning: true }],
    ['an agent names that conversation', false, { forceWhenRunning: true, sessionId: 'old' }],
    ['an agent names that conversation, its CLI gone', true, { forceWhenRunning: true, sessionId: 'old' }],
  ])(
    'is reopened where it was, still badged, when %s', async (_who, ended, opts) => {
      const w = harness(false, async () => moved)
      if (ended) w.killed.push('p0')
      w.pane().sessionDriftNotice = w.pane().followsNewer = true // from a switch that did not get to it
      expect(await w.rebuild(opts)).toBeUndefined()
      expect([w.killed.at(-1), w.resumed]).toEqual(['p0', ['old']])
      expect(w.pane().sessionDriftNotice).toBe(true)
      expect(asks(w).map(([, asked]) => asked.stay)).toEqual([true])
    })

  it('is opened there by what brings it back by itself, its CLI gone', async () => {
    const w = harness(false, async () => moved)
    w.killed.push('p0')
    expect(await w.rebuild({ automatic: true, offerContinue: true })).toBeUndefined()
    expect(w.resumed).toEqual(['new'])
  })

  it.each<[string, boolean, boolean, () => Promise<Asked | null>]>([
    ['its CLI gone, and which one is not certain', true, false, async () => ({ exists: true, session_id: 'old', newer: true, follows: false })],
    ['its CLI gone, copied, and no answer came', true, true, async () => null],
    ['its CLI running', false, false, async () => moved],
  ])('comes back where it was, badged, by what brings it back by itself: %s', async (_why, ended, copied, stopped) => {
    const w = harness(false, stopped)
    if (ended) w.killed.push('p0')
    if (copied) w.copied()
    expect(await w.rebuild({ automatic: true, offerContinue: true })).toBeUndefined()
    expect(w.resumed).toEqual(['old'])
    expect(w.pane().sessionDriftNotice).toBe(true)
  })

  it('is moved where it was, badged, by a change of account that finds its CLI gone, and left alone while it runs', async () => {
    const unsure: Asked = { exists: true, session_id: 'old', newer: true, follows: false }
    const w = harness(false, async () => unsure)
    w.killed.push('p0')
    expect(await w.quotaSwitch('b')).toBeUndefined()
    expect([w.resumed, w.openedOn, w.pane().sessionDriftNotice]).toEqual([['old'], ['b'], true])
    expect(w.result()).toMatchObject({ done: false, conversation: 'newer' })
    const runs = harness(true)
    expect(await runs.quotaSwitch('b')).toBe('session-drifted')
    expect(runs.killed).toEqual([])
    const copied = harness(null)
    copied.copied()
    copied.killed.push('p0')
    // No answer about its copy: tried again, not opened on the one it left.
    expect(await copied.quotaSwitch('b')).toBe('probe-failed')
  })

  it('costs each of 30 panes 2.5 seconds at most, and the others nothing', async () => {
    vi.useFakeTimers()
    try {
      const switchAll = async (one: () => ReturnType<typeof harness>) => {
        const all = Array.from({ length: 30 }, one)
        const from = Date.now()
        const done = (async () => { for (const w of all) await w.quotaSwitch('b') })()
        await vi.runAllTimersAsync()
        await done
        expect(all.map((w) => w.resumed)).toEqual(all.map(() => ['old']))
        return { took: Date.now() - from, asked: all.map((w) => asks(w).length) }
      }
      const silent = (limit: number) => new Promise<null>((done) => setTimeout(() => done(null), limit))
      expect(await switchAll(() => harness(false, silent))).toEqual({ took: 30 * 2500, asked: Array(30).fill(2) })
      expect(await switchAll(() => harness())).toEqual({ took: 0, asked: Array(30).fill(1) })
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('account switches in a row', () => {
  it.each([
    [['carried', 'carried', 'carried']],
    [['copied', 'copied', 'copied']],
    [['carried', 'copied', 'carried']],
    [['copied', 'carried', 'copied']],
  ])('to b, to c and back to a, each on the conversation of the last turn (%s)', async (ways) => {
    const w = harness()
    const expected: string[] = []
    let on = 'old'
    for (const [i, to] of ['b', 'c', 'a'].entries()) {
      expected.push(on)
      expect(await w.switchAccount(to)).toBeUndefined()
      if (ways[i] === 'copied') {
        w.copied()
        w.said(on, `copy-on-${to}`, true)
        on = `copy-on-${to}`
      }
      expect(w.pane().pinnedSessionId).toBe(on)
      expect(w.result()).toMatchObject({ done: true, conversation: 'latest' })
    }
    expect(w.openedOn).toEqual(['b', 'c', 'a'])
    expect(w.resumed).toEqual(expected)
  })

  it.each([true, false])('reopens each time on the copy the last one made (window told: %s)', async (told) => {
    const w = harness()
    expect(await w.switchAccount()).toBeUndefined()
    expect(w.result()).toMatchObject({ done: true, conversation: 'latest' })
    w.copied()
    expect(w.result()).toMatchObject({ done: false, conversation: 'unknown' })
    w.said('old', 'copy-1', told)
    expect(w.result().conversation).toBe(told ? 'latest' : 'unknown')
    expect(await w.switchAccount()).toBeUndefined()
    expect(w.pane().pinnedSessionId).toBe('copy-1')
    w.copied()
    w.said('copy-1', 'copy-2', told)
    expect(await w.switchAccount()).toBeUndefined()
    expect(w.resumed).toEqual(['old', 'copy-1', 'copy-2'])
    expect(w.killed).toEqual(['p0', 'p1', 'p2'])
    expect(w.result()).toMatchObject({ done: true, conversation: 'latest' })
  })

  it('takes a conversation carried over and one copied in turn', async () => {
    const w = harness()
    await w.switchAccount() // carried over: the same id
    await w.switchAccount()
    w.copied()
    w.said('old', 'copy-1', true)
    await w.switchAccount()
    await w.switchAccount() // carried over again, from the copy
    w.copied()
    w.said('copy-1', 'copy-2', true)
    await w.switchAccount()
    expect(w.resumed).toEqual(['old', 'old', 'copy-1', 'copy-1', 'copy-2'])
    expect(w.result()).toMatchObject({ done: true, conversation: 'latest' })
  })

  it('goes on in the old one when nothing was said in the copy, and in the next copy once something is', async () => {
    const w = harness()
    await w.switchAccount()
    w.copied() // and switched again before a single turn
    expect(await w.switchAccount()).toBeUndefined()
    expect(w.resumed).toEqual(['old', 'old'])
    expect(w.result()).toMatchObject({ done: true, conversation: 'latest' })
    w.copied()
    w.said('old', 'copy-2', false)
    await w.switchAccount()
    expect(w.resumed).toEqual(['old', 'old', 'copy-2'])
    expect(w.result()).toMatchObject({ done: true, conversation: 'latest' })
  })
})
