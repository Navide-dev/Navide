// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { planFollowAll } from '../../lib/accountFollowAll'
import { isAccountFixed } from '../../lib/accountFollowPanes'
import { createAccountSwitchQueue } from '../../lib/accountSwitchQueue'
import { SWITCH_RESTART_PARALLEL } from '../../lib/accountSwitchRestart'
import { RESUME_BOOT_MAX_MS } from '../../lib/resumeBoot'

// cli_account_switch follow_all in one window: the real App functions around
// the real switch queue, with the window's state and the rebuild replaced.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const NAMES = [
  'followAllAccountPanes', 'queuePaneFollow', 'unfixAgentPaneAccount', 'followPaneBusy', 'followSessions',
  'followPaneNow', 'paneAccountFixed', 'switchRestartsSettling', 'trackSwitchRestart',
  'restartSeat', 'returnRestartSeat', 'claudeKeyClosedToAgents',
]
const js = ts.transpileModule(NAMES.map((name) => {
  const node = ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === name)
  if (!node) throw new Error(`App.vue has no function ${name}`)
  return node.getText(ast)
}).join('\n'), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText

// Kept for the untimed harness: a wait it leaves behind must not run on a later
// test's fake clock.
const realSetTimeout = setTimeout

// `timed`: the queue's own 2 s rounds and the real sleeps, under fake timers.
function harness(list: Record<string, unknown>[], timed = false) {
  const panes = ref<any[]>(list.map((p) => ({
    agentKey: 'claude', realized: true, profileId: 'old', workspacePath: '/ws/a', session: `s-${p.id}`, ...p })))
  const status: Record<string, string> = {}
  const hold: Record<string, string> = {}
  const following = new Set<string>()
  const back = new Set<string>()
  const spent = { live: false }
  const active = { id: 'live' }
  const key: Record<string, unknown> = { id: 'key', authKind: 'api-key' }
  const seats = new Set<string>()
  const limit = { seats: 3, onAsk: () => {} }
  const settled = vi.fn()
  const queue = createAccountSwitchQueue(timed ? {} : { setTimer: () => 0, clearTimer: () => undefined })
  const rebuild = vi.fn(async (id: string, o: any): Promise<string | undefined> => {
    panes.value = panes.value.map((p) => (p.id === id ? { ...p, id: `${id}-new`, profileId: 'live' } : p))
    if (following.delete(id)) following.add(`${id}-new`)
    o.onReplaced(`${id}-new`)
    return undefined
  })
  const scope = {
    panes, planFollowAll, isAccountFixed, SWITCH_RESTART_PARALLEL, accountSwitchQueue: queue,
    cliProfilesApi: {
      ensureLoaded: async () => {}, loaded: { value: true }, defaultProfileId: () => active.id,
      profilesForAgent: () => [{ id: 'old' }, key],
    },
    accountFollow: { has: (id: string) => following.has(id), add: (id: string) => following.add(id), remove: (id: string) => following.delete(id) },
    followDirSignedIn: () => true, followPaneInput: (p: any) => ({ name: p.id }), followAccountLabel: (id: string) => id,
    acp: { owns: () => false }, paneResumeSessionId: (p: any) => p.session,
    paneRefs: new Proxy({}, { get: (_t, id: string) => ({ displayStatus: status[id] ?? 'idle', sessionId: back.has(id) ? 'pty' : '' }) }),
    paneBusyForRebuild: (s?: string) => (s === 'running' || s === 'starting' ? s : false),
    messagingHoldKey: (id: string) => hold[id] ?? null,
    accountReadingSpent: () => spent.live, tellPanesOffLogin: vi.fn(), rebuildCarrying: (id: string, o: any) => rebuild(id, o),
    userDialogShown: () => false, paneHasBackgroundTasks: () => false, switchQuietTurn: () => false,
    paneOnPaidLimitMenu: () => false,
    switchPending: { replaced: () => {} },
    switchRestartedAt: new Map(), switchRestartStartedAt: new Map(), RESUME_BOOT_MAX_MS, resumeTypingHeld: () => false,
    switchToastContext: () => ({}), onQueuedAccountSwitchSettled: () => settled,
    sleep: (ms: number) => new Promise((r) => (timed ? setTimeout(r, ms) : realSetTimeout(r, 0))),
    backend: { send: async (_type: string, p: { pane_id: string; release: boolean }) => {
      if (p.release) seats.delete(p.pane_id)
      else if (seats.size < limit.seats) {
        seats.add(p.pane_id)
        if (timed) setTimeout(() => seats.delete(p.pane_id), 60_000) // as the backend does
      }
      limit.onAsk()
      return { payload: { granted: seats.has(p.pane_id) } }
    } },
    FOLLOW_SWITCH_AGENT: 'claude', DEFAULT_SLOT_ID: '__default__',
  }
  const run = new Function(...Object.keys(scope), `${js}\nreturn followAllAccountPanes`)(...Object.values(scope)) as
    (args: Record<string, unknown>, caller: string) => Promise<any>
  return { panes, status, hold, following, back, spent, active, key, seats, limit, settled, queue, rebuild, all: (args = {}) => run(args, 'caller') }
}
const ids = (rows: { paneId: string }[]): string[] => rows.map((r) => r.paneId)
const reopened = (h: ReturnType<typeof harness>): string[] => h.rebuild.mock.calls.map(([id]) => id)

describe('App.vue follow_all', () => {
  it('sorts the fixed panes, and marks the ones not opened yet without opening them', async () => {
    const saved = { deferredRestore: { saved: { profile_id: 'old' } }, realized: false, profileId: undefined }
    const h = harness([
      { id: 'free' }, { id: 'works' }, { id: 'closed', ...saved }, { id: 'key', profileId: 'key' },
      { id: 'login', isLogin: true }, { id: 'far', sshRemote: {} }, { id: 'new', session: '' },
      { id: 'closed-key', ...saved, deferredRestore: { saved: { profile_id: 'key' } } },
      { id: 'follows', profileId: undefined }, { id: 'codex', agentKey: 'codex' },
    ])
    h.status.works = 'running'
    const out = await h.all()
    expect([ids(out.marked), ids(out.restarting), ids(out.waiting)]).toEqual([['closed'], ['free'], ['works']])
    expect(out.skipped.map((r: any) => [r.paneId, r.reason])).toEqual([
      ['key', 'api-key'], ['login', 'sign-in-pane'], ['far', 'remote-pane'], ['new', 'no-conversation'],
      ['closed-key', 'api-key']])
    expect([...h.following]).toEqual(['closed'])
    await h.queue.tick()
    expect(reopened(h)).toEqual(['free'])
    expect(h.rebuild).toHaveBeenCalledWith('free', expect.objectContaining({ profileId: '', switchCause: 'follow-all' }))
  })

  it('leaves a pane not opened yet alone when new panes start on an API key', async () => {
    const h = harness([{ id: 'closed', realized: false, deferredRestore: { saved: { profile_id: 'old' } } }])
    expect((await h.all({ keyForNewPanes: true })).skipped).toMatchObject([{ paneId: 'closed', reason: 'would-use-api-key' }])
    expect(h.following.size).toBe(0)
  })

  it.each([['running', ''], ['awaiting', ''], ['idle', 'typing']])('a pane %s %s is reopened only once it is free', async (status, hold) => {
    const h = harness([{ id: 'a' }])
    h.status.a = status
    if (hold) h.hold.a = hold
    await h.all()
    await h.queue.tick()
    expect(h.rebuild).not.toHaveBeenCalled()
    h.status.a = 'idle'
    delete h.hold.a
    await h.queue.tick()
    expect(reopened(h)).toEqual(['a'])
  })

  it('brings back at most three at a time', async () => {
    const h = harness(Array.from({ length: 10 }, (_, i) => ({ id: `p${i}` })))
    await h.all()
    await h.queue.tick()
    await h.queue.tick()
    expect(h.rebuild).toHaveBeenCalledTimes(3)
    h.back.add('p0-new')
    await vi.waitFor(() => expect(h.seats.size).toBe(2))
    await h.queue.tick()
    expect(h.rebuild).toHaveBeenCalledTimes(4)
  })

  describe('on the queue\'s own rounds', () => {
    beforeEach(() => { vi.useFakeTimers() })
    afterEach(() => { vi.useRealTimers() })
    const many = (n: number) => harness(Array.from({ length: n }, (_, i) => ({ id: `p${i}` })), true)

    it('ten panes are each reopened once, three at a time, and nothing is left queued or seated', async () => {
      const h = many(10)
      const reopen = h.rebuild.getMockImplementation()!
      const at: number[] = []
      let most = 0
      h.rebuild.mockImplementation(async (id, o) => {
        at.push(Date.now())
        most = Math.max(most, at.length - h.back.size) // reopened, not loaded yet
        setTimeout(() => h.back.add(`${id}-new`), 5_501)
        return reopen(id, o)
      })
      await h.all()
      await vi.advanceTimersByTimeAsync(60_000)
      expect(reopened(h)).toEqual(Array.from({ length: 10 }, (_, i) => `p${i}`))
      expect(most).toBe(3)
      // Loaded just after a look: the next one is 499 ms away, then the 2 s round.
      expect(at[3] - (at[0] + 5_501)).toBeLessThanOrEqual(2_500)
      expect([h.queue.size, h.seats.size]).toEqual([0, 0])
      expect(h.settled.mock.calls.map(([o]) => o.status)).toEqual(Array(10).fill('switched-pane'))
    })

    it('panes that never load keep the next one waiting for as long as a boot may take, not longer', async () => {
      const h = many(4)
      await h.all()
      await vi.advanceTimersByTimeAsync(2_000)
      expect(h.rebuild).toHaveBeenCalledTimes(3)
      await vi.advanceTimersByTimeAsync(RESUME_BOOT_MAX_MS - 1)
      expect(h.rebuild).toHaveBeenCalledTimes(3)
      await vi.advanceTimersByTimeAsync(2_001)
      expect(h.rebuild).toHaveBeenCalledTimes(4)
    })
  })

  it('three busy panes hold no seat: a free one still gets through', async () => {
    const h = harness([{ id: 'a' }, { id: 'b' }, { id: 'c' }, { id: 'free' }])
    h.status.a = h.status.b = h.status.c = 'running'
    await h.all()
    await h.queue.tick()
    expect(reopened(h)).toEqual(['free'])
    expect([...h.seats]).toEqual(['free'])
    h.back.add('free-new')
    await vi.waitFor(() => expect(h.seats.size).toBe(0))
  })

  it('without a seat it stays queued; one that got busy meanwhile gives its seat back', async () => {
    const h = harness([{ id: 'a' }])
    h.limit.seats = 0
    await h.all()
    await h.queue.tick()
    expect(h.queue.size).toBe(1)
    h.limit.seats = 3
    h.limit.onAsk = () => { h.status.a = 'running' }
    await h.queue.tick()
    expect(h.rebuild).not.toHaveBeenCalled()
    await vi.waitFor(() => expect(h.seats.size).toBe(0))
    expect(h.queue.size).toBe(1)
  })

  it.each([
    ['is called off', (h: ReturnType<typeof harness>) => h.queue.cancel('pane:a'), 0],
    ['is put on another account', (h: ReturnType<typeof harness>) => { h.panes.value[0].profileId = 'other' }, 0],
    ['is replaced by a newer one that waits', (h: ReturnType<typeof harness>) => h.queue.enqueue({
      key: 'pane:a', waiting: () => 1, run: async () => ({ status: 'switched-pane' }), settle: vi.fn() }), 1],
  ] as const)('a pane whose switch %s while it asks for a seat is not reopened, and the seat goes back', async (_what, change, left) => {
    const h = harness([{ id: 'a' }])
    const taken: number[] = []
    h.limit.onAsk = () => { taken.push(h.seats.size); if (taken.length === 1) change(h) }
    await h.all()
    await h.queue.tick()
    await vi.waitFor(() => expect(taken).toEqual([1, 0]))
    await h.queue.tick()
    expect(h.rebuild).not.toHaveBeenCalled()
    expect(h.following.size).toBe(0)
    expect(h.queue.size).toBe(left)
  })

  it('a pane that outlasts its seat is reopened once, while another takes the seat', async () => {
    const h = harness([{ id: 'slow' }, { id: 'next' }])
    h.limit.seats = 1
    const reopen = h.rebuild.getMockImplementation()!
    let loaded = (): void => {}
    h.rebuild.mockImplementationOnce(async (id, o) => {
      await new Promise<void>((r) => { loaded = r })
      return reopen(id, o)
    })
    await h.all()
    const first = h.queue.tick()
    await vi.waitFor(() => expect(h.rebuild).toHaveBeenCalledTimes(1))
    h.seats.clear() // 60 s passed
    await h.queue.tick()
    expect(reopened(h)).toEqual(['slow', 'next'])
    loaded()
    await first
    await h.queue.tick()
    expect(reopened(h)).toEqual(['slow', 'next'])
    expect(h.queue.size).toBe(0)
  })

  it('once the login is spent a pane stays queued without a notice, is listed, and goes on after a switch', async () => {
    const h = harness([{ id: 'a' }, { id: 'asleep', realized: false, deferredRestore: { saved: { profile_id: 'old' } } }])
    h.following.add('asleep')
    await h.all()
    h.following.delete('asleep')
    h.spent.live = true
    await h.queue.tick()
    expect(h.settled).not.toHaveBeenCalled()
    expect(h.seats.size).toBe(0)
    expect(await h.all({ listOnly: true })).toEqual({ status: 'accepted', waiting: [expect.objectContaining({ paneId: 'a', name: 'a' })] })
    expect(h.following.size).toBe(0)
    expect(h.queue.list()[0].to).toBe('live')
    h.active.id = 'fresh'
    h.spent.live = false
    expect(h.queue.list()[0].to).toBe('fresh')
    await h.queue.tick()
    expect(reopened(h)).toEqual(['a'])
    expect(source).toContain('watch(() => cliProfilesApi.defaultProfileId(FOLLOW_SWITCH_AGENT), () => publishQueuedAccountSwitches(accountSwitchQueue.list()))')
  })

  it.each([['running', ''], ['awaiting', ''], ['idle', 'typing']])('after the wait for quota a pane %s %s still waits', async (status, hold) => {
    const h = harness([{ id: 'a' }])
    h.spent.live = true
    await h.all()
    await h.queue.tick()
    h.spent.live = false
    h.status.a = status
    if (hold) h.hold.a = hold
    await h.queue.tick()
    expect(h.rebuild).not.toHaveBeenCalled()
    h.status.a = 'idle'
    delete h.hold.a
    await h.queue.tick()
    expect(reopened(h)).toEqual(['a'])
  })

  it('a pane called off or moved while it waits for quota is not reopened', async () => {
    const h = harness([{ id: 'a' }, { id: 'b' }])
    h.spent.live = true
    await h.all()
    await h.queue.tick()
    h.queue.cancel('pane:a')
    h.panes.value[1].profileId = 'other'
    h.spent.live = false
    await h.queue.tick()
    expect(h.rebuild).not.toHaveBeenCalled()
    expect(h.queue.size).toBe(0)
  })

  it('a pane whose reopen fails stays fixed; one already queued keeps its own switch', async () => {
    const h = harness([{ id: 'a' }, { id: 'b' }])
    const other = vi.fn(async () => ({ status: 'switched-pane' }))
    h.queue.enqueue({ key: 'pane:b', waiting: () => 0, run: other, settle: vi.fn() })
    h.rebuild.mockResolvedValueOnce('spawn-failed')
    expect((await h.all()).skipped).toMatchObject([{ paneId: 'b', reason: 'already-queued' }])
    await h.queue.tick()
    expect(h.settled).toHaveBeenCalledWith(expect.objectContaining({
      status: 'refused', code: 'spawn-failed', from: 'old', to: 'live', paneName: 'a' }))
    expect(h.following.has('a')).toBe(false)
    expect(other).toHaveBeenCalled()
  })

  it('does not reopen a pane the user made follow, moved or closed while it waited, nor any once the login is spent', async () => {
    const h = harness([{ id: 'a' }, { id: 'b' }, { id: 'c' }, { id: 'd' }])
    await h.all()
    h.following.add('a')
    h.panes.value = h.panes.value.filter((p) => p.id !== 'c').map((p) => (p.id === 'b' ? { ...p, profileId: 'other' } : p))
    h.spent.live = true
    await h.queue.tick()
    expect(h.rebuild).not.toHaveBeenCalled()
    expect(h.settled.mock.calls.map(([o]) => o.status)).toEqual(['superseded', 'superseded', 'superseded'])
    expect(h.queue.list().map((j) => j.paneName)).toEqual(['d'])
    expect(h.following.has('a')).toBe(true)
  })

  it('moves no pane onto a key agents may not use, made active while it waited; it goes once they may', async () => {
    const h = harness([{ id: 'a' }])
    await h.all()
    h.active.id = 'key'
    await h.queue.tick()
    expect(h.rebuild).not.toHaveBeenCalled()
    expect([h.queue.size, h.seats.size, h.following.size]).toEqual([1, 0, 0])
    h.key.allowAgents = true
    await h.queue.tick()
    expect(reopened(h)).toEqual(['a'])
  })

  it('marks and queues nothing when the active account became such a key since the backend looked', async () => {
    const h = harness([{ id: 'a' }, { id: 'asleep', realized: false, deferredRestore: { saved: { profile_id: 'old' } } }])
    h.active.id = 'key'
    expect(await h.all()).toEqual({ status: 'accepted', waiting: [] })
    expect([h.queue.size, h.following.size]).toEqual([0, 0])
    h.key.allowAgents = true
    await h.all()
    expect([h.queue.size, [...h.following]]).toEqual([1, ['asleep']])
  })

  it('looks once more right before the old CLI is ended', async () => {
    const h = harness([{ id: 'a' }])
    const reopen = h.rebuild.getMockImplementation()!
    h.rebuild.mockImplementationOnce(async (id, o) => {
      h.active.id = 'key' // while its conversation was read
      return o.heldBeforeKill() ? 'busy' : reopen(id, o)
    })
    await h.all()
    await h.queue.tick()
    expect(h.panes.value.map((p) => p.id)).toEqual(['a'])
    expect([h.queue.size, h.following.size]).toEqual([1, 0])
    await vi.waitFor(() => expect(h.seats.size).toBe(0))
    h.active.id = 'live'
    await h.queue.tick()
    expect(h.panes.value.map((p) => p.id)).toEqual(['a-new'])
  })
})
