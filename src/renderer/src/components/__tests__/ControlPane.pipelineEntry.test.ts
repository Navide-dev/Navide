// @vitest-environment happy-dom
// The sidebar's way into pipelines (Pipeline UX D5): a labelled Manage button
// instead of a bare ⚙, and a count in steps — what the editor and Executions
// count — instead of stages, which a parallel layer or a gate makes differ.
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, shallowMount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import ControlPane from '../ControlPane.vue'

describe('ControlPane – pipeline entry points', () => {
  let wrapper: VueWrapper | undefined
  afterEach(() => { wrapper?.unmount(); wrapper = undefined; sessionStorage.clear() })

  function mountPane(over: Record<string, unknown> = {}) {
    i18n.global.locale.value = 'en-US'
    sessionStorage.setItem('agentTeam.sidebarTab', 'pipeline')
    wrapper = shallowMount(ControlPane as never, {
      props: {
        backendStatus: 'connected', backendUrl: '', agentSpecs: [], roles: [], stages: [], panes: [],
        pipeline: { state: 'idle', stageIndex: -1, totalStages: 0, task: '' },
        pipelines: [{ id: 'p1', name: 'Custom', builtin: false, stage_count: 2, step_count: 3 }],
        activePipelineId: 'p2',
        yoloEnabled: false, analyzerModel: '',
        analyzerStatus: { available: false, version: '', defaultModel: '', models: [], benchmarkResults: [] },
        autoAnswerEnabled: false, existingProject: null, workspace: '/tmp/ws', workspaces: [],
        ...over,
      } as never,
      global: { plugins: [i18n] },
    })
    return wrapper
  }

  it('names the way into the Pipeline Manager instead of showing a bare ⚙', async () => {
    const w = mountPane()
    const manage = w.get('.manage-btn')
    expect(manage.text()).toBe(i18n.global.t('action.manage-pipelines'))
    await manage.trigger('click')
    expect(w.emitted('open-pipeline-manager')?.[0]).toEqual([undefined])
  })

  it('counts a pipeline in steps, the way the editor does', async () => {
    const w = mountPane()
    expect(w.get('.pipeline-item-meta').text()).toBe(i18n.global.t('label.step-count', { count: 3 }))
    await w.get('.pipeline-item').trigger('click')
    await flushPromises()
    const header = w.get('.collapsible-header').text()
    expect(header).toContain(i18n.global.t('label.step-count', { count: 3 }))
    expect(header).not.toContain(i18n.global.t('label.stage-count', { count: 2 }))
    expect(w.get('.pipeline-detail-nav .manage-btn').text()).toBe(i18n.global.t('action.manage-pipelines'))
  })

  // Command nodes derive no stage, so only the step count says there is
  // something to run. 'p2' is the default pipeline, whose stages the window has.
  it.each(['p1', 'p2'])('runs a pipeline of command steps alone (%s), and none without a step', async (id) => {
    const of = (step_count: number) => ({ pipelines: [{ id, name: 'Checks', builtin: false, stage_count: 0, step_count }] })
    const w = mountPane(of(3))
    await w.get('.pipeline-item').trigger('click')
    await w.get('textarea').setValue('check it')
    const run = () => w.get('.pipeline-row .primary')
    expect(run().attributes('title')).toBeUndefined()
    expect(run().attributes('disabled')).toBeUndefined()
    await w.setProps(of(0))
    expect(run().attributes('disabled')).toBeDefined()
    expect(run().attributes('title')).toBe(i18n.global.t('pipelineEditor.state.empty-title'))
    await w.setProps(of(3))
    await run().trigger('click')
    expect(w.emitted('pipeline-start')?.[0]).toEqual([{ task: 'check it', workspacePath: '/tmp/ws', pipelineId: id }])
  })
})
