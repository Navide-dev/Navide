// A new pane an agent asked for does not start on an API key the user has not
// let agents use. Every way to open a pane ends in spawnPane, so it is asked
// there; the callers only say when the user is the one asking. The functions
// are App.vue's own; that every caller says it is test_entries_to_an_api_key.py.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { parseSpawns } from '../../lib/agentMessaging'

const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function appFunction(name: string): string {
  const sync = source.indexOf(`function ${name}(`)
  const start = source.slice(sync - 6, sync) === 'async ' ? sync - 6 : sync
  return source.slice(start, source.indexOf('\n}\n', start) + 2)
}

/** What App.vue does with a pane the sidebar asks for, as far as spawnPane's
 *  answer. `byHand` is what ControlPane says: false for a command an agent ran. */
function sidebar(h: ReturnType<typeof harness>) {
  const sent = vi.fn()
  const deps: Record<string, unknown> = {
    spawnPane: (opts: Record<string, unknown>) => (sent(opts), h.spawnPane(opts)),
    withPaneDefaultKey: (p: Record<string, unknown>) => (p.agentKey === 'goose' ? { ...p, profileId: 'key' } : p),
    currentWorkspace: { value: '/w' }, normWs: (w: string) => w, resolveReadySpawnGroupId: () => '',
    runGroups: { value: [] }, activeTab: { value: '' }, runGroupsReady: { value: true }, FOLLOW_SWITCH_AGENT: 'claude',
    noteAccountPicked: vi.fn(), followSpawnOffFavorites: vi.fn(), sendQuiet: async () => null, applyProjectPayload: vi.fn(),
    panes: { value: [] }, settingsGet: () => null,
  }
  const code = ts.transpileModule(
    [appFunction('onManualSpawn'), `return ${/@spawn="([^"]*)"/.exec(source)![1]}`].join('\n'),
    { compilerOptions: { target: ts.ScriptTarget.ES2022 } },
  ).outputText
  const open = new Function(...Object.keys(deps), code)(...Object.values(deps)) as (p: unknown, byHand?: boolean) => Promise<string | null>
  return { sent, open: (agentKey: string, byHand?: boolean) => open({ agentKey, roleKey: '', stageId: '', workspacePath: '/w' }, byHand) }
}

function harness() {
  const key = { id: 'key', authKind: 'api-key', allowAgents: false }
  const starts = { claude: 'key', codex: 'login' } as Record<string, string>
  const active = {} as Record<string, string>
  const deps = {
    cliProfilesApi: {
      newPaneProfileId: (agent: string) => starts[agent] ?? null,
      defaultProfileId: (agent: string) => active[agent] ?? null,
      profilesForAgent: (agent: string) => (agent === 'claude' ? [key, { id: 'login' }] : [{ id: 'login' }]),
    },
    DEFAULT_SLOT_ID: '__default__', paneAgentSpec: () => ({}), recordDiagnostic: vi.fn(), pipelineLog: vi.fn(), parseSpawns,
    panes: { value: [{ id: 'parent', workspacePath: '/w' }] },
    evaluateTurnSpawns: (requests: { agent: string }[]) => requests.map((r) => ({ ok: true, ...r, agentKey: r.agent })),
    spawnGateContextFor: () => ({}), sendSpawnFeedback: vi.fn(),
    spawnRequestedPane: vi.fn(async (_p: unknown, _n: string, r: { name: string }) => ({ outcome: 'ok', name: r.name })),
    i18n: { global: { t: (k: string) => k } },
  }
  // spawnPane as far as its first look: what comes after is a pane being made.
  const spawn = appFunction('spawnPane')
  const made = spawn.slice(0, spawn.indexOf('  const id = crypto.randomUUID()')) + "  made = opts.profileId\n  return 'made'\n}"
  const code = ts.transpileModule(
    ['let made', appFunction('isAgentsNewPane'), appFunction('codexPinOffClosedKey'), appFunction('opensOnClosedKey'), made, appFunction('noteRunMovedBy'), appFunction('handleSpawnRequestsForTurn'),
      'let pipelineRunByAgent = false',
      'return { spawnPane, handleSpawnRequestsForTurn, noteRunMovedBy, byAgent: () => pipelineRunByAgent, spawnedOn: () => made }'].join('\n'),
    { compilerOptions: { target: ts.ScriptTarget.ES2022 } },
  ).outputText
  const app = new Function(...Object.keys(deps), code)(...Object.values(deps)) as {
    spawnPane: (opts: Record<string, unknown>) => Promise<string | null>
    handleSpawnRequestsForTurn: (id: string, name: string, text: string) => Promise<void>
    noteRunMovedBy: (args?: unknown) => void
    byAgent: () => boolean
    spawnedOn: () => string | undefined
  }
  return { ...app, deps, key, starts, active }
}

describe('a new pane and a key agents may not use', () => {
  it('is not opened for an agent, or for a caller that does not say who asked', async () => {
    const h = harness()
    expect(await h.spawnPane({ agentKey: 'claude', origin: 'mcp' })).toBeNull()
    expect(await h.spawnPane({ agentKey: 'claude', askedByUser: false, origin: 'pipeline', stageId: 's3', slotLabel: 'a' })).toBeNull()
    expect(h.deps.pipelineLog).toHaveBeenCalledTimes(1)
    expect(await h.spawnPane({ agentKey: 'codex', profileId: 'key' })).toBe('made') // no such codex account
    expect(await h.spawnPane({ agentKey: 'claude', profileId: 'login' })).toBe('made')
    expect(await h.spawnPane({ agentKey: 'codex' })).toBe('made')
    h.key.allowAgents = true
    expect(await h.spawnPane({ agentKey: 'claude' })).toBe('made')
  })

  it.each(['claude', 'goose'])('is not opened by an agent through the command of the sidebar, but is by the user (%s)', async (agent) => {
    const h = harness()
    h.starts.goose = 'key'
    h.deps.cliProfilesApi.profilesForAgent = () => [h.key, { id: 'login' }]
    const app = sidebar(h)
    expect(await app.open(agent, false)).toBeNull()
    expect(h.deps.recordDiagnostic.mock.calls).toEqual([[{ level: 'warn', code: 'spawn.key-closed',
      message: `not opened: a new ${agent} pane would run on an API key agents may not use` }]])
    expect(await app.open(agent, true)).toBe('made') // a button, the menu, the shortcut
    expect(await app.open(agent)).toBe('made') // an agent identity, a plain terminal
    h.key.allowAgents = true
    expect(await app.open(agent, false)).toBe('made')
    expect(app.sent.mock.calls.map(([opts]) => opts.userInitiated)).toEqual([false, true, true, false])
    // The same account as before: only who asked is said differently.
    expect(new Set(app.sent.mock.calls.map(([opts]) => opts.profileId)).size).toBe(1)
  })

  it('goes by the active account when a login is chosen for new panes', async () => {
    const h = harness()
    Object.assign(h.starts, { claude: 'login' })
    expect(await h.spawnPane({ agentKey: 'claude' })).toBe('made')
    h.active.claude = 'key'
    expect(await h.spawnPane({ agentKey: 'claude' })).toBeNull()
    expect(await h.spawnPane({ agentKey: 'claude', profileId: 'login' })).toBe('made')
  })

  it('puts a codex pane on the active account instead of a closed key for new panes', async () => {
    const h = harness()
    h.deps.cliProfilesApi.profilesForAgent = () => [h.key, { id: 'login' }]
    h.starts.codex = 'key'
    h.active.codex = 'login'
    expect(await h.spawnPane({ agentKey: 'codex' })).toBe('made')
    expect(h.spawnedOn()).toBe('login')
    // The user's own and one that comes back name nothing: the backend decides.
    for (const by of [{ userInitiated: true }, { askedByUser: true }, { reopenedFrom: '' }]) {
      expect(await h.spawnPane({ agentKey: 'codex', ...by })).toBe('made')
      expect(h.spawnedOn()).toBeUndefined()
    }
    h.key.allowAgents = true
    expect(await h.spawnPane({ agentKey: 'codex' })).toBe('made')
    expect(h.spawnedOn()).toBeUndefined()
    h.key.allowAgents = false
    h.active.codex = 'key'
    for (const start of ['key', 'login', '']) {
      h.starts.codex = start
      expect(await h.spawnPane({ agentKey: 'codex' })).toBeNull()
    }
    expect(await h.spawnPane({ agentKey: 'codex', profileId: 'key' })).toBeNull()
    expect(await h.spawnPane({ agentKey: 'codex', profileId: 'login' })).toBe('made') // cli_open_agent looked
  })

  it.each([
    ['the user pressed', { userInitiated: true }],
    ['the user started the run', { askedByUser: true, origin: 'pipeline' }],
    ['it is a sign-in', { isLogin: true }],
    ['it runs elsewhere', { sshRemote: {} }],
    ['it is a conversation taken up again', { isResume: true }],
    ['it takes the place of a pane', { replacePaneId: 'p' }],
    ['it comes back after a restart', { reopenedFrom: '' }],
  ])('opens as before when %s', async (_why, opts) => {
    expect(await harness().spawnPane({ agentKey: 'claude', ...opts })).toBe('made')
  })

  it('tells the agent whose reply asked for it, and opens the others it asked for', async () => {
    const h = harness()
    const block = (agent: string) => `---SPAWN-START---\nagent: ${agent}\nname: ${agent}-1\ntask: t\n---SPAWN-END---`
    await h.handleSpawnRequestsForTurn('parent', 'lead', `${block('claude')}\n${block('codex')}`)
    expect(h.deps.sendSpawnFeedback.mock.calls).toEqual([['lead', 'failed', 'pane.routing.reason.agents-not-allowed']])
    expect(h.deps.spawnRequestedPane.mock.calls.map((c) => c[2].name)).toEqual(['codex-1'])
  })

  it('goes by who sent a gate back, unless they thought better of it', async () => {
    const from = source.indexOf("registerCommand('ui.pipeline.gate_reject', ")
    const code = ts.transpileModule(
      [appFunction('noteRunMovedBy'), appFunction('onPipelineGateRejectFromPanel'), 'let pipelineRunByAgent = false; let run',
        source.slice(from, source.indexOf('\n})\n', from) + 3).replace("registerCommand('ui.pipeline.gate_reject', ", 'run = ('),
        `const panel = ${/@pipeline-gate-reject="([^"]*)"/.exec(source)![1]}`,
        'return { run, panel, byAgent: () => pipelineRunByAgent }'].join('\n'),
      { compilerOptions: { target: ts.ScriptTarget.ES2022 } },
    ).outputText
    const sent: boolean[] = []
    let goesAhead = true
    const deps: Record<string, unknown> = {
      pipelineDag: { awaitingGate: { value: { gateId: 'g' } }, rejectEndsRun: () => 'ends' }, pipeline: {},
      i18n: { global: { t: (key: string) => key } }, notifyRestore: { confirm: async () => goesAhead },
      onPipelineGateReject: async () => { sent.push(app.byAgent()); return true },
    }
    const app = new Function(...Object.keys(deps), code)(...Object.values(deps)) as {
      run: (args: unknown) => Promise<unknown>; panel: (id: string, comment: string) => void; byAgent: () => boolean
    }
    await app.run({ byAgent: true })
    await app.run({})
    await app.run({ byAgent: true, confirm: true })
    expect(sent).toEqual([true, false, true])
    goesAhead = false
    await app.run({ confirm: true })
    app.panel('g', '')
    await new Promise((done) => setTimeout(done))
    expect([sent.length, app.byAgent()]).toEqual([3, true])
    goesAhead = true
    app.panel('g', '')
    await new Promise((done) => setTimeout(done))
    expect([sent.at(-1), app.byAgent()]).toEqual([false, false])
  })

  it('goes by who moved the run on last', () => {
    const h = harness()
    h.noteRunMovedBy({ byAgent: true })
    expect(h.byAgent()).toBe(true)
    h.noteRunMovedBy()
    expect(h.byAgent()).toBe(false)
    const calls = source.match(/askedByUser: !pipelineRunByAgent,/g)
    expect(calls).toHaveLength(3)
    for (const press of ['pipeline-next', 'pipeline-resume', 'pipeline-gate-approve']) {
      expect(source).toMatch(new RegExp(`@${press}="[^"]*noteRunMovedBy\\(\\);`))
    }
  })
})
