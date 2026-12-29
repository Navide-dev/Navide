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
function harness({ held = false, stoppedOnMenu = false } = {}) {
  const queueOpeningTask = vi.fn(() => true)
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
    queueOpeningTask, MENU_KEEPS_OUT: 'a menu only the user answers is on its screen',
    injectStandaloneTask: vi.fn(async (_id: string, _task: string, _label: string, _deps: unknown, opts: { evidence: { heldByPrompt?: boolean; limitMenu?: boolean } }) => {
      opts.evidence.heldByPrompt = held
      if (stoppedOnMenu) opts.evidence.limitMenu = true
      return !held && !stoppedOnMenu
    }), kickoffRequestedPane: vi.fn(async () => true),
    heldStarts: { queueTask: () => false }, startDeclined: () => false,
    runGroups: { value: [{ id: 'rg-active' }, { id: 'rg-parent' }] },
    runGroupsByWorkspace: { value: {} },
    currentWorkspace: { value: '/alpha' }, workspaceOrder: { value: ['/alpha'] },
    activeTab: { value: 'rg-active' }, runGroupsReady: { value: true },
    normWs: (path: string) => path.replace(/\/+$/, ''), resolveReadySpawnGroupId,
    mcpSpawnCommandOverride: (req: { sessionId?: string }) => req.sessionId ? `claude --resume ${req.sessionId}` : '',
    standaloneTaskDeps: () => ({}), standaloneKickoffVerdict, createKickoffReporter,
    evaluateSpawnRequest: (req: Record<string, unknown>) => ({ ok: true, ...req, agentKey: req.agent }),
    spawnGateContextFor: () => ({}), standaloneSpawnGateContext: () => ({}),
    spawnResumeHolder: () => null, resumePaneInPlace: vi.fn(), findNewerSessions: vi.fn(async () => {}),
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
  const verdicts = () => backend.send.mock.calls.filter(([kind]) => kind === 'agent_spawn.kickoff').map(([, payload]) => payload)
  return { open, verdicts, spawnPane, record, panes, toast: notifyRestore.toast, queueOpeningTask }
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

  it.each([[true, 1], [false, 0]])('a standalone task its launch prompt kept out (%s) waits in the queue', async (held, times) => {
    const h = harness({ held })
    await h.open({ requester_pane_id: '', target_workspace: '/alpha' })
    await new Promise((done) => setTimeout(done, 0))
    expect(h.queueOpeningTask.mock.calls).toEqual(Array(times).fill(['child', 'review']))
    if (held) expect(h.verdicts()).toEqual([expect.objectContaining({ pane_id: 'child', kickoff: 'blocked-by-prompt' })])
  })

  it.each([[undefined, 1], [false, 0]])('so does one a menu came up over, and its sender hears that it goes in by itself (submit: %s)', async (submit, times) => {
    const h = harness({ stoppedOnMenu: true })
    await h.open({ requester_pane_id: '', target_workspace: '/alpha', ...(submit === false ? { submit } : {}) })
    await new Promise((done) => setTimeout(done, 0))
    expect(h.queueOpeningTask.mock.calls).toEqual(Array(times).fill(['child', 'review']))
    if (times) expect(h.verdicts()).toEqual([expect.objectContaining({ kickoff: 'blocked-by-prompt', reason: 'a menu only the user answers is on its screen' })])
  })

  it('a new pane an agent opens is a new pane: it gets the account chosen for those', async () => {
    const child = harness()
    await child.open()
    expect(child.spawnPane.mock.calls[0][0].reopenedFrom).toBeUndefined()
    const alone = harness()
    await alone.open({ requester_pane_id: '', target_workspace: '/alpha' })
    expect(alone.spawnPane.mock.calls[0][0].reopenedFrom).toBeUndefined()
  })

  it('an old conversation an agent opens is no new pane', async () => {
    const child = harness()
    await child.open({ session_id: 'session-1' })
    expect(child.spawnPane.mock.calls[0][0].reopenedFrom).toBe('')
    const alone = harness()
    await alone.open({ requester_pane_id: '', target_workspace: '/alpha', session_id: 'session-1' })
    expect(alone.spawnPane.mock.calls[0][0].reopenedFrom).toBe('')
  })

  it('saves routing with the pane record, so the badge survives a restore', async () => {
    const h = harness()
    await h.open({ routing: backupPick })
    expect(h.record()).toEqual(expect.objectContaining({ routing: backupPick }))
  })

  it('saves routing with a standalone pane record too', async () => {
    const h = harness()
    await h.open({ requester_pane_id: '', target_workspace: '/alpha', routing: firstPick })
    expect(h.record()).toEqual(expect.objectContaining({ routing: firstPick }))
  })

  it('leaves routing out of a record the category did not pick', async () => {
    const h = harness()
    await h.open()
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

// After a window reload the pane comes back from its saved record: first as a
// placeholder, then realized through spawnRestoredPane. Both carry routing.
describe('restored pane routing', () => {
  function restoredSpawn(saved: Record<string, unknown>) {
    const spawnPane = vi.fn(async (_opts: Record<string, unknown>) => null)
    const deps = {
      spawnPane, isLocalWorkspace: () => true,
      autoNameSourceOf: () => undefined, persistedMessagingName: () => undefined,
      savedRemoteTarget: () => undefined, savedSshTarget: () => undefined,
    }
    const javascript = ts.transpileModule(`${appFunction('spawnRestoredPane')}\nreturn spawnRestoredPane`, {
      compilerOptions: { target: ts.ScriptTarget.ES2022 },
    }).outputText
    const fn = new Function(...Object.keys(deps), javascript)(...Object.values(deps))
    return { spawnPane, run: () => fn({ saved: { pane_id: 'old', agent: 'claude', role: '', origin: 'mcp', ...saved }, workspacePath: '/alpha' }) }
  }

  it('realizes a saved record with routing into a pane with routing', async () => {
    const r = restoredSpawn({ routing: backupPick })
    await r.run()
    expect(r.spawnPane).toHaveBeenCalledWith(expect.objectContaining({ routing: backupPick }))
  })

  it('realizes a record without routing (null from the backend) into a pane without it', async () => {
    const r = restoredSpawn({ routing: null })
    await r.run()
    expect(r.spawnPane.mock.calls[0][0].routing).toBeUndefined()
  })

  // 12-25: a pane that ran on a subscription came back on the API key the user
  // chose for new panes after the app was restarted.
  it.each([
    ['its account', { profile_id: 'acct-a' }, 'acct-a'],
    ['that none was recorded', {}, ''],
  ])('a restored pane says it is reopened, with %s', async (_what, saved, from) => {
    const r = restoredSpawn(saved)
    await r.run()
    expect(r.spawnPane.mock.calls[0][0].reopenedFrom).toBe(from)
  })

  it('puts routing on the restore placeholder and shows it in the placeholder header', () => {
    const start = source.indexOf('const placeholder: ActivePane = {')
    expect(source.slice(start, source.indexOf('\n      }\n', start))).toContain('routing: saved.routing || undefined,')
    const header = source.indexOf('<RestoredPanePlaceholder\n')
    expect(source.slice(header, source.indexOf('/>', header))).toContain(':routing="p.routing"')
  })

  it('keeps routing in the record a reclaimed pane is realized from', () => {
    expect(appFunction('projectPaneFromActive')).toContain('routing: pane.routing,')
  })
})
