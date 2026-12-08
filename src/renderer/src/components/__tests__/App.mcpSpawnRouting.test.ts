import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { resolveReadySpawnGroupId } from '../../lib/runGroups'
import { standaloneKickoffVerdict } from '../../lib/standalonePaneTask'
import { createKickoffReporter } from '../../lib/spawnKickoff'
import { notePaneRecordWrite } from '../../lib/restoreDiagnostics'
import { cliDisplayName, routingBackupToast } from '../../lib/taskRouting'

// cli_open_agent(category=...): the backend adds `routing` to
// agent_spawn.request. The window keeps it on the pane (its header badge reads
// it) and, when a backup pick was used, says so once in a toast. Without the
// key the spawn is exactly what it was before.

const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function appFunction(name: string): string {
  const sync = source.indexOf(`function ${name}(`)
  const start = source.slice(sync - 6, sync) === 'async ' ? sync - 6 : sync
  return source.slice(start, source.indexOf('\n}\n', start) + 2)
}

// The real event adapter, spawn orchestration and persistence payloads; only
// the PTY, messaging and task injection are replaced (as App.mcpSpawnGroup does).
function harness() {
  const names = ['runGroupsOf', 'resumableGroupId', 'assertRequestedSpawnGroup', 'isLocalWorkspace',
    'createRequestedPane', 'createStandaloneRequestedPane', 'handleMcpSpawnRequest']
  const functions = names.map(appFunction).join('\n')
  const eventStart = source.indexOf("backend.on('agent_spawn.request'")
  const eventHandler = source.slice(eventStart, source.indexOf('\n})\n', eventStart) + 3)
  const parent = { id: 'parent', workspacePath: '/alpha', runGroupId: 'rg-parent', messagingName: 'lead' }
  const panes: { value: Record<string, unknown>[] } = { value: [parent] }
  const callbacks = new Map<string, (event: Record<string, unknown>) => void>()
  const backend = {
    on: (name: string, callback: (event: Record<string, unknown>) => void) => callbacks.set(name, callback),
    send: vi.fn(async (_kind: string, _payload: Record<string, unknown>) => ({})),
  }
  const spawnPane = vi.fn(async (opts: Record<string, unknown>) => {
    panes.value.push({ id: 'child', messagingName: 'worker', ...opts })
    return 'child'
  })
  const sendQuiet = vi.fn(async (_kind: string, _payload: Record<string, unknown>) => ({}))
  const notifyRestore = { toast: vi.fn() }
  const deps = {
    panes, backend, spawnPane, sendQuiet,
    injectStandaloneTask: vi.fn(async () => true), kickoffRequestedPane: vi.fn(async () => true),
    runGroups: { value: [{ id: 'rg-active' }, { id: 'rg-parent' }] },
    runGroupsByWorkspace: { value: {} },
    currentWorkspace: { value: '/alpha' }, workspaceOrder: { value: ['/alpha'] },
    activeTab: { value: 'rg-active' }, runGroupsReady: { value: true },
    normWs: (path: string) => path.replace(/\/+$/, ''), resolveReadySpawnGroupId,
    mcpSpawnCommandOverride: () => '',
    standaloneTaskDeps: () => ({}), standaloneKickoffVerdict, createKickoffReporter,
    evaluateSpawnRequest: (req: Record<string, unknown>) => ({ ok: true, ...req, agentKey: req.agent }),
    spawnGateContextFor: () => ({}), standaloneSpawnGateContext: () => ({}),
    recordDiagnostic: vi.fn(), terminalPlacementNote: () => null, notePaneRecordWrite, notifyRestore, routingBackupToast,
    i18n: { global: { t: (key: string, params?: Record<string, unknown>) => `${key}${params ? JSON.stringify(params) : ''}` } }, sendSpawnFeedback: vi.fn(),
    seenSpawnRequestIds: new Set(), SEEN_SPAWN_REQUEST_IDS_CAP: 200,
  }
  const javascript = ts.transpileModule(`${functions}\n${eventHandler}`, {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText
  new Function(...Object.keys(deps), javascript)(...Object.values(deps))
  async function open(extra: Record<string, unknown> = {}) {
    callbacks.get('agent_spawn.request')!({
      request_id: 'request-1', requester_pane_id: 'parent', agent_key: 'claude',
      name: 'worker', task: 'review', ...extra,
    })
    await vi.waitFor(() => expect(backend.send).toHaveBeenCalledWith(
      'agent_spawn.result', expect.objectContaining({ request_id: 'request-1' }),
    ))
  }
  const record = () => sendQuiet.mock.calls.find(([kind]) => kind === 'manual_pane.spawn')?.[1] as
    Record<string, unknown>
  return { open, spawnPane, record, panes, toast: notifyRestore.toast }
}

const skip = (agent: string, reason: string, rank: number) =>
  ({ rank, agent, model: '', effort: '', account: '', reason })
const firstPick = { category: 'review', layer: 'global', rank: 1, skipped: [], overridden: [], agent: 'claude' }
const backupPick = {
  category: 'review', layer: 'project', rank: 2, overridden: [], agent: 'claude',
  skipped: [skip('codex', 'no-quota', 1)],
}

describe('MCP spawn task routing', () => {
  it('hands routing to spawnPane and onto the pane', async () => {
    const h = harness()
    await h.open({ routing: firstPick })
    expect(h.spawnPane).toHaveBeenCalledWith(expect.objectContaining({ routing: firstPick }))
    expect(h.panes.value.find((p) => p.id === 'child')).toEqual(expect.objectContaining({ routing: firstPick }))
  })

  it('is copied onto the pane spawnPane builds', () => {
    const start = source.indexOf('const pane: ActivePane = {', source.indexOf('async function spawnPane('))
    expect(source.slice(start, source.indexOf('\n  }\n', start))).toContain('routing: opts.routing,')
  })

  it('does the same for a standalone spawn', async () => {
    const h = harness()
    await h.open({ requester_pane_id: '', target_workspace: '/alpha', routing: firstPick })
    expect(h.spawnPane).toHaveBeenCalledWith(expect.objectContaining({ routing: firstPick, workspacePath: '/alpha' }))
  })

  it('keeps routing out of the saved pane record', async () => {
    const h = harness()
    await h.open({ routing: backupPick })
    expect(h.record()).not.toHaveProperty('routing')
  })

  it('spawns exactly as before without routing, and says nothing extra', async () => {
    const h = harness()
    await h.open()
    expect(h.spawnPane.mock.calls[0][0]).not.toHaveProperty('routing')
    expect(h.toast).toHaveBeenCalledTimes(1)
    expect(h.toast.mock.calls[0][0]).toMatch(/^msg\.spawn-toast/)
  })

  it('does not toast a first pick', async () => {
    const h = harness()
    await h.open({ routing: firstPick })
    expect(h.toast.mock.calls.filter(([text]) => String(text).startsWith('pane.routing'))).toEqual([])
  })

  it('toasts once when a backup pick was used, naming the pane, the CLI and what was passed over', async () => {
    const h = harness()
    await h.open({ routing: backupPick })
    const notes = h.toast.mock.calls.filter(([text]) => String(text).startsWith('pane.routing.backup-toast'))
    expect(notes).toHaveLength(1)
    const [text, opts] = notes[0]
    expect(opts).toEqual({ type: 'info' })
    const params = JSON.parse(String(text).slice('pane.routing.backup-toast'.length))
    expect(params).toEqual({
      pane: 'worker', category: 'review', cli: cliDisplayName('claude'), skipped: cliDisplayName('codex'),
    })
  })

  it('toasts a backup pick on a standalone spawn too', async () => {
    const h = harness()
    await h.open({ requester_pane_id: '', target_workspace: '/alpha', routing: backupPick })
    expect(h.toast.mock.calls.filter(([text]) => String(text).startsWith('pane.routing.backup-toast'))).toHaveLength(1)
  })
})
