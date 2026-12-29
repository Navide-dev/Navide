// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { resolveReadySpawnGroupId } from '../../lib/runGroups'
import { standaloneKickoffVerdict } from '../../lib/standalonePaneTask'
import { createKickoffReporter } from '../../lib/spawnKickoff'
import { notePaneRecordWrite } from '../../lib/restoreDiagnostics'

// App.vue cannot be mounted here, so this guards the wiring of G3's resume in
// place: cli_open_agent(session_id) onto a conversation an ended pane held
// brings that pane back instead of opening a "-續" beside it. The choice of
// pane is unit tested in lib/__tests__/resumeInPlace.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(startMarker: string, endMarker: string): string {
  const start = appSource.indexOf(startMarker)
  expect(start, `${startMarker} should exist`).toBeGreaterThan(-1)
  const end = appSource.indexOf(endMarker, start + startMarker.length)
  expect(end, `${endMarker} should exist after ${startMarker}`).toBeGreaterThan(-1)
  return appSource.slice(start, end)
}

describe('resume in place', () => {
  it('cli_open_agent resumes the holder in place, under its own name', () => {
    const fn = block('async function handleMcpSpawnRequest(', '\n}\n')
    expect(fn).toContain('const resumeHolder = cross ? null : spawnResumeHolder(')
    expect(block('function spawnResumeHolder(', '\n}\n')).toContain('return findResumeHolder(')
    expect(fn).toContain('name: resumeHolder ? resumeHolder.name : ev.name')
    expect(fn).toContain("resumePaneInPlace(resumeHolder.id, { sessionId: spawnReq.sessionId, reason: 'cli_open_agent session_id', byAgent: true })")
    // The holder keeps its name: the gate must not call it taken.
    expect(fn).toContain('name !== resumeHolder.name && gateContext.isNameTaken(name)')
  })

  it('goes through the replace path, which carries queue, binding, aliases and jobs', () => {
    const fn = block('async function resumePaneInPlace(', '\n}\n')
    expect(fn).toContain('realizeRestoredPaneSettled(paneId, !!opts.sessionId)')
    expect(fn).toContain('rebuildPaneViaResume(paneId, {')
    // Never on its own say-so: a hand-off across conversations is the caller's to declare.
    expect(fn).not.toContain('succession: true')
  })

  it('a rebuild onto another conversation says so to the backend, so jobs follow', () => {
    const fn = block('async function rebuildPaneViaResume(', '\n}\n')
    expect(fn).toContain('let sessionId = (opts?.sessionId !== own && opts?.sessionId) || paneResumeSessionId(pane)')
    expect(fn).toContain('...(opts?.succession ? { succession: true } : {})')
    expect(fn).toContain('replacePaneId: paneId')
    expect(fn).toContain('formerPaneIds: [paneId]')
  })
})

function appFunction(name: string): string {
  const sync = appSource.indexOf(`function ${name}(`)
  const start = appSource.slice(sync - 6, sync) === 'async ' ? sync - 6 : sync
  return appSource.slice(start, appSource.indexOf('\n}\n', start) + 2)
}

// The real event adapter and spawn orchestration, as App.mcpSpawnAccount runs
// them; the holder lookup and the in-place resume are the seams under test.
function harness(holder: { id: string; name: string } | null, resumed: { ok: boolean; paneId: string; reason?: string }) {
  const names = ['runGroupsOf', 'resumableGroupId', 'assertRequestedSpawnGroup', 'isLocalWorkspace',
    'createRequestedPane', 'createStandaloneRequestedPane', 'handleMcpSpawnRequest']
  const functions = names.map(appFunction).join('\n')
  const eventStart = appSource.indexOf("backend.on('agent_spawn.request'")
  const eventHandler = appSource.slice(eventStart, appSource.indexOf('\n})\n', eventStart) + 3)
  const parent = { id: 'parent', workspacePath: '/alpha', runGroupId: 'rg-parent', messagingName: 'Navide指揮' }
  const panes: { value: Record<string, unknown>[] } = {
    value: [parent, { id: 'ida-new', workspacePath: '/alpha', messagingName: 'IDA指揮' }],
  }
  const callbacks = new Map<string, (event: Record<string, unknown>) => void>()
  const backend = {
    on: (name: string, callback: (event: Record<string, unknown>) => void) => callbacks.set(name, callback),
    send: vi.fn(async (_kind: string, _payload: Record<string, unknown>) => ({})),
  }
  const spawnPane = vi.fn(async () => 'child')
  const kickoffRequestedPane = vi.fn(async (_paneId: string, ..._rest: unknown[]) => true)
  const resumePaneInPlace = vi.fn(async () => resumed)
  const deps = {
    panes, backend, spawnPane, sendQuiet: vi.fn(async () => ({})), findNewerSessions: vi.fn(),
    injectStandaloneTask: vi.fn(async () => true), kickoffRequestedPane,
    runGroups: { value: [{ id: 'rg-parent' }] }, runGroupsByWorkspace: { value: {} },
    currentWorkspace: { value: '/alpha' }, workspaceOrder: { value: ['/alpha'] },
    activeTab: { value: 'rg-parent' }, runGroupsReady: { value: true },
    normWs: (path: string) => path.replace(/\/+$/, ''), resolveReadySpawnGroupId,
    mcpSpawnCommandOverride: () => '',
    standaloneTaskDeps: () => ({}), standaloneKickoffVerdict, createKickoffReporter,
    evaluateSpawnRequest: (req: Record<string, unknown>) => ({ ok: true, ...req, agentKey: req.agent }),
    spawnGateContextFor: () => ({ isNameTaken: () => true }), standaloneSpawnGateContext: () => ({ isNameTaken: () => true }),
    spawnResumeHolder: () => holder, resumePaneInPlace,
    recordDiagnostic: vi.fn(), terminalPlacementNote: () => null, notePaneRecordWrite, notifyRestore: { toast: vi.fn() },
    i18n: { global: { t: (key: string) => key } }, sendSpawnFeedback: vi.fn(),
    seenSpawnRequestIds: new Set(), SEEN_SPAWN_REQUEST_IDS_CAP: 200,
  }
  const javascript = ts.transpileModule(`${functions}\n${eventHandler}`, {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText
  new Function(...Object.keys(deps), javascript)(...Object.values(deps))
  async function open() {
    callbacks.get('agent_spawn.request')!({
      request_id: 'request-1', requester_pane_id: 'parent', agent_key: 'claude',
      name: 'IDA指揮-續', task: 'continue', session_id: 'sess-ida',
    })
    await vi.waitFor(() => expect(backend.send).toHaveBeenCalledWith(
      'agent_spawn.result', expect.objectContaining({ request_id: 'request-1' }),
    ))
    return backend.send.mock.calls.find(([kind]) => kind === 'agent_spawn.result')?.[1] as Record<string, unknown>
  }
  return { open, spawnPane, kickoffRequestedPane, resumePaneInPlace }
}

describe('cli_open_agent(session_id) onto an ended pane (IDA commander)', () => {
  it('resumes the old pane in place instead of opening "-續" beside it', async () => {
    const h = harness({ id: 'ida-old', name: 'IDA指揮' }, { ok: true, paneId: 'ida-new' })
    const result = await h.open()
    expect(h.spawnPane).not.toHaveBeenCalled()
    expect(h.resumePaneInPlace).toHaveBeenCalledWith('ida-old', expect.objectContaining({ sessionId: 'sess-ida' }))
    expect(result).toEqual(expect.objectContaining({ ok: true, pane_id: 'ida-new', name: 'IDA指揮' }))
    await vi.waitFor(() => expect(h.kickoffRequestedPane).toHaveBeenCalled())
    expect(h.kickoffRequestedPane.mock.calls[0][0]).toBe('ida-new')
  })

  it('says so and opens nothing when the resume fails', async () => {
    const h = harness({ id: 'ida-old', name: 'IDA指揮' }, { ok: false, paneId: 'ida-old', reason: 'not-resumable' })
    const result = await h.open()
    expect(h.spawnPane).not.toHaveBeenCalled()
    expect(result.ok).toBe(false)
    expect(String(result.error)).toContain('not-resumable')
  })

  it('opens a new pane as before when no pane held the conversation', async () => {
    const h = harness(null, { ok: true, paneId: 'unused' })
    await h.open()
    expect(h.resumePaneInPlace).not.toHaveBeenCalled()
  })
})
