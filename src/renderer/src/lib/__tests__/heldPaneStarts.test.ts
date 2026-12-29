import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createHeldPaneStarts, type HeldPane, type HeldPaneRef } from '../heldPaneStarts'
import {
  _resetMessagingForTest, NOTICE_SENDER, useAgentMessaging,
  type MessagingDeps, type PersistedMessageRow, type PersistedMessageUpdate,
} from '../../composables/useAgentMessaging'

const PATH = '/w/new'
const tick = () => new Promise((r) => setTimeout(r, 0))

function pane(state: 'waiting' | 'declined' = 'waiting', over: Partial<HeldPane> = {}) {
  const record: HeldPane = { messagingName: 'worker', origin: 'manual', roleKey: '', kickoffPrompt: '', kickoffStatus: 'none', ...over }
  const ref: HeldPaneRef = {
    startHeld: { path: PATH, state },
    sessionId: null,
    startHeldNow: vi.fn(async () => { ref.startHeld = null; ref.sessionId = 's' }),
    declineHeldStart: vi.fn(() => { ref.startHeld = { path: PATH, state: 'declined' } }),
  }
  return { record, ref, settle: vi.fn() }
}

function setup(panes: Record<string, ReturnType<typeof pane>>) {
  const events: string[] = []
  const deps = {
    ref: (id: string) => panes[id]?.ref,
    pane: (id: string) => panes[id]?.record,
    onHeld: vi.fn(),
    startupDone: vi.fn(async (id: string) => { events.push(`ready:${panes[id].record.kickoffStatus}`) }),
    acpWaits: () => false,
    send: vi.fn(),
    mayAnswer: vi.fn(async () => ({ allowed: true, path: PATH }) as { allowed: boolean; path?: string; waits?: boolean } | null),
    answerTrust: vi.fn(),
    trustWatched: vi.fn((_id: string) => false),
    changed: vi.fn(),
    sleep: () => tick() as Promise<void>,
    startInTurn: vi.fn(),
    inTurn: vi.fn((_id: string) => false),
  }
  return { deps, events, starts: createHeldPaneStarts(deps) }
}

describe('panes whose folder the user has not allowed yet', () => {
  it('stop preparing at once, and all start once the folder is allowed', async () => {
    const panes = { a: pane(), b: pane(), other: pane() }
    panes.other.ref.startHeld = { path: '/w/other', state: 'waiting' }
    const { deps, events, starts } = setup(panes)
    for (const id of ['a', 'b', 'other'] as const) starts.hold(id, panes[id].settle)
    expect(deps.onHeld.mock.calls.flat()).toEqual(['a', 'b', 'other'])

    starts.answered(PATH, 'approved')
    starts.answered(PATH, 'approved')
    await tick()

    for (const id of ['a', 'b'] as const) {
      expect(panes[id].ref.startHeldNow).toHaveBeenCalledTimes(1)
      expect(panes[id].ref.startHeldNow).toHaveBeenCalledWith(false)
      expect(panes[id].settle).toHaveBeenCalledTimes(1)
      expect(panes[id].record.kickoffStatus).toBe('none')
    }
    expect(panes.other.ref.startHeldNow).not.toHaveBeenCalled()
    // The queue stays shut until the CLI's own launch prompt is out of the way.
    expect(events).toEqual(['ready:pending', 'ready:pending'])
  })

  it('no message goes in while the CLI is being started', async () => {
    const panes = { a: pane() }
    const { starts } = setup(panes)
    const seen: string[] = []
    panes.a.ref.startHeldNow = vi.fn(async () => { seen.push(panes.a.record.kickoffStatus); panes.a.ref.startHeld = null })
    starts.hold('a', panes.a.settle)
    starts.answered(PATH, 'approved')
    await tick()
    expect(seen).toEqual(['pending'])
  })

  it('refused: stays, starts nothing, and what waited for it goes on', async () => {
    const panes = { a: pane() }
    const { starts } = setup(panes)
    starts.hold('a', panes.a.settle)
    const waited = starts.settled('a')
    starts.answered(PATH, 'declined')
    await waited
    expect(starts.state('a')).toBe('declined')
    expect(panes.a.ref.startHeldNow).not.toHaveBeenCalled()
    expect(panes.a.settle).not.toHaveBeenCalled()
    expect(starts.queueTask('a', 'task')).toBe(false)
  })

  it('closed while it waits: nothing keeps waiting for it', async () => {
    const panes: Record<string, ReturnType<typeof pane>> = { a: pane() }
    const { starts } = setup(panes)
    starts.hold('a', panes.a.settle)
    const waited = starts.settled('a')
    delete panes.a
    await waited
  })

  it('allowed before the refused start came back: starts all the same', async () => {
    const panes = { a: pane() }
    const { starts } = setup(panes)
    starts.answered(PATH, 'approved')
    starts.hold('a', panes.a.settle)
    await tick()
    expect(panes.a.settle).toHaveBeenCalledTimes(1)
  })

  it('a backend that came back is asked again, and the pane still waits if it says so', async () => {
    const panes = { a: pane() }
    const { starts } = setup(panes)
    panes.a.ref.startHeldNow = vi.fn(async () => {})
    starts.hold('a', panes.a.settle)
    starts.askAgain()
    await tick()
    expect(panes.a.ref.startHeldNow).toHaveBeenCalledTimes(1)
    expect(panes.a.settle).not.toHaveBeenCalled()
    expect(panes.a.record.kickoffStatus).toBe('none')
    panes.a.ref.startHeldNow = vi.fn(async () => { panes.a.ref.startHeld = null })
    starts.answered(PATH, 'approved')
    await tick()
    expect(panes.a.settle).toHaveBeenCalledTimes(1)
  })

  it('a task given with the pane goes to its queue, once', () => {
    const panes = { a: pane('waiting', { kickoffPrompt: 'fix it', kickoffStatus: 'pending' }), role: pane('waiting', { kickoffPrompt: 'x', roleKey: 'dev' }) }
    const { deps, starts } = setup(panes)
    starts.hold('a', panes.a.settle)
    starts.hold('role', panes.role.settle)
    expect(deps.send.mock.calls).toEqual([['worker', 'fix it', '']])
    expect(panes.a.record).toMatchObject({ kickoffPrompt: '', kickoffStatus: 'none' })
    expect(panes.role.record.kickoffPrompt).toBe('x')
  })

  describe('the question the CLI asks about its folder', () => {
    it('is left alone when the user has to be asked first, and answered once they allow it', async () => {
      const panes = { a: pane() }
      panes.a.ref.startHeld = null
      panes.a.ref.sessionId = 's'
      const { deps, starts } = setup(panes)
      deps.mayAnswer.mockResolvedValueOnce({ allowed: false, path: PATH })
      expect(await starts.mayAnswer('a')).toBe(false)
      expect(starts.trustWaits('a')).toBe(true)
      starts.answered('/w/other', 'approved')
      expect(deps.answerTrust).not.toHaveBeenCalled()
      starts.answered(PATH, 'approved')
      expect(deps.answerTrust).toHaveBeenCalledExactlyOnceWith('a')
      expect(starts.trustWaits('a')).toBe(false)
      expect(await starts.mayAnswer('a')).toBe(true)
    })

    it('is asked for again once its card ran out', async () => {
      const panes = { a: pane() }
      panes.a.ref.startHeld = null
      panes.a.ref.sessionId = 's'
      const { deps, starts } = setup(panes)
      deps.mayAnswer.mockResolvedValueOnce({ allowed: false, path: PATH })
      await starts.mayAnswer('a')
      starts.askAgain()
      expect(starts.trustWaits('a')).toBe(false)
      expect(deps.answerTrust).toHaveBeenCalledExactlyOnceWith('a')
    })

    it('is not answered when they refuse, nor when the backend cannot be asked', async () => {
      const panes = { a: pane() }
      panes.a.ref.sessionId = 's'
      const { deps, starts } = setup(panes)
      deps.mayAnswer.mockResolvedValueOnce({ allowed: false, path: PATH })
      await starts.mayAnswer('a')
      starts.answered(PATH, 'declined')
      expect(deps.answerTrust).not.toHaveBeenCalled()
      expect(starts.trustWaits('a')).toBe(false)
      deps.mayAnswer.mockRejectedValueOnce(new Error('ws not open'))
      expect(await starts.mayAnswer('a')).toBe(false)
    })
  })
})

describe('Guard is switched off while panes wait', () => {
  const refuses = (p: ReturnType<typeof pane>) => {
    p.ref.startHeldNow = vi.fn(async () => { p.ref.startHeld = { path: PATH, state: 'waiting' } })
  }

  it('names every pane that waits, and leaves a refused one alone', async () => {
    const panes = { a: pane(), no: pane(), b: pane() }
    const { deps, starts } = setup(panes)
    for (const id of ['a', 'no', 'b'] as const) starts.hold(id, panes[id].settle)
    panes.no.ref.startHeld = { path: PATH, state: 'declined' }
    expect(starts.guardOff()).toEqual(['a', 'b'])
    expect(panes.a.ref.startHeldNow).not.toHaveBeenCalled()
    for (const id of ['a', 'no', 'b']) await starts.startWaiting(id)
    expect(panes.a.settle).toHaveBeenCalledTimes(1)
    expect(panes.b.settle).toHaveBeenCalledTimes(1)
    expect(panes.no.ref.startHeldNow).not.toHaveBeenCalled()
    // Its turn comes once more: it runs already.
    await starts.startWaiting('a')
    expect(panes.a.ref.startHeldNow).toHaveBeenCalledTimes(1)
    expect(deps.startInTurn).not.toHaveBeenCalled()
  })

  it('a message goes in only after the CLI has started', async () => {
    const panes = { a: pane() }
    const { events, starts } = setup(panes)
    starts.hold('a', panes.a.settle)
    starts.guardOff()
    await starts.startWaiting('a')
    expect(events).toEqual(['ready:pending'])
    expect(panes.a.record.kickoffStatus).toBe('none')
  })

  it('panes refused just after that are each tried once more', async () => {
    const panes = { a: pane(), b: pane() }
    const { deps, starts } = setup(panes)
    expect(starts.guardOff()).toEqual([])
    starts.hold('a', panes.a.settle)
    starts.hold('b', panes.b.settle)
    expect(deps.startInTurn.mock.calls).toEqual([[['a']], [['b']]])
    // Guard is on again: they go on waiting.
    for (const id of ['a', 'b'] as const) {
      refuses(panes[id])
      await starts.startWaiting(id)
      expect(starts.state(id)).toBe('waiting')
      expect(panes[id].settle).not.toHaveBeenCalled()
    }
    expect(deps.startInTurn).toHaveBeenCalledTimes(2)
  })

  it('a start under way at that moment is tried once more when it is refused', async () => {
    const panes = { a: pane() }
    const { deps, starts } = setup(panes)
    let refuse = (): void => {}
    panes.a.ref.startHeldNow = vi.fn(async () => {
      panes.a.ref.startHeld = null
      await new Promise<void>((r) => { refuse = r })
      panes.a.ref.startHeld = { path: PATH, state: 'waiting' }
    })
    starts.hold('a', panes.a.settle)
    starts.askAgain()
    expect(starts.guardOff()).toEqual([])
    refuse()
    await tick()
    expect(deps.startInTurn.mock.calls).toEqual([[['a']]])
  })

  it('long after that a start is only asked about', () => {
    vi.useFakeTimers()
    try {
      const panes = { a: pane() }
      const { deps, starts } = setup(panes)
      starts.guardOff()
      vi.advanceTimersByTime(10_001)
      starts.hold('a', panes.a.settle)
      expect(deps.startInTurn).not.toHaveBeenCalled()
    } finally {
      vi.useRealTimers()
    }
  })

  it('a new connection does not start those that wait for their turn', async () => {
    const panes = { a: pane(), b: pane() }
    const { deps, starts } = setup(panes)
    starts.hold('a', panes.a.settle)
    starts.hold('b', panes.b.settle)
    deps.inTurn.mockImplementation((id) => id === 'a')
    starts.askAgain()
    await tick()
    expect(panes.a.ref.startHeldNow).not.toHaveBeenCalled()
    expect(panes.b.ref.startHeldNow).toHaveBeenCalledTimes(1)
  })

  it('a running CLI that only asks about its folder is answered at once, not in turn', async () => {
    const panes = { a: pane() }
    panes.a.ref.startHeld = null
    panes.a.ref.sessionId = 's'
    const { deps, starts } = setup(panes)
    deps.mayAnswer.mockResolvedValueOnce({ allowed: false, path: PATH, waits: true })
    await starts.mayAnswer('a')
    expect(starts.guardOff()).toEqual([])
    expect(deps.answerTrust).toHaveBeenCalledExactlyOnceWith('a')
    // Told no just after that: asked once more.
    deps.mayAnswer.mockClear()
    deps.mayAnswer.mockResolvedValueOnce({ allowed: false, path: PATH, waits: true })
    expect(await starts.mayAnswer('a')).toBe(true)
    expect(deps.mayAnswer).toHaveBeenCalledTimes(2)
    deps.mayAnswer.mockResolvedValueOnce({ allowed: false, path: PATH, waits: true })
    expect(await starts.mayAnswer('a')).toBe(false)
  })

  it('a running CLI whose folder the user refused is not answered, though it is asked about again', async () => {
    const panes = { a: pane() }
    panes.a.ref.startHeld = null
    panes.a.ref.sessionId = 's'
    const { deps, starts } = setup(panes)
    deps.mayAnswer.mockResolvedValueOnce({ allowed: false, path: PATH, waits: true })
    await starts.mayAnswer('a')
    starts.answered(PATH, 'declined')
    deps.mayAnswer.mockResolvedValueOnce({ allowed: false, path: PATH, waits: false })
    expect(await starts.mayAnswer('a')).toBe(false)
    starts.guardOff()
    expect(deps.answerTrust).not.toHaveBeenCalled()
    expect(starts.trustWaits('a')).toBe(true)
  })

  it('with Guard on, one the user refused waits on, and is asked for again on a new connection', async () => {
    const panes = { a: pane() }
    panes.a.ref.startHeld = null
    panes.a.ref.sessionId = 's'
    const { deps, starts } = setup(panes)
    deps.mayAnswer.mockResolvedValueOnce({ allowed: false, path: PATH, waits: false })
    expect(await starts.mayAnswer('a')).toBe(false)
    expect(starts.trustWaits('a')).toBe(true)
    expect(deps.answerTrust).not.toHaveBeenCalled()
    starts.askAgain()
    expect(deps.answerTrust).toHaveBeenCalledExactlyOnceWith('a')
    expect(starts.trustWaits('a')).toBe(false)
  })

  it('a pane whose screen is still watched is left to that watch, so it is answered once', async () => {
    const panes = { a: pane() }
    panes.a.ref.startHeld = null
    panes.a.ref.sessionId = 's'
    const { deps, starts } = setup(panes)
    deps.mayAnswer.mockResolvedValueOnce({ allowed: false, path: PATH, waits: true })
    await starts.mayAnswer('a')
    deps.trustWatched.mockReturnValue(true)
    starts.guardOff()
    expect(deps.answerTrust).not.toHaveBeenCalled()
    expect(starts.trustWaits('a')).toBe(false)  // which lets the watch ask again and answer
  })
})

describe('messages to a pane that waits', () => {
  let clock: number
  let hold: string | null
  let typed: string[]
  let rows: PersistedMessageRow[]
  let m: ReturnType<typeof useAgentMessaging>

  function window_(): void {
    _resetMessagingForTest()
    m = useAgentMessaging()
    const deps: MessagingDeps = {
      now: () => clock,
      deliver: async (id, text) => { if (id === 'child') typed.push(text); return true },
      isPaneIdle: (id) => id !== 'child' || hold === null,
      idleHoldKey: (id) => (id === 'child' ? hold : null),
      persistAppend: (r) => { rows.push(...r) },
      persistUpdate: (updates: PersistedMessageUpdate[]) => {
        for (const u of updates) Object.assign(rows.find((r) => r.uid === u.uid) ?? {}, u)
      },
    }
    m.configureMessaging(deps)
  }
  function starts() {
    const panes = { child: pane() }
    const { deps } = setup(panes)
    deps.send.mockImplementation((name: string, task: string, from: string) => {
      m.sendMessage(from || NOTICE_SENDER, name, task, from ? {} : { includeReplyHint: false })
    })
    return createHeldPaneStarts(deps)
  }

  beforeEach(() => {
    clock = 1_000_000
    hold = 'folder-ask'
    typed = []
    rows = []
    window_()
  })

  it.each([['another pane', 'parent'], ['no pane', '']])(
    'a task from %s survives a restart of the backend and the window, and goes in once', async (_, from) => {
      m.registerPane('boss', 'claude', 'parent', '/w')
      m.registerPane('child', 'claude', 'worker', '/w')
      expect(starts().queueTask('child', 'the task', from)).toBe(true)
      m.pump()
      await tick()
      expect(typed).toEqual([])

      // Everything restarts; only the stored rows are left.
      const stored = rows.map((r) => ({ ...r, recipient_workspace: '/w' }))
      window_()
      clock += 60_000
      m.hydrateLog(stored)
      m.registerPane('boss', 'claude', 'parent', '/w')
      m.registerPane('child', 'claude', 'worker', '/w')
      m.pump()
      await tick()
      expect(typed).toEqual([])

      hold = null
      for (let i = 0; i < 3; i++) { m.pump(); await tick() }
      expect(typed.filter((t) => t.includes('the task'))).toHaveLength(1)
    })

  it('the sender hears at once that the user is asked, and the message is kept', async () => {
    m.registerPane('boss', 'claude', 'parent', '/w')
    m.registerPane('child', 'claude', 'worker', '/w')
    const sent = m.sendMessage('parent', 'worker', 'hello')
    m.pump()
    await tick()
    m.pump()
    await tick()
    expect(sent.status).toBe('queued')
    expect(sent.hold).toEqual({ key: 'folder-ask' })
    const notices = m.messages.value.filter((x) => x.to === 'parent' && x.kind === 'notice')
    expect(notices).toHaveLength(1)
    expect(notices[0].content).toContain('Waiting for the user to allow its folder')
  })
})

// App.vue cannot be mounted here: its wiring is read from source.
const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
function body(start: string, end = '\n}\n'): string {
  const i = app.indexOf(start)
  expect(i, start).toBeGreaterThan(-1)
  return app.slice(i, app.indexOf(end, i))
}

describe('App.vue asks the same thing everywhere', () => {
  it('a waiting pane is no stalled, broken or busy one', () => {
    expect(body('function messagingHoldKey(')).toContain("if (heldStarts.state(paneId) === 'waiting') return 'folder-ask'")
    expect(body('function followPaneBusy(')).toContain("if (hold === 'folder-ask') return false")
    expect(body('async function judgeQuotaPaneReadiness(')).toContain("hold === 'folder-ask') return { ready: false, reason: 'refused' }")
    // Its badge says it waits for the user; that is no turn to wait for, either.
    expect(app).toContain("(shown === 'running' || shown === 'awaiting') && !heldStarts.state(p.id)) interruptedAtBackendLoss.add(p.id)")
    expect(body('async function scanPanesForRescue(')).toContain('!heldStarts.state(p.id)')
    expect(body('async function rescuePane(')).toContain("if (heldStarts.state(paneId)) return")
    expect(body('function updateRestartSettleOf(')).toContain("heldStarts.state(paneId) ? 'stopped'")
    expect(body('function paneShowsPrepOverlay(')).toContain('if (heldStarts.state(p.id)) return false')
  })

  it('a wait gives its place in a restore back', () => {
    expect(body('const heldStarts = createHeldPaneStarts({', '\n})\n')).toContain("setPrepStatus(pane, 'ready')")
  })

  it('every way of typing a first task queues it for a pane that waits', () => {
    const typed = [...app.matchAll(/injectStandaloneTask\(paneId, /g)].map((x) => app.slice(Math.max(0, x.index - 330), x.index))
    expect(typed).toHaveLength(5)
    for (const before of typed) expect(before).toContain('heldStarts.queueTask(')
    expect(body('async function kickoffRequestedPane(')).toContain('if (heldStarts.queueTask(paneId, task, parentName)) {')
    expect(body('async function dispatchPromptToPane(')).toContain('heldStarts.queueTask(paneId, prompt)')
    expect(body('async function activateStage(', '\nasync function ')).toContain('await heldStarts.settled(pane.id)')
  })

  it('an agent that opens a pane in a refused folder is told so', () => {
    expect(body('async function kickoffRequestedPane(')).toContain("emitKickoffVerdict('folder-start-declined'")
    expect(app).toContain("reportStandalone('folder-start-declined'")
  })

  it('only a person\'s own start asks again about a folder they refused', () => {
    expect(body('async function rebuildPaneClean(')).toContain('userInitiated: true')
    expect(body('async function onManualResume(')).toContain('userInitiated: true')
    expect(body('async function onManualSpawn(')).toContain('userInitiated: !quota && openedByHand !== false,')
    // An issue or a plan handed over, a chat pane, a run, a contest.
    expect(body('async function onAcpSpawn(')).toContain('userInitiated: !payload.restored')
    expect(app).toContain('onAcpSpawn(withPaneDefaultKey(p), byHand)')
    expect(app).toContain('void acp.restore(workspacePath, (p) => onAcpSpawn({ ...p, roleKey: \'\', stageId: \'\' }))')
    expect(app).toContain('userInitiated: pipelineStartingByUser,')
    expect(app).toMatch(/pipelineStartingByUser = !payload\.childOf && \(payload\.byUser \?\? \(payload\.origin \?\? 'user'\) === 'user'\)/)
    expect(app).toContain('try { await preSpawnStage(startIndex) } finally { pipelineStartingByUser = false }')
    // What an agent opens, and a judge that comes later, is nobody's press.
    expect(app).toContain('await createStandaloneRequestedPane(ev.target_workspace as string, spawnReq)\n')
    expect(body('async function deliverToAnswerer(')).not.toMatch(/\}, (?:true|sender)/)
    expect(app.match(/^ +userInitiated: (?!boolean)/gm)).toHaveLength(10)
  })

  // Guard's other protections go by it too, so a new line here is a decision:
  // userInitiated is also said of an agent's rebuild and of a move to another account.
  it('only these say the user opened a pane by hand', () => {
    const lines = app.split('\n').map((line) => line.trim()).filter((line) => /openedByHand|on(?:Manual|Acp)Spawn\(.*(?:true|byHand)\)"/.test(line) && !/^\/?\*/.test(line))
    expect(lines).toEqual([
      'openedByHand?: boolean', // a new pane's options
      'openedByHand: opts.openedByHand,', // spawnPane, to the pane
      'async function onAcpSpawn(payload: SpawnPayload, openedByHand?: boolean): Promise<string | null> {',
      'openedByHand,',
      'async function onManualSpawn(payload: SpawnPayload, quota?: { transactionId: string; originalPaneId: string }, openedByHand?: boolean): Promise<string | null> {',
      'userInitiated: !quota && openedByHand !== false, // false: an agent ran the sidebar\'s command',
      'openedByHand,',
      'openedByHand?: boolean', // a rebuild's options
      'openedByHand: opts?.openedByHand,',
      'if (resumes) await rebuildPaneViaResume(paneId, { byUser: true, openedByHand: true, tellStopped: true, freshWhenGone: refused })', // Restart
      "else await rebuildPaneClean(paneId, '', '', { byUser: true, openedByHand: true })",
      'async function rebuildPaneClean(paneId: string, commandOverride = \'\', recordCommand = \'\', by?: { byUser?: boolean; openedByHand?: boolean; reopenReason?: string }): Promise<boolean> {',
      'openedByHand: by?.openedByHand,',
      '@spawn="(p: SpawnPayload, byHand?: boolean) => onManualSpawn(withPaneDefaultKey(p), undefined, byHand)"', // the add menu and dialog
      '@spawn-acp="(p: SpawnPayload, byHand?: boolean) => onAcpSpawn(withPaneDefaultKey(p), byHand)"',
    ])
    const sidebar = readFileSync(resolve(process.cwd(), 'src/renderer/src/components/ControlPane.vue'), 'utf8')
    const said = sidebar.split('\n').map((line) => line.trim())
      .filter((line) => /byHand\b|, true\)/.test(line) && /spawn|^}, /i.test(line) && !/^\/?\*/.test(line))
    expect(said).toEqual([
      "(e: 'spawn', payload: SpawnPayload, byHand?: boolean): void",
      "(e: 'spawn-acp', payload: SpawnPayload, byHand?: boolean): void",
      'function emitSpawn(agentKey: string, customName?: string, roleKey: RoleKey = pickedRole.value, byHand = false): void {',
      '}, byHand)',
      "spawn(agentKey, '', true)", // a CLI picked in the add menu
      '}, true)', // an ACP pane picked there
      "emitSpawn(agentKey, name, '', true)", // a new agent named there
      'function spawn(agentKey: string = activeSpawnAgent.value, roleKey: RoleKey = pickedRole.value, byHand = false): Promise<void> | void {',
      'return spawnOrOfferInstall(agentKey, roleKey, byHand)',
      'emitSpawn(agentKey, undefined, roleKey, byHand)',
      'async function spawnOrOfferInstall(agentKey: string, roleKey: RoleKey, byHand: boolean): Promise<void> {',
      'emitSpawn(agentKey, undefined, roleKey, byHand)',
      '<button class="primary wide" :disabled="!canSpawn || !!modelRefusal" @click="spawn(undefined, undefined, true)">{{ $t(\'action.add-to-grid\') }}</button>',
      '@spawn="emit(\'spawn\', $event, true)"', // the dialog for a new commander
    ])
    expect(app.match(/controlPaneRef\?\.spawn\([^)]*\)/g)).toEqual(['controlPaneRef?.spawn(undefined, undefined, true)']) // the empty stage's button
    expect(app.match(/[^\w]restartPane\(/g)).toHaveLength(2) // the function, and the pane's own Restart
    // What an agent or a timer can start as well says nothing.
    for (const start of ['async function rebuildFocusedPane(', 'async function moveAgentPaneAccount(', 'async function rebuildCarrying(']) {
      if (app.includes(start)) expect(body(start)).not.toContain('openedByHand')
    }
  })
})
