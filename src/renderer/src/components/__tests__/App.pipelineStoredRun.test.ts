// @vitest-environment happy-dom
// Pipeline runs through App.vue's own functions and the real DAG engine, with
// the run stored the way the backend's ProjectStore stores it: what a run reads
// back (after its sub-pipeline, on a resume, on Rerun from Here) is only what
// had been saved by then. App.vue cannot be mounted here (see
// App.pipelineActions.test.ts), so its functions are lifted out and compiled.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { effectScope, watch } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { transformWithEsbuild } from 'vite'
import { i18n } from '@navide/plugin-ui/foundation'
import { invokeCommand, registerCommand } from '@navide/plugin-ui/shared'
import { createMockBackend } from '../../composables/__tests__/mockBackend'
import { usePipelineRunState } from '../../composables/usePipelineRunState'
import PipelineEditor from '../pipeline/PipelineEditor.vue'
import { CALL_NOUN, usePipelineDag } from '../../composables/usePipelineDag'
import { runCommandCalls } from '../../lib/pipelineCommandRun'
import { deriveStagesFromGraph, type GraphNode, type PipelineGraph } from '../../lib/pipelineGraph'
import type { Stage } from '../../data/stages'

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
  block('async function onPipelineRestart(', '\n/** Serializes resumes'),
  block('let pipelineResumeInFlight = false', '\n// Orders every project.set_ui_state'),
  block('async function onPipelineStart(', '\n/** ControlPane'),
  block('async function stopBeforeStage(', '\n/** Everything an abort does'),
  block('async function onPipelineAbort(', '\n/** The run kept coming back'),
  block('async function onPipelineGateApprove(', '\n/** Reject the gate'),
  block('async function failRunOnCall(', '\n/** Run plugin node'),
  block('async function startChildRun(', '\n/** The backend leg'),
  block("registerCommand('ui.pipeline.resume'", "\nregisterCommand('ui.pipeline.reset'"),
  block("registerCommand('ui.pipeline.restart_from'", "\nregisterCommand('ui.workspace.open'"),
  block('/** A retry names the run', "\nregisterCommand('ui.pipeline.resume'"),
].join('\n')

const RAN_CAP = 60
type Json = Record<string, unknown>
const copy = <T>(v: T): T => JSON.parse(JSON.stringify(v)) as T

/** projects.py, for what a run stores and reads back. Every message is applied
 *  as it arrives; `delayMs` is how long node_states takes to be answered. */
function projectStore(delayMs: number, broadcast: (run: Json) => void) {
  const RUN_FIELDS = ['state', 'pipeline_id', 'node_states', 'node_gate', 'node_outputs', 'stages', 'task_description', 'log_file_name']
  let runs = 0
  const p: Json & { node_states: Json; node_outputs: Json; other: Record<string, Json>; run_stack: Array<Json & { run: Json }> } = {
    id: 'x', name: 'n', workspace_path: '/ws', state: 'idle', pipeline_id: '', stages: [], total_stages: 0,
    task_description: '', log_file_name: '', node_states: {}, node_gate: {}, node_outputs: {}, other: {}, run_stack: [],
  }
  const sent: Array<{ type: string; payload: Json }> = []
  const payload = (more: Json = {}): Json => ({ ...copy({ project: p, paths: { project_file: 'navide.db', pipeline_log: 'l' } }), ...more })
  const on: Record<string, (m: Json) => Json | null> = {
    'project.peek': () => payload(),
    'pipeline.start': (m) => {
      if (m.pipeline_id !== p.pipeline_id) {
        p.other[p.pipeline_id as string] = p.node_outputs
        p.node_outputs = copy(p.other[m.pipeline_id as string] ?? {})
      }
      Object.assign(p, {
        state: 'running', pipeline_id: m.pipeline_id, node_states: {}, node_gate: {}, task_description: m.task_description,
        log_file_name: `run-${++runs}`,
        stages: (m.stage_blueprint as Json[]).map((s, i) => ({ ...s, status: i < Number(m.start_index ?? 0) ? 'completed' : 'pending' })),
      })
      return payload()
    },
    'pipeline.node_states': (m) => {
      Object.assign(p.node_states, copy(m.nodes))
      p.node_gate = copy(m.gate ?? p.node_gate)
      Object.assign(p.node_outputs, copy(m.outputs ?? {}))
      return { ok: true }
    },
    'pipeline.suspend': (m) => {
      const stages = p.stages as Json[]
      stages.slice(0, m.next_index as number).forEach((s) => { s.status = 'completed' })
      p.run_stack.push({ id: `f${p.run_stack.length}`, node_id: m.node_id, run: copy(Object.fromEntries(RUN_FIELDS.map((k) => [k, p[k]]))) })
      p.state = 'suspended'
      return payload({ frame_id: p.run_stack.at(-1)!.id })
    },
    'pipeline.child_finished': (m) => {
      const frame = p.run_stack.pop()!
      p.other[p.pipeline_id as string] = p.node_outputs
      Object.assign(p, copy(frame.run), { state: 'aborted' })
      const id = frame.node_id as string
      const prev = p.node_states[id] as Json
      p.node_states[id] = m.outcome === 'completed' ? { ...prev, status: 'done', summary: m.summary } : { ...prev, status: 'failed', error: m.error }
      if (m.outcome === 'completed') p.node_outputs[id] = { summary: m.summary, at: '' }
      return payload({ popped: true, node_id: id })
    },
    'pipeline.resume': () => { p.state = 'running'; return payload() },
    'pipeline.complete': () => { p.state = 'completed'; return payload() },
    'pipeline.abort': () => { p.state = 'aborted'; return payload() },
  }
  async function send(type: string, m: Json): Promise<Json | null> {
    sent.push({ type, payload: m })
    const answer = on[type] ? on[type](m) : {}
    if (['pipeline.node_states', 'pipeline.complete', 'pipeline.abort'].includes(type)) {
      broadcast(copy({ workspace_path: '/ws', pipeline_id: p.pipeline_id, run_id: p.log_file_name, state: p.state, nodes: p.node_states, gate: p.node_gate }))
    }
    if (type === 'pipeline.node_states' && delayMs) await new Promise((r) => setTimeout(r, delayMs))
    else await Promise.resolve()
    return answer
  }
  return { project: p, sent, send, on }
}

type Kind = 'command' | 'gate' | 'subpipeline' | 'slot'
/** Layers of nodes in a row: each id's kind is its first word ('gate-1'). */
function graph(...layers: string[][]): PipelineGraph {
  const kindOf = (id: string): Kind => (id.startsWith('gate') ? 'gate' : id.startsWith('call') ? 'subpipeline' : id.startsWith('slot') ? 'slot' : 'command')
  const node = (id: string): GraphNode => {
    const kind = kindOf(id)
    return {
      id, kind, label: id, position: { x: 0, y: 0 },
      ...(kind === 'command' ? { command: { command: `run ${id}` } } : {}),
      ...(kind === 'subpipeline' ? { subpipeline: { pipelineId: 'C' }, retry: { maxTries: 2 } } : {}),
      ...(kind === 'slot' ? { slot: { agentKey: 'claude', roleKey: '', label: id, kickoffBody: '' } as GraphNode['slot'] } : {}),
    }
  }
  return {
    version: 1,
    nodes: [{ id: 'trigger', kind: 'trigger', position: { x: 0, y: 0 } }, ...layers.flat().map(node)],
    edges: layers.flatMap((ids, i) => ids.flatMap((to) => (i ? layers[i - 1] : ['trigger']).map((from) => ({
      id: `e-${from}-${to}`, from, to, kind: 'main' as const,
    })))),
  }
}

async function app(graphs: Record<string, PipelineGraph>, opts: { delayMs?: number; fails?: string[]; hangs?: string[]; broadcast?: (run: Json) => void } = {}) {
  const { code } = await transformWithEsbuild(
    `${SOURCE}\nreturn { onPipelineStart, onPipelineRestart, onPipelineGateApprove, onPipelineAbort, onPipelineReset, onPipelineNext, runPipelineResume, buildExistingProjectInfo }`,
    'App.ts', { loader: 'ts' })
  const store = projectStore(opts.delayMs ?? 0, opts.broadcast ?? (() => {}))
  const pipeline = { state: 'idle', workspacePath: '', task: '', stageIndex: -1, globalManager: null, log: [] as string[] }
  // What a window has once it opened: the stages of its active pipeline.
  const stages = { value: deriveStagesFromGraph(graphs.P) as Stage[] }
  const ran: string[] = []
  const gates: string[] = []
  const existingProject = { value: null as unknown }
  const sendQuiet = async (type: string, m: Json): Promise<Json | null> =>
    type === 'pipelines.graph.get' ? { derived: false, graph: graphs[m.pipeline_id as string] } : store.send(type, m)
  const dag = usePipelineDag({ send: sendQuiet, log: () => {}, workspacePath: () => pipeline.workspacePath, onGate: (g) => gates.push(g.gateId) })
  const nothing = (): void => {}
  const nothingAsync = async (): Promise<void> => {}
  // eslint-disable-next-line prefer-const
  let fns: {
    onPipelineStart: (p: Json) => Promise<string>
    onPipelineRestart: (p: Json) => Promise<void>
    onPipelineGateApprove: (id: string) => Promise<boolean>
    onPipelineAbort: () => Promise<void>
    onPipelineReset: () => Promise<void>
    onPipelineNext: () => Promise<void>
    runPipelineResume: () => Promise<void>
    buildExistingProjectInfo: (p: unknown) => unknown
  }
  const deps: Record<string, unknown> = {
    registerCommand, currentWorkspace: { value: '/ws' },
    pipeline, pipelineDag: dag, existingProject, sendQuiet, runCommandCalls, CALL_NOUN,
    backend: { send: async (_type: string, m: { command: string }) => {
      const id = m.command.replace('run ', '')
      ran.push(id)
      // Past the cap nothing is answered: a run that loops must fail the test, not hang it.
      if (opts.hangs?.includes(id) || ran.length > RAN_CAP) return new Promise(() => {})
      const bad = opts.fails?.includes(id)
      return { ok: true, error: null, payload: { exit_code: bad ? 1 : 0, timed_out: false, stdout: `said ${id}`, stderr: '', output: null, output_error: '', duration_ms: 1 } }
    } },
    stagesApi: { stages, error: { value: '' }, isLoaded: { value: true }, refresh: async (id: string) => { if (id) stages.value = deriveStagesFromGraph(graphs[id]) } },
    pipelinesApi: { activePipelineId: { value: 'P' }, pipelines: { value: [] } },
    runPipelineId: { value: '' }, pipelineRunWorkspace: '', pipelineRunOrigin: 'user', currentMode: { value: '' },
    activateStage: async (i: number) => {
      pipeline.stageIndex = i
      const label = stages.value[i].slots[0].label
      ran.push(label)
      dag.slotStarted(i, label, 'pane')
      dag.slotFinished(i, label, 'ok')
      await fns.onPipelineNext()
    },
    tearDownPipelineOrchestration: () => { pipeline.state = 'aborted' },
    waitForStagePanesSettled: nothingAsync, reclaimCompletedStagePanes: nothingAsync, preSpawnStage: nothingAsync, realizeRestoredPane: nothingAsync,
    onWorkspaceCheck: nothingAsync, onKill: nothingAsync, onKillAll: nothingAsync, sleep: nothingAsync,
    disposeStageRouter: nothing, stopGlobalManagerRouter: nothing, startGlobalManagerRouter: nothing, applyProjectPaths: nothing, createRunGroup: nothing,
    cancelWatcher: nothing, cancelAllWatchers: nothing, clearStageStallAutoTimer: nothing, pipelineRunGroupName: () => '', deriveGlobalManager: () => null, globalManagerPaneId: () => '',
    watchers: new Map(), routerDeliveries: new Map(), runPaneSentAt: new Map(), stageCompletions: new Map(), stagePrewarms: new Map(), stageRouters: new Map(),
    runEndingSlots: new Set(), questionQueue: [], activeQuestion: { value: null }, stageStallPrompt: { value: null }, panes: { value: [] },
    runSlots: { adopt: nothing, startRun: nothing, endChildRun: nothing }, pipelineAbortLogLine: () => 'aborted',
    notifyRestore: { toast: nothing }, i18n: { global: { t: (k: string) => k } }, runPluginNode: nothingAsync,
    pipelineLog: (l: string) => pipeline.log.push(l),
  }
  fns = new Function(...Object.keys(deps), code)(...Object.values(deps))
  const until = async (done: () => boolean): Promise<void> => {
    for (let i = 0; i < 1500 && !done(); i++) await new Promise((r) => setTimeout(r, 1))
  }
  /** The run of 'P' itself is over (not its child's), and nothing follows. */
  const over = async (): Promise<void> => {
    await until(() => ran.length > RAN_CAP || (store.project.pipeline_id === 'P' && !store.project.run_stack.length && pipeline.state === store.project.state && ['completed', 'aborted'].includes(pipeline.state)))
    await new Promise((r) => setTimeout(r, 30))
  }
  /** Read the stored run back, as opening the workspace does. */
  const reopen = async (): Promise<void> => { existingProject.value = fns.buildExistingProjectInfo(await store.send('project.peek', {})) }
  return { ...fns, dag, pipeline, store, ran, gates, until, over, reopen }
}
const times = (ran: string[]): Record<string, number> => ran.reduce<Record<string, number>>((n, id) => ({ ...n, [id]: (n[id] ?? 0) + 1 }), {})
const START = { task: 't', workspacePath: '/ws' }

describe.each([0, 5])('a run that calls a sub-pipeline, its states answered after %i ms', (delayMs) => {
  it('runs every command once, around the sub-pipeline too', async () => {
    const qc = Array.from({ length: 38 }, (_, i) => `qc-${i}`)
    const t = await app({ P: graph(qc, ['call'], ['publish']), C: graph(['inner']) }, { delayMs })
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.over()
    expect(times(t.ran)).toEqual({ ...Object.fromEntries(qc.map((id) => [id, 1])), inner: 1, publish: 1 })
    expect(t.pipeline.state).toBe('completed')
  })

  it('calls a failing sub-pipeline as often as its retry policy says', async () => {
    const t = await app({ P: graph(['call'], ['publish']), C: graph(['inner']) }, { delayMs, fails: ['inner'] })
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.over()
    expect(times(t.ran)).toEqual({ inner: 2 })
    expect(t.pipeline.state).toBe('aborted')
    expect(t.store.project.node_states.call).toMatchObject({ status: 'failed', attempts: 2 })
  })

  it('does not ask again at a gate passed before the sub-pipeline', async () => {
    const t = await app({ P: graph(['gate'], ['call'], ['publish']), C: graph(['inner']) }, { delayMs })
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.until(() => !!t.dag.awaitingGate.value)
    await t.onPipelineGateApprove('gate')
    await t.over()
    expect(t.gates).toEqual(['gate'])
    expect(t.ran).toEqual(['inner', 'publish'])
    expect(t.pipeline.state).toBe('completed')
  })
})

describe('what a sub-pipeline hands back', () => {
  it('reaches its parent marked as external when a command printed it', async () => {
    const t = await app({ P: graph(['call'], ['publish']), C: graph(['inner']) })
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.over()
    expect(t.pipeline.state).toBe('completed')
    expect(t.store.sent.find((m) => m.type === 'pipeline.child_finished')?.payload).toMatchObject({ outcome: 'completed', external: true })
  })

  it('stays marked when the answer does not carry the parent\'s states', async () => {
    const t = await app({ P: graph(['call'], ['publish']), C: graph(['inner']) })
    const finished = t.store.on['pipeline.child_finished']
    t.store.on['pipeline.child_finished'] = (m) => {
      const answer = finished(m) as { project: Json }
      return { ...answer, project: { ...answer.project, node_states: {} } }
    }
    const expected: Json[] = []
    const real = t.dag.expectCallResult
    t.dag.expectCallResult = (id, state) => { expected.push(state as unknown as Json); real(id, state) }
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.over()
    expect(expected).toEqual([expect.objectContaining({ status: 'done', external: true })])
  })
})

describe('a run whose states could not be saved', () => {
  it('fails at its sub-pipeline instead of suspending with older ones', async () => {
    const t = await app({ P: graph(['call'], ['publish']), C: graph(['inner']) })
    await t.onPipelineStart({ ...START, pipelineId: 'P' }).then(() => t.over())
    const before = t.store.sent.length
    t.store.on['pipeline.node_states'] = () => null
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.until(() => t.pipeline.state === 'aborted')
    expect(t.store.sent.slice(before).map((s) => s.type)).not.toContain('pipeline.suspend')
    expect(t.pipeline.state).toBe('aborted')
  })

  it('does not start the sub-pipeline of a run aborted while they were being saved', async () => {
    const t = await app({ P: graph(['call']), C: graph(['inner']) }, { delayMs: 20 })
    const started = t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.until(() => t.dag.nodeStates.value.call?.status === 'running')
    await t.onPipelineAbort()
    await started
    await t.over()
    expect(t.ran).toEqual([])
    expect(t.store.sent.map((s) => s.type)).not.toContain('pipeline.suspend')
    expect(t.store.project.state).toBe('aborted')
  })
})

describe('ending a run with commands under way', () => {
  it.each(['onPipelineAbort', 'onPipelineReset'] as const)('%s cancels them before anything else it sends', async (end) => {
    const qc = Array.from({ length: 12 }, (_, i) => `qc-${i}`)
    const t = await app({ P: graph(qc) }, { delayMs: 20, hangs: qc })
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    const before = t.store.sent.length
    const ended = t[end]()
    expect(t.store.sent.slice(before)).toEqual([{ type: 'pipeline.command.cancel', payload: { workspace_path: '/ws' } }])
    await ended
  })

  it('sends no cancel for a run without any', async () => {
    const t = await app({ P: graph(['gate'], ['c']) })
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.onPipelineAbort()
    expect(t.store.sent.map((s) => s.type)).not.toContain('pipeline.command.cancel')
  })
})

describe('what an earlier run recorded', () => {
  const said = (t: Awaited<ReturnType<typeof app>>, id: string): string => t.dag.expandKickoff(`{{node.${id}.output}}`, 0, 'slot')
  const two = (): Record<string, PipelineGraph> => ({ P: graph(['c1'], ['last'], ['slot']), Q: graph(['c1'], ['last'], ['slot']) })

  it('is reused by Rerun from Here, also in a window opened since', async () => {
    const t = await app(two())
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.over()
    const again = await app(two())
    Object.assign(again.store.project, copy(t.store.project))
    await again.reopen()
    await again.onPipelineRestart({ ...START, fromNodeId: 'last' })
    await again.over()
    expect(again.ran).toEqual(['last', 'slot'])
    expect(said(again, 'c1')).toContain('said c1')
  })

  it('of another pipeline is not: node ids repeat', async () => {
    const t = await app(two())
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.over()
    t.ran.length = 0
    await t.onPipelineStart({ ...START, pipelineId: 'Q', fromNodeId: 'last' })
    await t.until(() => t.pipeline.state === 'completed')
    expect(t.ran).toEqual(['c1', 'last', 'slot'])
  })

  it('is read from the store, not from what this window remembers', async () => {
    const t = await app({ P: graph(['slot'], ['last']) }, { fails: ['last'] })
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.over()
    t.store.project.node_outputs.slot = { summary: 'newer', at: '' }
    t.ran.length = 0
    await t.reopen()
    await t.runPipelineResume()
    await t.over()
    expect(t.ran).toEqual(['last'])
    expect(t.dag.frozenContext(1)).toContain('newer')
  })

  it('is stored for the workspace being resumed, not the one this window ran in before', async () => {
    const t = await app(two(), { fails: ['last'] })
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.over()
    await t.reopen()
    t.pipeline.workspacePath = '/elsewhere'
    const before = t.store.sent.length
    await t.runPipelineResume()
    await t.over()
    expect(t.store.sent.slice(before).filter((s) => s.payload.workspace_path === '/elsewhere')).toEqual([])
  })
})

/** The editor of pipeline `id` open next to the run, fed by its broadcasts. */
async function withEditor(graphs: Record<string, PipelineGraph>, id: string, fails: string[]) {
  i18n.global.locale.value = 'en-US'
  const mock = createMockBackend('connected')
  mock.setResponse('pipelines.graph.get', { pipeline_id: id, graph: graphs[id], derived: false, stages: [] })
  const t = await app(graphs, { fails, broadcast: (run) => mock.emit('pipeline.node_states_changed', run) })
  const scope = effectScope()
  const shown = scope.run(() => usePipelineRunState(mock.backend, () => '/ws'))!
  await flushPromises()
  const w = scope.run(() => mount(PipelineEditor, {
    props: { backend: mock.backend, pipelineId: id, roles: [], workspacePath: '/ws', run: shown.run.value, locked: false },
    global: { plugins: [i18n], stubs: { teleport: true, PipelineCanvas: { template: '<div />' } } },
    attachTo: document.body,
  }))!
  scope.run(() => watch(shown.run, (run) => { void w.setProps({ run }) }))
  await flushPromises()
  close = () => { w.unmount(); scope.stop() }
  const openRetry = async (nodeId: string) => {
    await w.find(`.lane-card[data-node-id="${nodeId}"]`).trigger('click')
    await flushPromises()
    await w.get('.pi-foot .pam-trigger').trigger('click')
    return w.get('.pam-list [data-action="retry"]')
  }
  return { ...t, shown, openRetry }
}
let close = (): void => {}
afterEach(() => { close(); close = () => {} })
const live = (run: { nodes: Record<string, { status: string }> }): string[] =>
  Object.entries(run.nodes).filter(([, s]) => ['running', 'awaiting'].includes(s.status)).map(([id]) => id)

describe('the editor next to a run', () => {
  it('retries the one check of 38 that failed, from its button to the end of the run', async () => {
    const qc = Array.from({ length: 38 }, (_, i) => `qc-${i}`)
    const fails = ['qc-7']
    const t = await withEditor({ P: graph(qc, ['publish']) }, 'P', fails)
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.over()
    expect(t.ran).toHaveLength(38)
    expect(t.shown.run.value.state).toBe('aborted')
    expect(live(t.shown.run.value)).toEqual([])

    fails.length = 0
    t.ran.length = 0
    await (await t.openRetry('qc-7')).trigger('click')
    await t.until(() => t.pipeline.state === 'completed')
    await flushPromises()
    expect(t.ran).toEqual(['qc-7', 'publish'])
    expect(t.shown.run.value).toMatchObject({ pipelineId: 'P', state: 'completed', nodes: { 'qc-7': { status: 'done' } } })
    expect(t.shown.run.value.nodes['qc-7'].error).toBeUndefined()
    expect(live(t.shown.run.value)).toEqual([])
  }, 30_000)

  it('does not retry the run of another pipeline whose step has the same id', async () => {
    const two = { P: graph(['c1']), Q: graph(['c1']) }
    const t = await withEditor(two, 'Q', ['c1'])
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.over()
    const retry = await t.openRetry('c1')
    expect(retry.attributes('disabled') ?? retry.attributes('aria-disabled')).toBeDefined()
    await retry.trigger('click')
    await flushPromises()
    expect(t.ran).toEqual(['c1'])
  })

  it.each([
    ['ui.pipeline.resume', {}], ['ui.pipeline.restart_from', { nodeId: 'c1' }],
  ])('%s refuses a retry of a run that is not the stored one any more', async (command, args) => {
    const hangs: string[] = []
    const t = await app({ P: graph(['c1']) }, { fails: ['c1'], hangs })
    await t.onPipelineStart({ ...START, pipelineId: 'P' })
    await t.over()
    const runId = t.store.project.log_file_name
    for (const stale of [{ pipelineId: 'P', runId: 'another' }, { pipelineId: 'Q', runId }]) {
      expect(await invokeCommand(command, { ...args, ...stale })).toMatchObject({ ok: false, code: 'no-run' })
    }
    expect(t.ran).toEqual(['c1'])
    hangs.push('c1')
    expect(await invokeCommand(command, { ...args, pipelineId: 'P', runId })).toMatchObject({ ok: true })
    expect(t.ran).toEqual(['c1', 'c1'])
  })
})
