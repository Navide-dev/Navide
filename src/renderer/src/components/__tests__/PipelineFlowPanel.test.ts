// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import { registerCommand } from '@navide/plugin-ui/shared'
import PipelineFlowPanel from '../PipelineFlowPanel.vue'
import type { NodeRunState } from '../../lib/pipelineGraph'

i18n.global.locale.value = 'en-US'

const slot = (id: string, label: string) => ({
  id, kind: 'slot', label, position: { x: 0, y: 0 },
  slot: { agentKey: 'codex', roleKey: 'dev', label, kickoffBody: '', isCommander: false },
})
const checks = Array.from({ length: 30 }, (_, i) => `q${i}`)
const graph = {
  nodes: [slot('a', 'Write'), ...checks.map((id, i) => slot(id, `Check ${i}`)), slot('z', 'Ship')],
  edges: checks.flatMap((id) => [
    { id: `a-${id}`, from: 'a', to: id, kind: 'main' },
    { id: `${id}-z`, from: id, to: 'z', kind: 'main' },
  ]),
}
const done = (from: number, to: number): NodeRunState => ({
  status: 'done', startedAt: new Date(from * 60_000).toISOString(), endedAt: new Date(to * 60_000).toISOString(),
})

let wrapper: VueWrapper | null = null
let emitEvent: (name: string, payload: unknown) => void

async function open(project: Record<string, unknown> | null, graphOk = true, more: Record<string, unknown> = {}) {
  const handlers = new Map<string, (p: unknown) => void>()
  emitEvent = (name, payload) => handlers.get(name)?.(payload)
  const send = vi.fn(async (type: string) =>
    type === 'project.peek' ? { ok: true, payload: { project, interrupted: more.interrupted } } : { ok: graphOk, payload: { graph, stages: [] }, error: { code: more.code } })
  wrapper = mount(PipelineFlowPanel, {
    props: {
      backend: { send, on: (name: string, cb: (p: unknown) => void) => { handlers.set(name, cb); return () => handlers.delete(name) } } as never,
      workspacePath: '/ws',
      pipelines: [{ id: 'p1', name: 'Release' }],
      hostRun: more.hostRun as never,
    },
    global: { plugins: [i18n] },
  })
  await flushPromises()
  return { w: wrapper, send }
}
const project = (state: string, nodes: Record<string, NodeRunState>, gate: unknown = {}) =>
  ({ pipeline_id: 'p1', state, node_states: nodes, node_gate: gate })
const halfway = (): Record<string, NodeRunState> => {
  const nodes: Record<string, NodeRunState> = { a: done(0, 2) }
  checks.forEach((id, i) => { nodes[id] = i < 2 ? { ...done(2, 3), status: 'failed', error: `reason ${i}\nmore` } : i < 16 ? done(2, 4) : { status: 'pending' } })
  return nodes
}

afterEach(() => { wrapper?.unmount(); wrapper = null })

describe('PipelineFlowPanel', () => {
  it('says so when nothing has run, and points at the Pipeline Manager', async () => {
    const { w } = await open(null)
    expect(w.text()).toContain('No pipeline has run here yet')
    await w.find('button').trigger('click')
    expect(w.emitted('open-manager')).toEqual([[undefined]])
  })

  it('offers another try when the steps cannot be loaded', async () => {
    const { w, send } = await open(project('running', { a: { status: 'running' } }), false)
    expect(w.text()).toContain("Could not load this pipeline's steps")
    const before = send.mock.calls.length
    await w.find('button').trigger('click')
    expect(send.mock.calls.length).toBe(before + 1)
  })

  it('treats a run whose pipeline was deleted as no run', async () => {
    const { w } = await open(project('aborted', { a: { status: 'aborted' } }), false, { code: 'PIPELINE_NOT_FOUND' })
    expect(w.text()).toContain('No pipeline has run here yet')
    await w.find('button').trigger('click')
    expect(w.emitted('open-manager')).toEqual([[undefined]])
  })

  it('leads with the failures and draws one cell per parallel step', async () => {
    const { w } = await open(project('running', halfway()))
    expect(w.find('[data-test=flow-headline]').text()).toBe('2 steps failed')
    expect(w.text()).toContain('Step 2 of 3. 14 of 30 passed.')
    expect(w.findAll('.cell')).toHaveLength(30)
    expect(w.findAll('.key span').map((s) => s.text())).toEqual(['2 failed', '14 to do', '14 passed'])
    expect(w.findAll('[data-test=flow-failure]').map((f) => f.text())).toEqual(['Check 0reason 0›', 'Check 1reason 1›'])
  })

  it('opens a failed step, steps to the next one, and holds retry back while the run goes on', async () => {
    const { w } = await open(project('running', halfway()))
    await w.find('[data-test=flow-failure]').trigger('click')
    expect(w.find('h3').text()).toBe('reason 0')
    expect(w.find('[data-test=flow-retry]').attributes('disabled')).toBeDefined()
    expect(w.text()).toContain('You can retry once the run has stopped.')
    await w.find('[data-test=flow-next]').trigger('click')
    expect(w.find('h3').text()).toBe('reason 1')
    // A status change elsewhere must not throw the reader out of the step.
    emitEvent('pipeline.node_states_changed', { workspace_path: '/ws', pipeline_id: 'p1', state: 'running', nodes: { ...halfway(), q20: { status: 'running' } } })
    await flushPromises()
    expect(w.find('h3').text()).toBe('reason 1')
    await w.find('[data-test=flow-back]').trigger('click')
    expect(w.find('[data-test=flow-graph]').exists()).toBe(true)
  })

  it('retries a step of a stopped run: resume when it is where the run stopped, else restart from it', async () => {
    const resume = vi.fn()
    const restart = vi.fn()
    registerCommand('ui.pipeline.resume', resume)
    registerCommand('ui.pipeline.restart_from', restart)
    const { w } = await open(project('aborted', halfway()))
    await w.find('[data-test=flow-failure]').trigger('click')
    await w.find('[data-test=flow-retry]').trigger('click')
    expect(resume).toHaveBeenCalledOnce()
    expect(restart).not.toHaveBeenCalled()
  })

  it('says a run the user aborted stopped early, not that it is done', async () => {
    const { w } = await open(project('aborted', { a: done(0, 2), ...Object.fromEntries([...checks, 'z'].map((id) => [id, { ...done(2, 3), status: 'aborted' }])) }))
    expect(w.find('[data-test=flow-headline]').text()).toBe('The run stopped before the end')
    expect(w.text()).toContain('Step 2 of 3.')
  })

  it('decides a waiting gate from here', async () => {
    const pass = vi.fn()
    registerCommand('ui.pipeline.gate_pass', pass)
    const { w } = await open(project('running', { a: { status: 'awaiting' } }, { gateId: 'a' }), true, { hostRun: { state: 'running', pipelineId: 'p1', workspacePath: '/ws' } })
    expect(w.find('[data-test=flow-headline]').text()).toBe('Write needs your approval')
    await w.find('[data-test=flow-approve]').trigger('click')
    expect(pass).toHaveBeenCalledWith({ nodeId: 'a' })
  })

  it('names a gate waiting in another window, without buttons that cannot act on it', async () => {
    const { w } = await open(project('running', { a: { status: 'awaiting', startedAt: '2026-12-13T00:00:00Z' } }, { gateId: 'a' }))
    expect(w.find('[data-test=flow-headline]').text()).toBe('Write needs your approval')
    expect(w.find('[data-test=flow-approve]').exists()).toBe(false)
    expect(w.text()).toContain('Approve it in the window that runs this pipeline.')
  })

  it('trusts the stored outcome over the steps', async () => {
    const all = Object.fromEntries(['a', ...checks, 'z'].map((id) => [id, done(0, 1)]))
    expect((await open(project('aborted', all))).w.find('[data-test=flow-headline]').text()).toBe('The run stopped before the end')
    wrapper?.unmount()
    // A step added to the pipeline after the run.
    expect((await open(project('completed', { a: done(0, 1) }))).w.find('[data-test=flow-headline]').text()).toBe('All done')
  })

  it('does not show a run the app was closed on as running', async () => {
    const { w } = await open(project('running', { a: { status: 'running', startedAt: '2026-12-13T00:00:00Z' } }), true, { interrupted: true })
    expect(w.find('[data-test=flow-headline]').text()).toBe('The run stopped before the end')
    expect(w.find('[data-test=flow-graph] li').classes()).toContain('is-todo')
    expect(w.find('[data-test=flow-graph] li').text()).toContain('Aborted')
  })

  it('counts the seconds of a running step without redrawing the column', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'], now: 180_000 })
    try {
      const { w } = await open(project('running', { a: { status: 'running', startedAt: new Date(120_000).toISOString() } }))
      const time = () => w.find('[data-test=flow-graph] time').text()
      expect(time()).toBe('1m00s')
      let redraws = 0
      const instance = w.vm.$ as unknown as { u: (() => void)[] | null }
      instance.u = [...(instance.u ?? []), () => { redraws++ }]
      vi.advanceTimersByTime(5_000)
      await flushPromises()
      expect(time()).toBe('1m05s')
      expect(w.find('.crumb time').text()).toBe('1m05s')
      expect(redraws).toBe(0)
    } finally {
      vi.useRealTimers()
    }
  })

  it('drops the run of the workspace it leaves', async () => {
    const { w, send } = await open(project('running', halfway()))
    send.mockImplementation(() => new Promise(() => {}))
    await w.setProps({ workspacePath: '/other' })
    expect(w.text()).toContain('No pipeline has run here yet')
  })

  it('shows how long each step took once the run is over, and keeps the chosen view', async () => {
    const nodes: Record<string, NodeRunState> = { a: done(0, 2), z: done(12, 13) }
    checks.forEach((id) => { nodes[id] = done(2, 12) })
    const { w } = await open(project('completed', nodes))
    expect(w.find('[data-test=flow-headline]').text()).toBe('All done')
    expect(w.text()).toContain('3 steps in 13m00s. 30 steps in parallel took the longest.')
    expect(w.findAll('[data-test=flow-times] li:not(.axis)')).toHaveLength(3)
    await w.findAll('.switch button')[0].trigger('click')
    expect(w.find('[data-test=flow-graph]').exists()).toBe(true)
    expect(w.findAll('.cell')).toHaveLength(0)
  })
})
