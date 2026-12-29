import { describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { acpOutputLogFile, createAcpHost, type AcpHostPane, type AcpPaneApi } from '../acpHost'

function setup(pane: AcpHostPane | undefined = { id: 'p1', agentKey: 'opencode', workspacePath: '/work' }) {
  const historyEntry: { outputLogFile?: string } = {}
  const deps = {
    runDir: vi.fn((): string | undefined => undefined),
    history: vi.fn((id: string) => (id === 'p1' ? historyEntry : undefined)),
    port: { send: vi.fn(), on: vi.fn(() => () => {}) },
    pane: vi.fn((id: string) => (pane && pane.id === id ? pane : undefined)),
    started: vi.fn(),
    stopLoop: vi.fn(),
    persistPaneStopped: vi.fn(),
    startInTurn: vi.fn(),
    inTurn: vi.fn((_id: string) => false),
  }
  const host = createAcpHost(deps as never)
  const api: AcpPaneApi = {
    spawn: vi.fn(async () => {}),
    kill: vi.fn(async () => {}),
    interrupt: vi.fn(async () => true),
    prompt: vi.fn(async () => 'sent' as const),
    status: 'running',
    displayStatus: 'idle',
    setStopped: vi.fn(),
  }
  return { host, deps, api, historyEntry }
}

describe('createAcpHost', () => {
  it('owns only panes that asked for ACP and may have it', () => {
    const { host } = setup()

    expect(host.owns('p1')).toBe(false)
    expect(host.claim('p1', { agentKey: 'opencode' })).toBe(false) // no display: the TUI
    expect(host.claim('p1', { display: 'tui', agentKey: 'opencode' })).toBe(false)
    expect(host.claim('p1', { display: 'acp', agentKey: 'terminal' })).toBe(false)
    expect(host.claim('p1', { display: 'acp', agentKey: 'opencode', isLogin: true })).toBe(false)
    expect(host.claim('p1', { display: 'acp', agentKey: 'opencode', loginProfileId: 'x' })).toBe(false)
    expect(host.owns('p1')).toBe(false)

    expect(host.claim('p1', { display: 'acp', agentKey: 'opencode' })).toBe(true)
    expect(host.owns('p1')).toBe(true)
  })

  it('a pane that goes back to its ACP session asks for it by its own id, also after its folder was allowed', async () => {
    const { host, deps, api } = setup()
    api.acpSessionId = 'acp-1'
    host.claim('p1', { display: 'acp', agentKey: 'opencode', workspacePath: '/work', acpSessionId: 'acp-1' })
    host.setRef('p1', api)
    expect(host.sessionOf('p1')).toBe('acp-1')
    expect(host.sessionOf('other')).toBe('')

    api.startHeld = { path: '/work', state: 'waiting' }
    await host.start('p1', { agentKey: 'opencode', workspacePath: '/work' })
    api.startHeld = null
    deps.inTurn.mockReturnValue(true)
    await host.start('p1', { agentKey: 'opencode', workspacePath: '/work' })
    expect(vi.mocked(api.spawn).mock.calls.map(([o]) => o.loadSessionId)).toEqual(['acp-1', 'acp-1'])
  })

  it('stops owning a pane once its record is gone', () => {
    let present = true
    const { host, deps } = setup()
    deps.pane.mockImplementation((id: string) => (present && id === 'p1' ? { id, agentKey: 'opencode' } : undefined))
    host.claim('p1', { display: 'acp', agentKey: 'opencode' })

    present = false
    expect(host.owns('p1')).toBe(false)
  })

  it('a start that waits for the user holds its messages, and starts again once the folder is allowed', async () => {
    const { host, deps, api } = setup()
    api.startHeld = { path: '/work', state: 'waiting' }
    api.declineHeldStart = vi.fn()
    host.claim('p1', { display: 'acp', agentKey: 'opencode' })
    host.setRef('p1', api)
    await host.start('p1', { agentKey: 'opencode', workspacePath: '/work', userInitiated: true, openedByHand: true })
    expect(api.spawn).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ userInitiated: true, openedByHand: true }))
    expect(host.holdKey('p1')).toBe('folder-ask')
    expect(deps.started).toHaveBeenCalledTimes(1)

    host.folderAnswered('/other', 'approved')
    expect(api.spawn).toHaveBeenCalledTimes(1)
    api.spawn = vi.fn(async () => { api.startHeld = null })
    host.folderAnswered('/work', 'approved')
    host.folderAnswered('/work', 'approved')
    await new Promise((r) => setTimeout(r, 0))
    expect(api.spawn).toHaveBeenCalledExactlyOnceWith(expect.not.objectContaining({ userInitiated: true }))
    expect(api.spawn).toHaveBeenCalledExactlyOnceWith(expect.not.objectContaining({ openedByHand: true }))
    expect(host.holdKey('p1')).toBeNull()

    api.spawn = vi.fn(async () => { api.startHeld = { path: '/new', state: 'waiting' } })
    await host.start('p1', { agentKey: 'opencode', workspacePath: '/new' })
    host.folderAnswered('/new', 'declined')
    expect(api.declineHeldStart).toHaveBeenCalledTimes(1)
    expect(api.spawn).toHaveBeenCalledTimes(1)
    expect(host.startDeclined('p1')).toBe(false)
    api.startHeld = { path: '/new', state: 'declined' }
    expect(host.startDeclined('p1')).toBe(true)
  })

  describe('Guard is switched off while the pane waits', () => {
    async function waiting() {
      const all = setup()
      const refused = vi.fn(async () => { all.api.startHeld = { path: '/work', state: 'waiting' } })
      all.api.spawn = refused
      all.api.declineHeldStart = vi.fn()
      all.host.claim('p1', { display: 'acp', agentKey: 'opencode' })
      all.host.setRef('p1', all.api)
      return { ...all, refused, start: () => all.host.start('p1', { agentKey: 'opencode', workspacePath: '/work', userInitiated: true }) }
    }

    it('it is named, and starts at its turn, once', async () => {
      const { host, api, start } = await waiting()
      await start()
      expect(host.guardOff()).toEqual(['p1'])
      api.spawn = vi.fn(async () => { api.startHeld = null })
      await host.startWaiting('p1')
      await host.startWaiting('p1')
      expect(api.spawn).toHaveBeenCalledExactlyOnceWith(expect.not.objectContaining({ userInitiated: true }))
      expect(host.holdKey('p1')).toBeNull()
    })

    it('a refused one is left alone', async () => {
      const { host, api, refused, start } = await waiting()
      await start()
      api.startHeld = { path: '/work', state: 'declined' }
      expect(host.guardOff()).toEqual([])
      await host.startWaiting('p1')
      expect(refused).toHaveBeenCalledTimes(1)
    })

    it('one refused just after that is tried once more only', async () => {
      const { host, deps, start } = await waiting()
      expect(host.guardOff()).toEqual([])
      await start()
      expect(deps.startInTurn.mock.calls).toEqual([[['p1']]])
      await host.startWaiting('p1')  // Guard is on again
      expect(deps.startInTurn).toHaveBeenCalledTimes(1)
      expect(host.holdKey('p1')).toBe('folder-ask')
    })

    it('a new connection does not start it before its turn', async () => {
      const { host, deps, refused, start } = await waiting()
      await start()
      deps.inTurn.mockReturnValue(true)
      host.folderAnswered(null, 'approved')
      expect(refused).toHaveBeenCalledTimes(1)
      deps.inTurn.mockReturnValue(false)
      host.folderAnswered(null, 'approved')
      expect(refused).toHaveBeenCalledTimes(2)
    })
  })

  it('starts the agent in the pane folder with its output log, records it, and reports whether it came up', async () => {
    const pane: AcpHostPane = { id: 'p1abcdefgh', agentKey: 'opencode', workspacePath: '/work' }
    const { host, deps, api } = setup(pane)
    const entry: { outputLogFile?: string } = {}
    deps.history.mockImplementation(() => entry)
    host.claim('p1abcdefgh', { display: 'acp', agentKey: 'opencode' })
    host.setRef('p1abcdefgh', api)

    expect(await host.start('p1abcdefgh', { workspacePath: '/work', agentKey: 'opencode' })).toBe('p1abcdefgh')
    const log = (api.spawn as ReturnType<typeof vi.fn>).mock.calls[0][0].outputLogFile as string
    expect(log).toMatch(/^\/work\/\.agent-team\/manual\/\d{8}\/opencode-p1abcdef\.log$/)
    expect(api.spawn).toHaveBeenCalledWith({ cwd: '/work', agentKey: 'opencode', outputLogFile: log })
    expect(pane.outputLogFile).toBe(log)
    expect(entry.outputLogFile).toBe(log)
    expect(deps.started).toHaveBeenCalledWith('p1abcdefgh', true)
  })

  it('writes a pipeline pane log into its run folder, and none for a sign-in pane', () => {
    const opts = { workspacePath: '/w', origin: 'pipeline', stageId: 2, agentKey: 'opencode' }
    expect(acpOutputLogFile('abcdefghij', {}, opts, 'runs/r1')).toBe('/w/.agent-team/runs/r1/stage-2-abcdefgh.log')
    expect(acpOutputLogFile('abcdefghij', {}, opts, undefined)).toBe('/w/.agent-team/stage-2-abcdefgh.log')
    expect(acpOutputLogFile('abcdefghij', { isLogin: true }, opts, undefined)).toBeUndefined()
  })

  it('uses the very rule App.vue uses for a terminal pane log (no drift)', () => {
    const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
    const host = readFileSync(resolve(process.cwd(), 'src/renderer/src/lib/acpHost.ts'), 'utf8')
    const templates = (src: string): string[] => (src.match(/`\$\{opts\.workspacePath\}\/\.agent-team\/[^`]*`/g) ?? [])
      .map((t) => t.replace('pipeline.runDir', 'runDir'))
    expect(templates(host)).toHaveLength(3)
    for (const t of templates(host)) expect(templates(app)).toContain(t)
    expect(app).toContain("const ymd = new Date().toISOString().slice(0, 10).replace(/-/g, '')")
    expect(host).toContain("const ymd = new Date().toISOString().slice(0, 10).replace(/-/g, '')")
  })

  it('forgets a pane once it unmounts with its record gone, not while it stays listed', () => {
    let present = true
    const { host, deps, api } = setup()
    deps.pane.mockImplementation((id: string) => (present && id === 'p1' ? { id, agentKey: 'opencode' } : undefined))
    host.claim('p1', { display: 'acp', agentKey: 'opencode' })
    host.setRef('p1', api)

    host.setRef('p1', null) // unmounted while still listed (e.g. off screen and remounted)
    expect(host.owns('p1')).toBe(true)
    present = false
    host.setRef('p1', null)
    present = true // a record with the same id would not be an ACP pane by accident
    expect(host.owns('p1')).toBe(false)
  })

  it('reports a failed start too', async () => {
    const { host, deps, api } = setup()
    host.setRef('p1', { ...api, status: 'error' })

    await host.start('p1', { agentKey: 'opencode' })
    expect(deps.started).toHaveBeenCalledWith('p1', false)
  })

  it('interrupts like a terminal pane: stops the loop unless kept, then marks the pane stopped', async () => {
    const { host, deps, api } = setup()
    host.setRef('p1', api)

    expect(await host.interrupt('p1')).toBe(true)
    expect(deps.stopLoop).toHaveBeenCalledWith('p1')
    expect(deps.persistPaneStopped).toHaveBeenCalledWith('p1', true)

    deps.stopLoop.mockClear()
    await host.interrupt('p1', { keepLoop: true })
    expect(deps.stopLoop).not.toHaveBeenCalled()
  })

  it('kills through the pane and never throws', async () => {
    const { host, api } = setup()
    host.setRef('p1', { ...api, kill: vi.fn(async () => { throw new Error('gone') }) })

    await expect(host.kill('p1', { force: true })).resolves.toBeUndefined()
    await expect(host.kill('nobody')).resolves.toBeUndefined()
  })

  it('answers the messaging gate from the pane state', () => {
    const { host, api } = setup()
    host.setRef('p1', api)

    expect(host.holdKey('p1')).toBeNull()
    host.setRef('p1', { ...api, displayStatus: 'running' })
    expect(host.holdKey('p1')).toBe('mid-turn')
    expect(host.holdKey('unknown')).toBe('starting')
  })

  it('delivers a message as a prompt: accepted, refused, unconfirmed, or back to the queue', async () => {
    const { host, api } = setup()
    const prompt = api.prompt as ReturnType<typeof vi.fn>
    host.setRef('p1', api)

    for (const [result, expected] of [
      ['sent', true], ['queued', true], ['unsent', false], ['unconfirmed', { unconfirmed: true }], ['', null],
    ] as const) {
      prompt.mockResolvedValueOnce(result)
      expect(await host.deliver('p1', 'envelope')).toEqual(expected)
    }
    expect(prompt).toHaveBeenCalledWith('envelope')
    expect(await host.deliver('gone', 'envelope')).toBeNull()
  })
})

describe('bringing ACP panes back after a restart', () => {
  function memoryStore(initial: unknown[] = []) {
    const data = new Map<string, string>([['navide.acpPanes', JSON.stringify(initial)]])
    return {
      getItem: (k: string) => data.get(k) ?? null,
      setItem: (k: string, v: string) => { data.set(k, v) },
      saved: () => JSON.parse(data.get('navide.acpPanes') ?? '[]'),
    }
  }

  function hostWith(store: ReturnType<typeof memoryStore>, live: Set<string>) {
    const panes = new Map<string, AcpHostPane>()
    const api: AcpPaneApi = {
      spawn: vi.fn(async () => {}),
      kill: vi.fn(async () => {}),
      interrupt: vi.fn(async () => true),
      prompt: vi.fn(async () => 'sent' as const),
      status: 'running',
      displayStatus: 'idle',
      setStopped: vi.fn(),
    }
    const host = createAcpHost({
      port: { send: vi.fn(), on: vi.fn(() => () => {}) },
      pane: (id: string) => panes.get(id) ?? (live.has(id) ? { id, agentKey: 'claude' } : undefined),
      started: vi.fn(), stopLoop: vi.fn(), persistPaneStopped: vi.fn(),
      runDir: () => undefined, history: () => undefined, store,
    } as never)
    // What spawnPane does for an ACP pane: a new id, claim, mount, start.
    const spawn = vi.fn(async (p: { agentKey: string; workspacePath: string }) => {
      const id = `new-${spawn.mock.calls.length}`
      panes.set(id, { id, agentKey: p.agentKey, workspacePath: p.workspacePath })
      host.claim(id, { display: 'acp', agentKey: p.agentKey, workspacePath: p.workspacePath })
      host.setRef(id, api)
      await host.start(id, { agentKey: p.agentKey, workspacePath: p.workspacePath })
      return id
    })
    return { host, api, spawn }
  }

  it('lists a started ACP pane and forgets it once closed', async () => {
    const store = memoryStore()
    const { host, spawn } = hostWith(store, new Set())
    const id = await spawn({ agentKey: 'claude', workspacePath: '/work' })
    expect(store.saved()).toEqual([{ paneId: id, agentKey: 'claude', workspacePath: '/work' }])

    await host.kill(id)
    expect(store.saved()).toEqual([])
  })

  it('reopens each saved pane of the workspace, asking for the session of the pane it replaces', async () => {
    const store = memoryStore([
      { paneId: 'old-a', agentKey: 'claude', workspacePath: '/work' },
      { paneId: 'old-b', agentKey: 'claude', workspacePath: '/elsewhere' },
    ])
    const { host, api, spawn } = hostWith(store, new Set())

    expect(host.hasSaved('/work')).toBe(true)
    await host.restore('/work', spawn)

    expect(spawn).toHaveBeenCalledTimes(1)
    expect(spawn).toHaveBeenCalledWith({ agentKey: 'claude', workspacePath: '/work', restored: true })  // no person opened it
    expect(api.spawn).toHaveBeenCalledWith(expect.objectContaining({ cwd: '/work', agentKey: 'claude', resumeFromPane: 'old-a' }))
    expect(store.saved()).toEqual([
      { paneId: 'old-b', agentKey: 'claude', workspacePath: '/elsewhere' },
      { paneId: 'new-1', agentKey: 'claude', workspacePath: '/work' },
    ])
    // Restoring again finds nothing new: the pane is open.
    expect(host.hasSaved('/work')).toBe(false)
  })

  it('leaves a pane that is still open alone, and a pane opened from the menu asks for nothing', async () => {
    const store = memoryStore([{ paneId: 'open-1', agentKey: 'claude', workspacePath: '/work' }])
    const { host, api, spawn } = hostWith(store, new Set(['open-1']))

    expect(host.hasSaved('/work')).toBe(false)
    await host.restore('/work', spawn)
    expect(spawn).not.toHaveBeenCalled()

    await spawn({ agentKey: 'claude', workspacePath: '/work' })
    expect(api.spawn).toHaveBeenCalledWith(expect.not.objectContaining({ resumeFromPane: expect.anything() }))
  })

  it('drops a saved pane that could not be brought back, and keeps going', async () => {
    const store = memoryStore([
      { paneId: 'old-a', agentKey: 'claude', workspacePath: '/work' },
      { paneId: 'old-b', agentKey: 'claude', workspacePath: '/work' },
    ])
    const { host, spawn } = hostWith(store, new Set())
    const failing = vi.fn(async (p: { agentKey: string; workspacePath: string }) => {
      if (failing.mock.calls.length === 1) throw new Error('no window')
      return spawn(p)
    })

    await host.restore('/work', failing)

    expect(failing).toHaveBeenCalledTimes(2)
    expect(store.saved().map((p: { paneId: string }) => p.paneId)).toEqual(['new-1'])
  })
})

describe('an ACP pane\'s badge word', () => {
  it('is the pane\'s own once mounted, and starting before', () => {
    const { host, api } = setup()
    host.claim('p1', { display: 'acp', agentKey: 'opencode' })
    expect(host.displayStatus('p1')).toBe('starting')

    host.setRef('p1', api)
    expect(host.displayStatus('p1')).toBe('idle')
    host.setRef('p1', { ...api, displayStatus: 'running' })
    expect(host.displayStatus('p1')).toBe('running')
  })
})
