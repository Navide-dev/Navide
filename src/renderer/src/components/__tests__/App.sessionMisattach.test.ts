import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import {
  classifyAttributedSession, confirmGhostAdoption, createGhostHealGate, pinsSessionAtLaunch, type SessionResumability,
} from '../../lib/sessionHeal'
import { isRecordOfEndedTurn, isReplayedBeforeResume, relaunchReplayCutoff } from '../../lib/agentMessaging'
import * as cliAwaitingInput from '../../lib/cliAwaitingInput'
import { activityMeansWorking, detailMeansToolUse } from '../../lib/completion'

const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

/** The end of App.vue's agent.activity handler: what a pane does with the
 *  session id an event says is its own. Run as it is, not copied here. */
function adoptionSource(): string {
  const start = source.indexOf('  if (pinsSessionAtLaunch(ev.vendor) && ev.session_id) {')
  const end = source.indexOf('\n  }\n})\n', start)
  if (start < 0 || end < 0) throw new Error('Missing the session adoption in App.vue')
  return ts.transpileModule(source.slice(start, end + 4), { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
}

interface Pane {
  id: string
  agentKey: string
  workspacePath: string
  pinnedSessionId?: string
  accountCopiedFrom?: string
  pinnedFromRestore?: boolean
  formerPaneIds?: string[]
  autoName?: string
  customName?: string
  messagingName?: string
  nameLocked?: boolean
  sessionBefore?: { taken: string; autoName?: string }
  deferredRestore?: { saved: { session_id: string; auto_name: string; auto_name_source: string } }
}

const OF_A = 'aaaaaaaa-0000-4000-8000-000000000001'
const OF_B = 'bbbbbbbb-0000-4000-8000-000000000002'
const OF_NOBODY = 'cccccccc-0000-4000-8000-000000000003'

/** The heal gate of the window a pane is in. */
const gates = new WeakMap<Pane, ReturnType<typeof createGhostHealGate>>()

/** Two Claude panes in one folder, B on its own conversation. */
function twoPanes(a: Partial<Pane>, onDisk: SessionResumability | (() => Promise<SessionResumability>) = true) {
  const paneA: Pane = { id: 'pane-a', agentKey: 'claude', workspacePath: '/w', ...a }
  const paneB: Pane = { id: 'pane-b', agentKey: 'claude', workspacePath: '/w', pinnedSessionId: OF_B }
  const persistPaneSession = vi.fn(async () => {})
  const noteConversation = vi.fn()
  const scope = {
    panes: { value: [paneA, paneB] }, spawnHistory: { value: [] },
    pinsSessionAtLaunch, classifyAttributedSession, confirmGhostAdoption,
    sessionGhostHealGate: createGhostHealGate(async () => typeof onDisk === 'function' ? onDisk() : onDisk),
    noteConversation, syncViews: vi.fn(), persistPaneSession, pipelineLog: vi.fn(),
    switchConversations: { copied: vi.fn() }, migrateTerminalPtyKey: vi.fn(),
  }
  gates.set(paneA, scope.sessionGhostHealGate)
  const handle = new Function(...Object.keys(scope), 'ev', adoptionSource())
  const { noteSessionBefore } = appFunctions(['noteSessionBefore'], { panes: scope.panes })
  return {
    paneA, paneB, persistPaneSession, noteConversation,
    /** App.vue's session.detected handler: the backend found pane A's CLI on `sessionId`. */
    detected: (sessionId: string): void => {
      const start = source.indexOf("backend.on('session.detected', (raw) => {")
      const js = ts.transpileModule(source.slice(start, source.indexOf('\n})\n', start) + 4), { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
      const all = {
        ...scope, normalizeResumeSessionId: (_key: string, id: string) => id, i18n: { global: { t: (key: string) => key } },
        backend: { on: (_name: string, handler: (raw: unknown) => void) => handler({ pane_id: 'pane-a', session_id: sessionId }) },
        noteCopyMoved: () => {},
      }
      new Function(...Object.keys(all), js)(...Object.values(all))
    },
    /** The same, with whether /clear is what moved it there. */
    moved: (sessionId: string, started_over: boolean): void => {
      const start = source.indexOf("backend.on('session.detected', (raw) => {")
      const js = ts.transpileModule(source.slice(start, source.indexOf('\n})\n', start) + 4), { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
      const on = (_name: string, handler: (raw: unknown) => void): void => handler({ pane_id: 'pane-a', session_id: sessionId, started_over })
      const all = {
        ...scope, normalizeResumeSessionId: (_key: string, id: string) => id, i18n: { global: { t: (key: string) => key } },
        noteCopyMoved: vi.fn(), backend: { on },
      }
      new Function(...Object.keys(all), js)(...Object.values(all))
    },
    /** The backend says pane A's CLI is on `sessionId`. */
    attributedToA: async (sessionId: string): Promise<void> => {
      noteSessionBefore('pane-a', sessionId)
      handle(...Object.values(scope), { event_type: 'agent_active', vendor: 'claude', pane_id: 'pane-a', session_id: sessionId })
      await new Promise((done) => setTimeout(done, 0))
    },
  }
}

/** The named functions of App.vue, run as they are. */
function appFunctions(names: string[], scope: Record<string, unknown>): Record<string, (...args: unknown[]) => unknown> {
  const bodies = names.map((name) => {
    const start = source.search(new RegExp(`\\n(async )?function ${name}\\(`))
    const end = source.indexOf('\n}\n', start)
    if (start < 0 || end < 0) throw new Error(`Missing ${name} in App.vue`)
    return source.slice(start, end + 3)
  })
  const js = ts.transpileModule(bodies.join('\n'), { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
  return new Function(...Object.keys(scope), `${js}\nreturn { ${names.join(', ')} }`)(...Object.values(scope))
}

/** What the window does when the backend takes `sessionId` back from the pane. */
function released(pane: Pane, sessionId: string, history: { paneId: string; sessionId?: string; autoName?: string }[] = [], taken: string[] = [], now?: Record<string, unknown>) {
  const sendQuiet = vi.fn(async (type: string, _payload: unknown): Promise<unknown> =>
    type === 'pane.released_sessions' ? { released: [{ pane_id: 'pane-a', session_id: sessionId, now }] } : undefined)
  const handles = new Set(taken)
  const llmNameRequested = new Set(['pane-a'])
  const scope = {
    sessionGhostHealGate: gates.get(pane) ?? createGhostHealGate(async () => true),
    panes: { value: [pane] }, spawnHistory: { value: history }, syncViews: vi.fn(), pipelineLog: vi.fn(), sendQuiet,
    paneLastActiveAt: new Map([['pane-a', 1]]), paneTurnActiveAt: new Map([['pane-a', 1]]),
    stagesApi: { stages: { value: [] } }, pinsSessionAtLaunch, autoNameSourceOf: (s: string) => s || undefined, llmNameRequested, persistMessagingName: vi.fn(), mirrorMessagingHandle: vi.fn(),
    messaging: { renamePane: (_id: string, name: string) => !handles.has(name), setDerivedName: () => 'claude-9' },
  }
  const run = appFunctions(['giveBackSession', 'finishReleased', 'askReleasedSessions'], scope)
  return {
    sendQuiet, llmNameRequested,
    working: () => scope.paneLastActiveAt.size + scope.paneTurnActiveAt.size,
    told: () => { run.finishReleased({ pane_id: 'pane-a', session_id: sessionId, now }) },
    /** The window was away when that was said, and is connected again. */
    reconnected: () => run.askReleasedSessions() as Promise<void>,
  }
}

describe('a session the backend takes back from a pane it was guessed for', () => {
  it('leaves a pane that had none without one, on disk too', async () => {
    const h = twoPanes({})
    await h.attributedToA(OF_NOBODY)
    expect(h.paneA.pinnedSessionId).toBe(OF_NOBODY)
    const history = [{ paneId: 'pane-a', sessionId: OF_NOBODY }]
    const r = released(h.paneA, OF_NOBODY, history)
    r.told()
    expect(h.paneA.pinnedSessionId).toBeUndefined()
    expect(history[0].sessionId).toBeUndefined()
    expect(r.working()).toBe(0)
    expect(r.sendQuiet).toHaveBeenCalledWith('manual_pane.session', { workspace_path: '/w', pane_id: 'pane-a', session_id: '' })
    // Its own is learnt when it shows up.
    await h.attributedToA(OF_A)
    expect(h.paneA.pinnedSessionId).toBe(OF_A)
  })

  it('puts back the saved conversation it replaced', async () => {
    const h = twoPanes({ pinnedSessionId: OF_A, pinnedFromRestore: true })
    await h.attributedToA(OF_NOBODY)
    const r = released(h.paneA, OF_NOBODY)
    r.told()
    expect(h.paneA).toMatchObject({ pinnedSessionId: OF_A, pinnedFromRestore: true })
    expect(r.sendQuiet).toHaveBeenCalledWith('manual_pane.session', { workspace_path: '/w', pane_id: 'pane-a', session_id: OF_A })
  })

  it('puts back what the pane was on, however many events of the other one came', async () => {
    for (const own of [{}, { pinnedSessionId: OF_A, pinnedFromRestore: true }]) {
      const h = twoPanes(own)
      await h.attributedToA(OF_NOBODY)
      await h.attributedToA(OF_NOBODY)
      expect(h.paneA.pinnedSessionId).toBe(OF_NOBODY)
      released(h.paneA, OF_NOBODY).told()
      expect(h.paneA.pinnedSessionId).toBe(own.pinnedSessionId)
      expect(h.paneA.pinnedFromRestore).toBe(own.pinnedFromRestore)
    }
  })

  it('lets a pane whose session had no transcript still learn its own', async () => {
    const h = twoPanes({ pinnedSessionId: OF_A }, false)
    await h.attributedToA(OF_NOBODY)
    expect(h.paneA.pinnedSessionId).toBe(OF_NOBODY)
    released(h.paneA, OF_NOBODY).told()
    expect(h.paneA.pinnedSessionId).toBe(OF_A)
    await h.attributedToA('dddddddd-0000-4000-8000-000000000004')
    expect(h.paneA.pinnedSessionId).toBe('dddddddd-0000-4000-8000-000000000004')
  })

  it('is not taken after that by a look for the own transcript still under way', async () => {
    let look: (found: SessionResumability) => void = () => {}
    const h = twoPanes({ pinnedSessionId: OF_A }, () => new Promise((resolve) => { look = resolve }))
    await h.attributedToA(OF_NOBODY)
    released(h.paneA, OF_NOBODY).told() // the pane that is on it is in another window
    look(false)
    await new Promise((done) => setTimeout(done, 0))
    expect(h.paneA.pinnedSessionId).toBe(OF_A)
  })

  it('leaves a pane alone that is on another one by then', () => {
    const pane: Pane = { id: 'pane-a', agentKey: 'claude', workspacePath: '/w', pinnedSessionId: OF_A }
    const r = released(pane, OF_NOBODY)
    r.told()
    expect(pane.pinnedSessionId).toBe(OF_A)
    expect(r.working()).toBe(2)
    expect(r.sendQuiet.mock.calls.map(([type]) => type)).toEqual(['pane.session_given_back'])
  })

  it('takes back the name the pane got from the other one\'s words', async () => {
    for (const before of [undefined, 'Own title']) {
      const h = twoPanes({ autoName: before, messagingName: 'claude-1' })
      await h.attributedToA(OF_NOBODY)
      Object.assign(h.paneA, { autoName: 'Water B plants', messagingName: 'Water B plants' })
      const history = [{ paneId: 'pane-a', sessionId: OF_NOBODY, autoName: 'Water B plants' }]
      const r = released(h.paneA, OF_NOBODY, history)
      r.told()
      expect(h.paneA).toMatchObject({ messagingName: 'claude-1' })
      expect(h.paneA.autoName).toBe(before)
      expect(history[0].autoName).toBe(before)
      expect(r.sendQuiet).toHaveBeenCalledWith('project.set_pane_auto_name',
        expect.objectContaining({ pane_id: 'pane-a', restore: true, auto_name: before ?? '' }))
      // The model's title of those words is not taken when it comes; its own can be asked for.
      expect(r.llmNameRequested.size).toBe(0)
    }
  })

  it('finds another handle when the one it had is taken by now', async () => {
    const h = twoPanes({ messagingName: 'claude-1' })
    await h.attributedToA(OF_NOBODY)
    Object.assign(h.paneA, { autoName: 'Water B plants', messagingName: 'Water B plants' })
    released(h.paneA, OF_NOBODY, [], ['claude-1']).told()
    expect(h.paneA.messagingName).toBe('claude-9')
  })

  it('leaves the name the user gave', async () => {
    const h = twoPanes({ messagingName: 'claude-1' })
    await h.attributedToA(OF_NOBODY)
    Object.assign(h.paneA, { autoName: 'Water B plants', customName: 'Mine', messagingName: 'Mine' })
    released(h.paneA, OF_NOBODY).told()
    expect(h.paneA).toMatchObject({ customName: 'Mine', messagingName: 'Mine' })
    expect(h.paneA.autoName).toBeUndefined()
  })

  it('takes the name back from a pane that never took the session', async () => {
    const h = twoPanes({ pinnedSessionId: OF_A })
    await h.attributedToA(OF_B)
    h.paneA.autoName = 'Water B plants'
    released(h.paneA, OF_B).told()
    expect(h.paneA.pinnedSessionId).toBe(OF_A)
    expect(h.paneA.autoName).toBeUndefined()
  })

  it('is given back once a window that was away is connected again', async () => {
    const h = twoPanes({})
    await h.attributedToA(OF_NOBODY)
    h.paneA.autoName = 'Water B plants'
    const r = released(h.paneA, OF_NOBODY)
    await r.reconnected()
    expect(r.sendQuiet).toHaveBeenCalledWith('pane.released_sessions', { workspace_path: '/w' })
    expect(h.paneA.pinnedSessionId).toBeUndefined()
    expect(h.paneA.autoName).toBeUndefined()
    // Said last, when all of it is written: the backend forgets it then.
    expect(r.sendQuiet.mock.lastCall).toEqual(['pane.session_given_back', { workspace_path: '/w', pane_id: 'pane-a', session_id: OF_NOBODY }])
    expect(source).toContain("watch(() => backend.status.value, (s) => { if (s === 'connected') void askReleasedSessions() })")
  })

  it('takes back the name of a pane that went on in its own session first', async () => {
    for (const eventFirst of [true, false]) {
      const h = twoPanes({ messagingName: 'claude-1' })
      await h.attributedToA(OF_NOBODY)
      Object.assign(h.paneA, { autoName: 'Water B plants', messagingName: 'Water B plants' })
      const own = 'dddddddd-0000-4000-8000-000000000004'
      if (eventFirst) await h.attributedToA(own)
      h.detected(own)
      await h.attributedToA(own)
      released(h.paneA, OF_NOBODY).told()
      expect(h.paneA).toMatchObject({ pinnedSessionId: own, messagingName: 'claude-1' })
      expect(h.paneA.autoName).toBeUndefined()
    }
  })

  it('keeps the name once the session is found to be its own', async () => {
    const h = twoPanes({})
    await h.attributedToA(OF_NOBODY)
    h.paneA.autoName = 'Own words'
    h.detected(OF_NOBODY)
    expect(h.paneA.sessionBefore).toBeUndefined()
  })

  it('is given back from the record by a window loaded since', () => {
    const loaded = (): Pane => ({
      id: 'pane-a', agentKey: 'claude', workspacePath: '/w', pinnedSessionId: OF_NOBODY, autoName: 'Water B plants', messagingName: 'Water B plants',
    })
    const none = loaded()
    released(none, OF_NOBODY, [], [], { session_id: '', auto_name: '', auto_name_source: '', own: false }).told()
    expect(none.pinnedSessionId).toBeUndefined()
    expect(none.autoName).toBeUndefined()
    expect(none.messagingName).toBe('claude-9')
    const saved = loaded()
    released(saved, OF_NOBODY, [], [], { session_id: OF_A, auto_name: 'Own title', auto_name_source: 'llm', own: false }).told()
    expect(saved).toMatchObject({ pinnedSessionId: OF_A, pinnedFromRestore: true, autoName: 'Own title' })
    // Asked wherever a workspace's saved panes are brought in, once they are.
    const loads = [...source.matchAll(/await restoreWorkspacePanes\(/g)].map((m) => m.index)
    expect(loads).toHaveLength(5)
    for (const at of loads) expect(source.slice(at, at + 1500)).toContain('void askReleasedSessions(path)')
  })

  it('takes the other name off the handle of a pane loaded after its record was put back', () => {
    const now = { session_id: OF_A, auto_name: 'Own title', auto_name_source: 'llm', own: false, renamed: true }
    const handle = (more: Partial<Pane>, said = now): string | undefined => {
      const pane: Pane = {
        id: 'pane-a', agentKey: 'claude', workspacePath: '/w', pinnedSessionId: OF_A, autoName: 'Own title', messagingName: 'Water B plants', ...more,
      }
      released(pane, OF_NOBODY, [], [], said).told()
      expect(pane).toMatchObject({ pinnedSessionId: OF_A, autoName: 'Own title' })
      return pane.messagingName
    }
    expect(handle({})).toBe('claude-9')
    // One the user gave, and one that never was the other pane's, stay.
    expect(handle({ customName: 'Mine', messagingName: 'Mine' })).toBe('Mine')
    expect(handle({ nameLocked: true, messagingName: 'Mine' })).toBe('Mine')
    expect(handle({ messagingName: 'claude-1' }, { ...now, renamed: false })).toBe('claude-1')
  })

  it('opens a pane not opened yet on what it was on before', () => {
    for (const [session_id, auto_name, auto_name_source] of [[OF_A, 'Own title', 'llm'], ['', '', '']]) {
      const pane: Pane = {
        id: 'pane-a', agentKey: 'claude', workspacePath: '/w', pinnedSessionId: OF_NOBODY, autoName: 'Water B plants',
        deferredRestore: { saved: { session_id: OF_NOBODY, auto_name: 'Water B plants', auto_name_source: 'llm' } },
      }
      released(pane, OF_NOBODY, [], [], { session_id, auto_name, auto_name_source, own: false, renamed: true }).told()
      expect(pane.deferredRestore?.saved).toEqual({ session_id, auto_name, auto_name_source })
    }
  })

  it('goes to the session the pane was found on since, not to the one before', async () => {
    const h = twoPanes({ pinnedSessionId: OF_A, pinnedFromRestore: true })
    await h.attributedToA(OF_NOBODY)
    const own = 'dddddddd-0000-4000-8000-000000000004'
    await released(h.paneA, OF_NOBODY, [], [], { session_id: own, auto_name: '', auto_name_source: '', own: true }).reconnected()
    expect(h.paneA.pinnedSessionId).toBe(own)
    expect(h.paneA.pinnedFromRestore).toBeUndefined()
  })

  it('remembers the name from before the event that gives the pane another one', async () => {
    const h = wholeHandler()
    await h.event({ detail: 'user', text: 'water the plants' })
    expect(h.paneA.autoName).toBe('named by the event')
    expect(h.paneA.sessionBefore).toMatchObject({ taken: OF_B })
    expect(h.paneA.sessionBefore?.autoName).toBeUndefined()
  })
})

describe('a session attributed to a pane while another pane in the folder is on it', () => {
  it('is not taken by a pane that remembers no session', async () => {
    const h = twoPanes({})
    await h.attributedToA(OF_B)
    expect(h.paneB.pinnedSessionId).toBe(OF_B)
    expect(h.paneA.pinnedSessionId).toBeUndefined()
    expect(h.persistPaneSession).not.toHaveBeenCalled()
    expect(h.noteConversation).not.toHaveBeenCalled()
  })

  it('is not taken by a pane whose own session has no transcript', async () => {
    const h = twoPanes({ pinnedSessionId: OF_A }, false)
    await h.attributedToA(OF_B)
    expect(h.paneA.pinnedSessionId).toBe(OF_A)
    expect(h.persistPaneSession).not.toHaveBeenCalled()
    // Nor is the pane said to have a conversation of its own: a rebuild would look for it.
    expect(h.noteConversation).not.toHaveBeenCalled()
  })

  it('is not taken by a restored pane, which takes its own once that shows up', async () => {
    const h = twoPanes({ pinnedSessionId: OF_A, pinnedFromRestore: true })
    await h.attributedToA(OF_B)
    expect(h.paneA).toMatchObject({ pinnedSessionId: OF_A, pinnedFromRestore: true })
    expect(h.noteConversation).not.toHaveBeenCalled()
    await h.attributedToA(OF_NOBODY)
    expect(h.paneA.pinnedSessionId).toBe(OF_NOBODY)
    expect(h.paneA.pinnedFromRestore).toBeUndefined()
  })

  it('is not taken when the other pane comes onto it while the own transcript is looked for', async () => {
    let look: (found: SessionResumability) => void = () => {}
    const h = twoPanes({ pinnedSessionId: OF_A }, () => new Promise((resolve) => { look = resolve }))
    await h.attributedToA(OF_NOBODY)
    h.paneB.pinnedSessionId = OF_NOBODY
    look(false)
    await new Promise((done) => setTimeout(done, 0))
    expect(h.paneA.pinnedSessionId).toBe(OF_A)
    expect(h.persistPaneSession).not.toHaveBeenCalled()
    // The refusal does not use up the one session it may still learn.
    const own = h.attributedToA('dddddddd-0000-4000-8000-000000000004')
    look(false)
    await own
    expect(h.paneA.pinnedSessionId).toBe('dddddddd-0000-4000-8000-000000000004')
  })

  it('is taken from the pane this one replaced', async () => {
    const h = twoPanes({ formerPaneIds: ['pane-b'] })
    await h.attributedToA(OF_B)
    expect(h.paneA.pinnedSessionId).toBe(OF_B)
    expect(h.noteConversation).toHaveBeenCalledTimes(1)
  })

  // What holds today, and has to go on holding.
  it('is not taken by a pane whose own session is on disk, or cannot be asked about', async () => {
    for (const onDisk of [true, null]) {
      const h = twoPanes({ pinnedSessionId: OF_A }, onDisk)
      await h.attributedToA(OF_B)
      expect(h.paneA.pinnedSessionId).toBe(OF_A)
      expect(h.persistPaneSession).not.toHaveBeenCalled()
    }
  })

  it('is taken in both cases when no other pane is on it', async () => {
    for (const own of [undefined, OF_A]) {
      const h = twoPanes({ pinnedSessionId: own }, false)
      await h.attributedToA(OF_NOBODY)
      expect(h.paneA.pinnedSessionId).toBe(OF_NOBODY)
      expect(h.noteConversation).toHaveBeenCalledTimes(1)
    }
  })
})

/** App.vue's whole agent.activity handler, on two panes neither of which had a
 *  turn: A has no transcript, B is on OF_B. What the test does not name is
 *  answered with nothing. */
function wholeHandler() {
  const start = source.indexOf("backend.on('agent.activity', (raw) => {")
  const end = source.indexOf('\n})\n', start)
  if (start < 0 || end < 0) throw new Error('Missing the agent.activity handler in App.vue')
  const js = ts.transpileModule(source.slice(start, end + 4), { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
  const paneA: Pane & { sessionOnDisk?: boolean } = { id: 'pane-a', agentKey: 'claude', workspacePath: '/w', pinnedSessionId: OF_A }
  const paneB: Pane = { id: 'pane-b', agentKey: 'claude', workspacePath: '/w', pinnedSessionId: OF_B }
  const paneTurnStartedAt = new Map<string, number>()
  let handle: (raw: unknown) => void = () => {}
  const nothing: unknown = new Proxy(() => {}, { get: () => nothing, apply: () => undefined })
  const known: Record<string, unknown> = {
    ...cliAwaitingInput, isRecordOfEndedTurn, isReplayedBeforeResume, relaunchReplayCutoff, activityMeansWorking, detailMeansToolUse,
    backend: { on: (_event: string, h: typeof handle) => { handle = h } },
    panes: { value: [paneA, paneB] }, paneRefs: {}, spawnHistory: { value: [] }, loopLimitWatchers: new Map(),
    paneTurnStartedAt, paneLastActiveAt: new Map(), paneTurnCompleteAt: new Map(), paneLastWorkingAt: new Map(),
    pinsSessionAtLaunch, classifyAttributedSession, confirmGhostAdoption,
    sessionGhostHealGate: createGhostHealGate(async () => false),
    noteConversation: (pane: typeof paneA) => { pane.sessionOnDisk = true },
    setPaneAutoName: () => { paneA.autoName = 'named by the event' },
    ...appFunctions(['noteSessionBefore'], { panes: { value: [paneA, paneB] } }),
  }
  const scope = new Proxy(known, {
    has: (_known, name) => typeof name === 'string' && (name in known || !(name in globalThis)),
    get: (_known, name) => (typeof name === 'string' ? known[name] ?? nothing : undefined),
  })
  new Function('scope', `with (scope) { ${js} }`)(scope)
  // The real choice between a new conversation and leaving the pane alone.
  const choice = /const fresh = (resumable === false && [\s\S]*?)\n    if \(resumable !== true && !fresh\)/.exec(source)
  if (!choice) throw new Error('Missing the choice of a new conversation in App.vue')
  return {
    paneA, paneTurnStartedAt,
    /** Settles once the look for the pane's own transcript is answered. */
    event: async (ev: Record<string, unknown>): Promise<void> => {
      handle({ event_type: 'agent_active', vendor: 'claude', pane_id: 'pane-a', session_id: OF_B, ...ev })
      await new Promise((done) => setTimeout(done, 0))
    },
    reopensFresh: (): unknown => new Function('resumable', 'opts', 'pane', 'paneId', 'paneTurnStartedAt', 'paneOnLimitMenu',
      `return ${ts.transpile(choice[1])}`)(false, { freshWhenNoTranscript: true }, paneA, 'pane-a', paneTurnStartedAt, () => false),
  }
}

// Known behaviour, not a goal: the event stamps the turn before the session it
// names is refused, so a pane nobody used is held like a used one. It takes a
// wrong attribution, and errs on the side that loses no conversation.
describe('an unused pane, once another pane\'s session was attributed to it', () => {
  it('is reopened fresh before that', () => {
    expect(wholeHandler().reopensFresh()).toBe(true)
  })

  it('counts as used after work there, and is left running', async () => {
    const h = wholeHandler()
    await h.event({ detail: 'hook:pre_tool_use' })
    expect(h.paneA.pinnedSessionId).toBe(OF_A)
    expect(h.paneA.sessionOnDisk).toBeUndefined()
    expect(h.paneTurnStartedAt.has('pane-a')).toBe(true)
    expect(h.reopensFresh()).toBe(false)
  })

  it('stays unused after a notice that is no work', async () => {
    const h = wholeHandler()
    await h.event({ detail: 'hook:notification', notification_type: 'idle_prompt' })
    expect(h.paneA.pinnedSessionId).toBe(OF_A)
    expect(h.paneTurnStartedAt.has('pane-a')).toBe(false)
    expect(h.reopensFresh()).toBe(true)
  })
})

describe('a pane whose CLI was cleared', () => {
  const NEXT = 'dddddddd-0000-4000-8000-000000000004'

  it('stays on the new conversation when the one before is heard of again', async () => {
    const h = twoPanes({ pinnedSessionId: OF_A }, false) // nothing said in the new one: no transcript
    h.moved(OF_NOBODY, true)
    h.persistPaneSession.mockClear()
    await h.attributedToA(OF_A)
    await h.attributedToA(OF_A)
    expect(h.paneA.pinnedSessionId).toBe(OF_NOBODY)
    expect(h.persistPaneSession).not.toHaveBeenCalled()
  })

  it('still goes where its CLI says it went next', () => {
    const h = twoPanes({ pinnedSessionId: OF_A }, false)
    h.moved(OF_NOBODY, true)
    h.moved(NEXT, false)
    expect(h.paneA.pinnedSessionId).toBe(NEXT)
  })

  it('can learn its own again once it is on one nobody cleared', async () => {
    const h = twoPanes({ pinnedSessionId: OF_A }, false)
    h.moved(OF_NOBODY, true)
    h.moved(NEXT, false)
    await h.attributedToA(OF_A)
    expect(h.paneA.pinnedSessionId).toBe(OF_A)
  })
})
