// A run of command nodes through App.vue's own hand-off functions and the real
// DAG engine: no stage, so every step is a call or a gate. App.vue cannot be
// mounted here (see App.pipelineActions.test.ts), so the functions are lifted
// out, compiled and run against stubs passed by name.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { transformWithEsbuild } from 'vite'
import { nextTick, ref, watch } from 'vue'
import { CALL_NOUN, usePipelineDag } from '../../composables/usePipelineDag'
import { runCommandCalls } from '../../lib/pipelineCommandRun'
import type { GraphNode, PipelineGraph } from '../../lib/pipelineGraph'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
function block(startMarker: string, endMarker: string): string {
  const start = appSource.indexOf(startMarker)
  expect(start, `${startMarker} should exist`).toBeGreaterThan(-1)
  const end = appSource.indexOf(endMarker, start + startMarker.length)
  expect(end, `${endMarker} should exist after ${startMarker}`).toBeGreaterThan(-1)
  return appSource.slice(start, end)
}
const SOURCE = [
  block('function buildExistingProjectInfo(', '\n/** Guards against the same workspace'),
  block('async function runPipelineResume(', '\n// Orders every project.set_ui_state'),
  block('async function stopBeforeStage(', '\n/** Everything an abort does'),
  block('async function onPipelineAbort(', '\n/** The run kept coming back'),
  block('async function onPipelineGateApprove(', '\n/** Reject the gate'),
  block('async function failRunOnCall(', '\n/** Run plugin node'),
  block('async function onPipelineReset(', '\n/** The backend leg of the user'),
  block('async function doCloseWorkspace(', '\n// Titlebar'),
].join('\n')

/** The nodes of `ids` in a row: 'gate…' a gate, anything else a command. */
function line(...ids: string[]): PipelineGraph {
  const all = ['trigger', ...ids]
  return {
    version: 1,
    nodes: all.map((id): GraphNode => ({
      id, label: id, position: { x: 0, y: 0 },
      kind: id === 'trigger' ? 'trigger' : id.startsWith('gate') ? 'gate' : 'command',
      ...(id === 'trigger' || id.startsWith('gate') ? {} : { command: { command: `run ${id}` } }),
    })),
    edges: ids.map((id, i) => ({ id: `e-${id}`, from: all[i], to: id, kind: 'main' as const })),
  }
}

type Answer = { ok: boolean; payload: unknown; error: { code: string; message: string } | null }
const EXIT_0: Answer = {
  ok: true, error: null,
  payload: { exit_code: 0, timed_out: false, stdout: 'ok', stderr: '', output: null, output_error: '', duration_ms: 5 },
}

async function window(graph: PipelineGraph, over: Record<string, unknown> = {}) {
  const { code } = await transformWithEsbuild(
    `${SOURCE}\nreturn { onPipelineNext, onPipelineGateApprove, onPipelineAbort, onPipelineReset, doCloseWorkspace, runPipelineResume, buildExistingProjectInfo }`, 'App.ts', { loader: 'ts' })
  const pipeline = { state: 'running', workspacePath: '/ws', task: 't', stageIndex: -1, globalManager: null, log: [] as string[] }
  /** Commands asked of the backend, each answered by the test, or lost with the connection. */
  const asked: Array<{ command: string; claim?: boolean; answer: (a?: Answer) => void; lose: () => void }> = []
  const status = ref('connected')
  const dag = usePipelineDag({
    send: async (type) => (type === 'pipelines.graph.get' ? { derived: false, graph } : {}),
    log: () => {},
    workspacePath: () => '/ws',
  })
  const existingProject = { value: null as unknown }
  const sendQuiet = vi.fn(async (_type: string, _payload: Record<string, unknown>) => ({ project: {} }) as unknown)
  const toast = vi.fn()
  const deps: Record<string, unknown> = {
    pipeline, pipelineDag: dag, existingProject, sendQuiet,
    stagesApi: { stages: { value: [] }, error: { value: '' }, refresh: async () => {} },
    pipelinesApi: { activePipelineId: { value: 'p' }, pipelines: { value: [] } },
    runPipelineId: { value: 'p' }, pipelineRunWorkspace: '/ws', currentMode: { value: 'pipeline' },
    watch,
    backend: { status, send: (_type: string, payload: { command: string; claim?: boolean }) => new Promise((done, reject) => {
      asked.push({ command: payload.command, claim: payload.claim, answer: (a = EXIT_0) => done(a), lose: () => reject(new Error('connection lost')) })
    }) },
    // doCloseWorkspace's own
    confirmCloseWorkspace: { value: true }, panesInView: { value: [] }, workspaceOrder: { value: ['/ws'] }, currentWorkspace: { value: '/ws' },
    normWs: (w: string) => w, persistExtraWorkspaces: () => {}, _forgetRunGroups: () => {}, workspaceSelected: { value: true },
    runGroups: { value: [] }, currentRunGroupId: { value: '' }, activeTab: { value: '' }, sessionStorage: { removeItem: () => {} },
    WS_SELECTED_KEY: 's', WS_PATH_KEY: 'p', switchToWorkspace: async () => {},
    // onPipelineReset's own
    cancelAllWatchers: () => {}, stageCompletions: new Map(), stagePrewarms: new Map(), stageRouters: new Map(),
    questionQueue: [], activeQuestion: { value: null }, clearStageStallAutoTimer: () => {}, stageStallPrompt: { value: null },
    onKillAll: async () => {},
    runCommandCalls, CALL_NOUN,
    pipelineLog: (l: string) => pipeline.log.push(l),
    sleep: async () => {},
    tearDownPipelineOrchestration: () => { pipeline.state = 'aborted' },
    waitForStagePanesSettled: async () => {}, reclaimCompletedStagePanes: async () => {}, activateStage: vi.fn(async () => {}),
    disposeStageRouter: () => {}, stopGlobalManagerRouter: () => {}, startGlobalManagerRouter: () => {},
    deriveGlobalManager: () => null, globalManagerPaneId: () => '', watchers: new Map(), cancelWatcher: () => {},
    routerDeliveries: new Map(), runEndingSlots: new Set(), panes: { value: [] }, realizeRestoredPane: async () => {},
    runSlots: { adopt: () => {} }, applyProjectPaths: () => {}, onWorkspaceCheck: async () => {},
    returnToParent: async () => false, startChildRun: async () => {}, runPluginNode: async () => {},
    pipelineAbortLogLine: () => 'aborted', notifyRestore: { toast }, i18n: { global: { t: (k: string) => k } },
    ...over,
  }
  const app = new Function(...Object.keys(deps), code)(...Object.values(deps)) as {
    onPipelineNext: () => Promise<void>
    onPipelineGateApprove: (id: string) => Promise<boolean>
    onPipelineAbort: () => Promise<void>
    onPipelineReset: (paneIds?: readonly string[]) => Promise<void>
    doCloseWorkspace: () => Promise<void>
    runPipelineResume: () => Promise<void>
    buildExistingProjectInfo: (p: unknown) => { nextStageIndex: number } | null
  }
  await dag.begin('p', [])
  return { ...app, dag, pipeline, asked, status, existingProject, sendQuiet, toast }
}
const settle = (): Promise<void> => new Promise((r) => setTimeout(r, 0))
/** What the backend stores for a run that stopped with these node states. */
const stored = (state: string, node_states: Record<string, unknown>) => ({
  paths: {}, project: { id: 'x', name: 'n', state, stages: [], total_stages: 0, workspace_path: '/ws', pipeline_id: 'p', node_states },
})

describe('a Reset or a closed workspace while a command runs', () => {
  const ABORTED: Answer = { ok: false, payload: null, error: { code: 'ABORTED', message: 'the pipeline run ended before the command did' } }

  it.each([
    ['a retry', (g: PipelineGraph) => { g.nodes[1].retry = { maxTries: 3 } }],
    ['an error link', (g: PipelineGraph) => {
      g.nodes.push({ id: 'alert', label: 'alert', kind: 'command', position: { x: 0, y: 0 }, command: { command: 'run alert' } })
      g.edges.push({ id: 'x-c1-alert', from: 'c1', to: 'alert', kind: 'error' })
    }],
    ['neither', () => {}],
  ])('does not take the command\'s end as a failure of the run, with %s', async (_name, shape) => {
    const graph = line('c1', 'c2')
    shape(graph)
    // Closing the panes takes a while, and the backend answers the cancel at once.
    let panesClosed!: () => void
    const t = await window(graph, { onKillAll: () => new Promise<void>((r) => { panesClosed = r }) })
    await t.onPipelineNext()
    expect(t.asked.map((a) => a.command)).toEqual(['run c1'])
    const reset = t.onPipelineReset()
    t.asked[0].answer(ABORTED)
    await settle()
    await settle()
    panesClosed()
    await reset
    expect(t.asked.map((a) => a.command)).toEqual(['run c1'])
    expect(t.toast).not.toHaveBeenCalled()
    expect(t.sendQuiet).not.toHaveBeenCalledWith('pipeline.abort', expect.anything())
    expect(t.pipeline.state).toBe('idle')
  })

  it('does not go on with the run while a closed workspace is ending it', async () => {
    const graph = line('c1', 'c2')
    graph.nodes[1].retry = { maxTries: 3 }
    let aborted!: () => void
    const t = await window(graph, { sendQuiet: (type: string) => (type === 'pipeline.abort'
      ? new Promise((r) => { aborted = () => r({ project: {} }) }) : Promise.resolve({ project: {} })) })
    await t.onPipelineNext()
    const closing = t.doCloseWorkspace()
    // The backend answers the command before it answers the abort.
    t.asked[0].answer(ABORTED)
    await settle()
    await settle()
    expect(t.asked.map((a) => a.command)).toEqual(['run c1'])
    expect(t.toast).not.toHaveBeenCalled()
    aborted()
    await closing
    await settle()
    expect(t.asked.map((a) => a.command)).toEqual(['run c1'])
    expect(t.pipeline.state).toBe('idle')
  })
})

describe('a command whose connection dropped', () => {
  const dropped = async () => {
    const t = await window(line('c1', 'c2'))
    await t.onPipelineNext()
    t.status.value = 'disconnected'
    t.asked[0].lose()
    await settle()
    expect(t.asked).toHaveLength(1)
    expect(t.pipeline.state).toBe('running')
    return t
  }

  it('is taken back, not run again, once the window is connected', async () => {
    const t = await dropped()
    t.status.value = 'connected'
    await nextTick()
    await settle()
    expect(t.asked.map(({ command, claim }) => ({ command, claim }))).toEqual([
      { command: 'run c1', claim: undefined }, { command: 'run c1', claim: true },
    ])
    t.asked[1].answer()
    await settle()
    expect(t.asked.slice(2).map(({ command, claim }) => ({ command, claim }))).toEqual([{ command: 'run c2', claim: undefined }])
  })

  it('is left alone when the run was aborted meanwhile', async () => {
    const t = await dropped()
    await t.onPipelineAbort()
    t.status.value = 'connected'
    await nextTick()
    await settle()
    expect(t.asked).toHaveLength(1)
    expect(t.pipeline.state).toBe('aborted')
  })
})

describe('a run of command nodes alone', () => {
  it('runs qc, waits at the gate, publishes once it is passed, and nobody waits for a command', async () => {
    const t = await window(line('qc', 'gate', 'publish'))
    // Each of these answers while the command it started still runs.
    await t.onPipelineNext()
    expect(t.asked.map((a) => a.command)).toEqual(['run qc'])
    expect(t.dag.awaitingGate.value).toBeNull()
    // Next in the meantime changes nothing: the run must not go past qc.
    await t.onPipelineNext()
    expect(t.dag.awaitingGate.value).toBeNull()

    t.asked[0].answer()
    await settle()
    expect(t.dag.awaitingGate.value?.gateId).toBe('gate')
    expect(t.asked).toHaveLength(1)

    expect(await t.onPipelineGateApprove('gate')).toBe(true)
    expect(t.asked.map((a) => a.command)).toEqual(['run qc', 'run publish'])
    expect(t.pipeline.state).toBe('running')
    t.asked[1].answer()
    await settle()
    expect(t.pipeline.state).toBe('completed')
    expect(t.sendQuiet).toHaveBeenCalledWith('pipeline.complete', { workspace_path: '/ws' })
  })

  it('ends as failed when the hand-off after a command throws', async () => {
    const t = await window(line('c1'), { waitForStagePanesSettled: async () => { throw new Error('boom') } })
    await t.onPipelineNext()
    t.asked[0].answer()
    await settle()
    expect(t.pipeline.state).toBe('aborted')
    expect(t.sendQuiet).toHaveBeenCalledWith('pipeline.abort', { workspace_path: '/ws', reason: 'failed' })
    expect(t.toast).toHaveBeenCalledWith('error.pipeline-step-failed', { type: 'error' })
  })

  it.each(['aborted', 'running'])('resumes a stored run left %s at the command that did not finish', async (state) => {
    const t = await window(line('c1', 'c2', 'c3'))
    t.pipeline.state = 'idle'
    const info = t.buildExistingProjectInfo(stored(state, { c1: { status: 'done' }, c2: { status: state }, c3: { status: 'pending' } }))
    expect(info).toMatchObject({ nextStageIndex: 0 })
    t.existingProject.value = info
    await t.runPipelineResume()
    expect(t.pipeline.state).toBe('running')
    expect(t.asked.map((a) => a.command)).toEqual(['run c2'])
    t.asked[0].answer()
    await settle()
    t.asked[1].answer()
    await settle()
    expect(t.asked.map((a) => a.command)).toEqual(['run c2', 'run c3'])
    expect(t.pipeline.state).toBe('completed')
    expect(t.pipeline.log.join('\n')).not.toContain('undefined')
  })

  it('resumes a layer of commands at the one that failed, not at those that passed', async () => {
    const graph = line('a', 'b', 'c', 'd')
    graph.edges = ['a', 'b', 'c', 'd'].map((id) => ({ id: `e-${id}`, from: 'trigger', to: id, kind: 'main' as const }))
    const t = await window(graph)
    await t.onPipelineNext()
    expect(t.asked).toHaveLength(4)
    for (const a of t.asked) {
      a.answer(a.command === 'run b' ? { ...EXIT_0, payload: { ...(EXIT_0.payload as object), exit_code: 1 } } : undefined)
    }
    await settle()
    expect(t.pipeline.state).toBe('aborted')
    t.existingProject.value = t.buildExistingProjectInfo(stored('aborted', t.dag.nodeStates.value))
    await t.runPipelineResume()
    expect(t.asked.slice(4).map((a) => a.command)).toEqual(['run b'])
  })

  it('a parent whose sub-pipeline was its last step finishes when it resumes', async () => {
    const t = await window(line('c1'))
    t.pipeline.state = 'idle'
    t.existingProject.value = t.buildExistingProjectInfo(stored('aborted', { c1: { status: 'done' } }))
    await t.runPipelineResume()
    expect(t.pipeline.state).toBe('completed')
  })

  it('a finished run and a workspace without one have nothing to resume', async () => {
    const t = await window(line('c1'))
    expect(t.buildExistingProjectInfo(stored('completed', { c1: { status: 'done' } }))).toMatchObject({ nextStageIndex: -1 })
    expect(t.buildExistingProjectInfo(stored('idle', {}))).toBeNull()
  })

  it('a late answer from the aborted run does not touch the one resumed after it', async () => {
    const t = await window(line('c1'))
    await t.onPipelineNext()
    await t.onPipelineAbort()
    t.existingProject.value = t.buildExistingProjectInfo(stored('aborted', { c1: { status: 'aborted' } }))
    await t.runPipelineResume()
    expect(t.asked).toHaveLength(2)
    t.asked[0].answer({ ok: false, payload: null, error: { code: 'ABORTED', message: 'stopped' } })
    await settle()
    expect(t.pipeline.state).toBe('running')
    expect(t.dag.nodeStates.value.c1.status).toBe('running')
    t.asked[1].answer()
    await settle()
    expect(t.pipeline.state).toBe('completed')
  })
})
