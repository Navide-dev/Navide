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
  ['rebuildPaneViaResume', 'rebuildPaneClean', 'persistPaneOrder'].map(decl).join('\n'),
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } },
).outputText

function harness() {
  const panes = ref<any[]>(['a', 'old', 'c'].map((id) => ({
    id, realized: true, agentKey: 'claude', agentLabel: 'Claude', workspacePath: '/ws',
    pinnedSessionId: `sid-${id}`, sessionOnDisk: true, origin: 'manual',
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
    messaging: { handOverQueue: vi.fn(), unregisterPane: vi.fn() },
    revivalHolds: createRevivalHolds(),
    spawnOrHandBack,
    onKill: vi.fn(async () => {}),
    spawnPane: vi.fn(async (opts: { replacePaneId: string }) => {
      const idx = panes.value.findIndex((p) => p.id === opts.replacePaneId)
      panes.value.splice(idx, 1, { ...panes.value[idx], id: 'new', pinnedSessionId: 'sid-new' })
      return 'new'
    }),
    accountSpawnPin: (profileId: string) => profileId,
    followDirSignedIn: () => true,
    rekeyLineage: vi.fn(),
    setPaneMuted: vi.fn(),
    setPaneFavorite: vi.fn(),
    persistPaneFavorite: vi.fn(),
    persistPaneMuted: vi.fn(),
    sendSessionMarkerBootstrap: vi.fn(),
    recordSshPane: vi.fn(),
    currentWorkspace: ref('/ws'),
    normWs: (p: string) => p.replace(/\/+$/, ''),
    paneOrderSwaps: createOrderSwapTracker(),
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
  }
  scope.panesInView = computed(() => panes.value)
  const actions = new Function(
    ...Object.keys(scope),
    `${js}\nreturn { rebuildPaneViaResume, rebuildPaneClean, persistPaneOrder }`,
  )(...Object.values(scope)) as {
    rebuildPaneViaResume: (id: string, opts?: Record<string, unknown>) => Promise<string | undefined>
    rebuildPaneClean: (id: string) => Promise<void>
    persistPaneOrder: () => Promise<void>
  }
  // The user drags 'a' to the end while the rebuild is in flight.
  dragMidSwap = () => {
    const [a] = panes.value.splice(panes.value.findIndex((p) => p.id === 'a'), 1)
    panes.value.push(a)
    void actions.persistPaneOrder()
  }
  return { ...actions, panes, stored: () => stored }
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
