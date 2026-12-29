// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { computed, ref } from 'vue'
import { loginPaneRestartable } from '../../lib/loginPaneLifecycle'
import { createRevivalHolds, spawnOrHandBack } from '../../lib/paneRevival'
import { createOrderSwapTracker } from '../../lib/paneReorderScope'
import { accountSpawnPin } from '../../lib/accountFollowPanes'

// A rebuild swaps a pane's runtime id: spawnPane puts the replacement in the
// old pane's slot, then manual_pane.spawn re-keys the stored record. A drag in
// between writes the order with the new id while the record still holds the
// old one; set_pane_order drops ids it does not know and files unlisted panes
// last, so the rebuilt pane lands at the end of the stored order and comes
// back there after a reload. Same shape as the resume swap (plan_dfc9d6, b).
// Runs the real rebuild and persistPaneOrder against a fake backend that
// keeps those two store rules.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const decl = (name: string): string => {
  const node = ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === name)
  if (!node) throw new Error(`Missing App function: ${name}`)
  return node.getText(ast)
}
const js = ts.transpileModule(
  ['rebuildPaneViaResume', 'rebuildPaneClean', 'recordSshPane', 'persistPaneOrder'].map(decl).join('\n'),
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } },
).outputText

/** `old`: what the rebuilt pane has beyond the others; `io`: the App calls a
 *  test answers itself. */
function harness(old: Record<string, unknown> = {}, io: Record<string, unknown> = {}) {
  const panes = ref<any[]>(['a', 'old', 'c'].map((id) => ({
    id, realized: true, agentKey: 'claude', agentLabel: 'Claude', workspacePath: '/ws',
    pinnedSessionId: `sid-${id}`, sessionOnDisk: true, origin: 'manual', profileId: `account-${id}`,
    ...(id === 'old' ? old : {}),
  })))
  // The workspace record, in stored order.
  let stored = ['a', 'old', 'c']
  // A drag that lands after the id swap and before the record is re-keyed.
  let dragMidSwap: (() => void) | null = null
  const scope: Record<string, unknown> = {
    panes,
    paneRefs: {},
    acp: { owns: () => false },
    loginPaneRestartable,
    paneCliEnded: () => false, paneStays: () => true, terminalTwins: () => [], joinedToTwin: () => false,
    paneBusyForRebuild: () => false,
    notifyRestore: { toast: vi.fn(), confirm: vi.fn() },
    i18n: { global: { t: (key: string) => key } },
    paneResumeSessionId: (p: any) => p.pinnedSessionId ?? '',
    acquirePaneRebuildLock: () => () => {},
    rebuildingPanes: new Set<string>(),
    cancelStalePendingCreate: async () => {},
    pipelineLog: vi.fn(),
    canResumeSession: vi.fn(async () => true),
    agentSpecs: [],
    skipFlagFor: () => '',
    buildResumeCommand: (_agent: string, sid: string) => `claude --resume ${sid}`,
    stagesApi: { stages: ref([]) },
    isPaneMuted: () => false,
    isPaneFavorite: () => false,
    accountFollow: { has: () => false, remove: vi.fn(), add: vi.fn() },
    messagingHoldKey: () => null,
    messaging: {
      handOverQueue: vi.fn(),
      unregisterPane: vi.fn(),
      parkWhileEnding: (_id: string, _hold: string, end: () => Promise<void>) => end(),
    },
    revivalHolds: createRevivalHolds(),
    openSwitches: { has: () => false, get: () => undefined }, // no CLI switch under way
    spawnOrHandBack,
    onKill: vi.fn(async () => {}),
    spawnPane: vi.fn(async (opts: { replacePaneId: string }) => {
      const idx = panes.value.findIndex((p) => p.id === opts.replacePaneId)
      panes.value.splice(idx, 1, { ...panes.value[idx], id: 'new', pinnedSessionId: 'sid-new', profileId: 'account-new' })
      return 'new'
    }),
    accountSpawnPin: (profileId: string) => profileId,
    followDirSignedIn: () => true,
    FOLLOW_SWITCH_AGENT: 'claude',
    cliProfilesApi: { findProfile: (id: string) => ({ id, authKind: id === 'key' ? 'api-key' : undefined }) },
    rekeyLineage: vi.fn(),
    tellReopenedOnKey: vi.fn(),
    setPaneMuted: vi.fn(),
    setPaneFavorite: vi.fn(),
    persistPaneFavorite: vi.fn(),
    persistPaneMuted: vi.fn(),
    sendSessionMarkerBootstrap: vi.fn(),
    currentWorkspace: ref('/ws'),
    normWs: (p: string) => p.replace(/\/+$/, ''),
    paneOrderSwaps: createOrderSwapTracker(),
    offerNewerAfterReopen: vi.fn(),
    sendQuiet: vi.fn(async (method: string, params: any) => {
      if (method === 'project.set_pane_order') {
        // projects.py set_pane_order: unknown ids ignored, unlisted appended.
        const rank = new Map<string, number>(params.pane_ids.map((id: string, i: number) => [id, i]))
        const listed = stored.filter((id) => rank.has(id)).sort((x, y) => rank.get(x)! - rank.get(y)!)
        stored = [...listed, ...stored.filter((id) => !rank.has(id))]
      } else if (method === 'manual_pane.spawn') {
        const drag = dragMidSwap
        dragMidSwap = null
        drag?.()
        // Re-keys the record in place (previous_pane_id → pane_id).
        stored = stored.map((id) => (id === params.previous_pane_id ? params.pane_id : id))
      }
      return null
    }),
    ...io,
  }
  scope.panesInView = computed(() => panes.value)
  const actions = new Function(
    ...Object.keys(scope),
    `${js}\nreturn { rebuildPaneViaResume, rebuildPaneClean, persistPaneOrder }`,
  )(...Object.values(scope)) as {
    rebuildPaneViaResume: (id: string, opts?: Record<string, unknown>) => Promise<string | undefined>
    rebuildPaneClean: (id: string, command?: string, agentKey?: string, opts?: { byUser?: boolean }) => Promise<boolean>
    persistPaneOrder: () => Promise<void>
  }
  // The user drags 'a' to the end while the rebuild is in flight.
  dragMidSwap = () => {
    const [a] = panes.value.splice(panes.value.findIndex((p) => p.id === 'a'), 1)
    panes.value.push(a)
    void actions.persistPaneOrder()
  }
  return { ...actions, panes, scope, stored: () => stored }
}

const screen = (panes: { value: { id: string }[] }): string[] => panes.value.map((p) => p.id)

describe('a drag during a pane rebuild keeps its order', () => {
  it('rebuild via resume: the stored order matches the screen once the rebuild lands', async () => {
    const h = harness()
    await h.rebuildPaneViaResume('old')
    await Promise.resolve()
    expect(screen(h.panes)).toEqual(['new', 'c', 'a'])
    expect(h.stored()).toEqual(['new', 'c', 'a'])
  })

  it('clean rebuild: the stored order matches the screen once the rebuild lands', async () => {
    const h = harness()
    await h.rebuildPaneClean('old')
    await Promise.resolve()
    expect(screen(h.panes)).toEqual(['new', 'c', 'a'])
    expect(h.stored()).toEqual(['new', 'c', 'a'])
  })
})

describe('a clean rebuild is finished once the new pane is open', () => {
  /** What every way into it has to leave behind. */
  function expectFinished(h: ReturnType<typeof harness>, record: Record<string, unknown>): void {
    const { scope } = h
    expect(screen(h.panes)).toContain('new')
    expect(screen(h.panes)).not.toContain('old')
    // The account is the one the old pane ran on, not the replacement's.
    expect(scope.tellReopenedOnKey).toHaveBeenCalledWith('new', 'account-old')
    expect(scope.rekeyLineage).toHaveBeenCalledWith('old', 'new')
    // One record, taking the place of the old pane's.
    const written = vi.mocked(scope.sendQuiet as any).mock.calls.filter(([method]: any[]) => method === 'manual_pane.spawn')
    expect(written).toHaveLength(1)
    expect(written[0][1]).toMatchObject({ workspace_path: '/ws', pane_id: 'new', previous_pane_id: 'old', ...record })
    expect(h.stored()).toContain('new')
    expect(h.stored()).not.toContain('old')
    // Mute and favorite leave the old id and go to the new one, on disk only
    // after the record carries it.
    for (const [set, persist] of [['setPaneMuted', 'persistPaneMuted'], ['setPaneFavorite', 'persistPaneFavorite']]) {
      expect(scope[set], set).toHaveBeenCalledWith('old', false)
      expect(scope[set], set).toHaveBeenCalledWith('new', true)
      expect(scope[persist], persist).toHaveBeenCalledWith('new', true)
      expect(vi.mocked(scope[persist] as any).mock.invocationCallOrder[0], persist)
        .toBeGreaterThan(vi.mocked(scope.sendQuiet as any).mock.invocationCallOrder[0])
    }
    expect((scope.rebuildingPanes as Set<string>).size).toBe(0)
  }
  const marked = { isPaneMuted: (id: string) => id === 'old', isPaneFavorite: (id: string) => id === 'old' }

  it('from the pane menu', async () => {
    const h = harness({}, marked)
    expect(await h.rebuildPaneClean('old')).toBe(true)
    expectFinished(h, { agent: 'claude', session_id: 'sid-new' })
  })

  it.each([
    ['stays on its account', {}, false, 'account-old'],
    ['names no account while it follows', {}, true, undefined],
    ['names none on another host', { sshRemote: { host: 'box' } }, false, undefined],
    ['names none in a container', { remote: { containerId: 'c1' } }, false, undefined],
    ['names none when it runs on an API key', { profileId: 'key' }, false, undefined],
    ['names none in a sign-in pane', { isLogin: true }, false, undefined],
    ['is as before for another CLI', { agentKey: 'codex' }, false, undefined],
  ])('%s', async (_name, old, following, profileId) => {
    let follows = following
    const h = harness(old, {
      accountSpawnPin,
      accountFollow: { has: () => follows, remove: vi.fn(), add: vi.fn() },
      onKill: vi.fn(async () => { follows = false }),
    })
    expect(await h.rebuildPaneClean('old')).toBe(true)
    expect(vi.mocked(h.scope.spawnPane as any).mock.calls[0][0].profileId).toBe(profileId)
  })

  it('from an SSH pane that reconnects', async () => {
    const h = harness({ sshRemote: { host: 'box', user: 'me' } }, marked)
    expect(await h.rebuildPaneViaResume('old')).toBeUndefined()
    expectFinished(h, { session_id: '', remote: { kind: 'ssh', host: 'box', user: 'me' } })
    expect(h.scope.spawnPane).toHaveBeenCalledWith(
      expect.objectContaining({ sshRemote: { host: 'box', user: 'me' }, sshResume: true }),
    )
  })

  it('from a pane in a container that reconnects', async () => {
    const h = harness({ remote: { containerId: 'c1' } }, marked)
    expect(await h.rebuildPaneViaResume('old')).toBeUndefined()
    expectFinished(h, { agent: 'claude' })
  })

  // What opens in its place is an ordinary pane, but no new one: whoever asked,
  // it must not start on the API key chosen for those.
  it('from an ended sign-in pane, saying it is reopened whoever asked', async () => {
    const ended = { ...marked, paneRefs: { old: { status: 'exited' } } }
    const from = (h: ReturnType<typeof harness>) => vi.mocked(h.scope.spawnPane as any).mock.calls[0][0].reopenedFrom
    const agent = harness({ isLogin: true, profileId: 'acct-a' }, ended)
    await agent.rebuildPaneViaResume('old')
    expect(from(agent)).toBe('acct-a')
    const user = harness({ isLogin: true, profileId: 'acct-a' }, ended)
    await user.rebuildPaneViaResume('old', { byUser: true })
    expect(from(user)).toBe('acct-a')
    const clean = harness({ profileId: 'acct-a' }, marked)
    await clean.rebuildPaneClean('old', '', '', { byUser: true })
    expect(from(clean)).toBe('acct-a')
    const unsaid = harness({ profileId: 'acct-a' }, marked)
    await unsaid.rebuildPaneClean('old')
    expect(from(unsaid)).toBe('acct-a')
  })

  it('from a sign-in pane whose CLI has ended', async () => {
    const h = harness({ isLogin: true }, { ...marked, paneRefs: { old: { status: 'exited' } } })
    expect(await h.rebuildPaneViaResume('old')).toBeUndefined()
    expectFinished(h, { agent: 'claude' })
  })
})
