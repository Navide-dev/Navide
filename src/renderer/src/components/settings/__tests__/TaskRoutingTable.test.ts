// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { i18n } from '@navide/plugin-ui/foundation'
import TaskRoutingTable from '../TaskRoutingTable.vue'

i18n.global.locale.value = 'en-US'

type Table = { categories: Array<{ name: string; hint?: string; picks: Array<Record<string, string>> }> }

const GLOBAL: Table = {
  categories: [
    { name: 'Images', hint: 'Pictures', picks: [{ cli: 'claude', model: 'opus' }, { cli: 'codex' }] },
    { name: 'Code', hint: '', picks: [{ cli: 'codex', effort: 'high' }] },
  ],
}

function tables(global: Table, project: Table) {
  return { global, project, categories: [] }
}

async function mountTable(opts: { global?: Table; project?: Table; workspacePath?: string; saveReply?: unknown; accounts?: unknown } = {}) {
  const sent: Array<{ type: string; payload: Record<string, unknown> }> = []
  const state = { global: opts.global ?? { categories: [] }, project: opts.project ?? { categories: [] } }
  const send = vi.fn(async (type: string, payload: Record<string, unknown> = {}) => {
    sent.push({ type, payload })
    if (type === 'task_routing.save') {
      if (opts.saveReply) return opts.saveReply
      state[payload.layer as 'global' | 'project'] = payload.table as Table
    }
    return { ok: true, payload: tables(state.global, state.project) }
  })
  const wrapper = mount(TaskRoutingTable, {
    props: { backend: { send } as never, workspacePath: opts.workspacePath, accounts: opts.accounts as never },
    global: { plugins: [i18n] },
  })
  await flushPromises()
  return { wrapper, sent }
}

const q = (id: string) => `[data-testid="${id}"]`
const lastSave = (sent: Array<{ type: string; payload: Record<string, unknown> }>) =>
  sent.filter((m) => m.type === 'task_routing.save').at(-1)?.payload

describe('TaskRoutingTable', () => {
  it('loads the tables for the workspace and shows the empty state without categories', async () => {
    const { wrapper, sent } = await mountTable({ workspacePath: '/ws' })
    expect(sent[0]).toEqual({ type: 'task_routing.get', payload: { workspace_path: '/ws' } })
    expect(wrapper.find(q('task-routing-empty')).exists()).toBe(true)
    expect(wrapper.find(q('task-routing-save')).attributes('disabled')).toBeDefined()
  })

  it('adds a category with one pick, caps picks at three, and saves the global table', async () => {
    const { wrapper, sent } = await mountTable()
    expect(wrapper.find(q('task-routing-scope-project')).exists()).toBe(false)
    await wrapper.find(q('task-routing-add')).trigger('click')
    await wrapper.find(q('task-routing-name')).setValue('Review')
    await wrapper.find(q('task-routing-hint')).setValue('Read diffs')
    const add = wrapper.find(q('task-routing-add-pick'))
    await add.trigger('click')
    await add.trigger('click')
    expect(wrapper.findAll(q('task-routing-pick'))).toHaveLength(3)
    expect(add.attributes('disabled')).toBeDefined()
    await add.trigger('click')
    expect(wrapper.findAll(q('task-routing-pick'))).toHaveLength(3)
    await wrapper.findAll(q('task-routing-cli'))[1].setValue('codex')
    await wrapper.findAll(q('task-routing-model'))[1].setValue('gpt-5')
    await wrapper.findAll(q('task-routing-pick-remove'))[2].trigger('click')
    await wrapper.find(q('task-routing-save')).trigger('click')
    await flushPromises()
    expect(lastSave(sent)).toEqual({
      layer: 'global',
      workspace_path: '',
      table: { categories: [{ name: 'Review', hint: 'Read diffs', picks: [
        { cli: 'claude', model: '', effort: '', account: '' },
        { cli: 'codex', model: 'gpt-5', effort: '', account: '' },
      ] }] },
    })
    expect(wrapper.find(q('task-routing-save')).attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain(i18n.global.t('taskRouting.saved'))
  })

  it('reorders and deletes categories and picks', async () => {
    const { wrapper, sent } = await mountTable({ global: GLOBAL })
    expect(wrapper.findAll(q('task-routing-up'))[0].attributes('disabled')).toBeDefined()
    await wrapper.findAll(q('task-routing-down'))[0].trigger('click')
    expect(wrapper.findAll<HTMLInputElement>(q('task-routing-name')).map((i) => i.element.value)).toEqual(['Code', 'Images'])
    // Images is now second: move its second pick up.
    await wrapper.findAll(q('task-routing-pick-up'))[2].trigger('click')
    await wrapper.findAll(q('task-routing-delete'))[0].trigger('click')
    await wrapper.find(q('task-routing-save')).trigger('click')
    await flushPromises()
    const table = lastSave(sent)?.table as Table
    expect(table.categories.map((c) => c.name)).toEqual(['Images'])
    expect(table.categories[0].picks.map((p) => p.cli)).toEqual(['codex', 'claude'])
  })

  it('changing the CLI clears the model, effort and account of that pick', async () => {
    const { wrapper } = await mountTable({ global: GLOBAL })
    await wrapper.findAll(q('task-routing-cli'))[0].setValue('codex')
    expect((wrapper.findAll<HTMLInputElement>(q('task-routing-model'))[0].element).value).toBe('')
  })

  it('discard returns to the saved table', async () => {
    const { wrapper } = await mountTable({ global: GLOBAL })
    await wrapper.findAll(q('task-routing-delete'))[0].trigger('click')
    expect(wrapper.findAll(q('task-routing-category'))).toHaveLength(1)
    await wrapper.find(q('task-routing-discard')).trigger('click')
    expect(wrapper.findAll(q('task-routing-category'))).toHaveLength(2)
  })

  it('project view: marks overrides, customizes an inherited row, and "use global" drops the project row', async () => {
    const project: Table = { categories: [{ name: 'code', hint: '', picks: [{ cli: 'gemini' }] }, { name: 'Docs', hint: '', picks: [{ cli: 'claude' }] }] }
    const { wrapper, sent } = await mountTable({ global: GLOBAL, project, workspacePath: '/ws' })
    await wrapper.find(q('task-routing-scope-project')).trigger('click')
    const cards = wrapper.findAll(q('task-routing-category'))
    expect(cards).toHaveLength(3)
    // Images is inherited (read only), code overrides Code, Docs is the project's own.
    expect(cards[0].find(q('task-routing-name')).exists()).toBe(false)
    expect(cards[0].find(q('task-routing-customize')).exists()).toBe(true)
    expect(cards[1].find(q('task-routing-overrides')).exists()).toBe(true)
    expect(cards[2].find(q('task-routing-delete')).exists()).toBe(true)

    await cards[1].find(q('task-routing-use-global')).trigger('click')
    await cards[0].find(q('task-routing-customize')).trigger('click')
    await wrapper.find(q('task-routing-save')).trigger('click')
    await flushPromises()
    expect(lastSave(sent)).toEqual({
      layer: 'project',
      workspace_path: '/ws',
      table: { categories: [
        { name: 'Docs', hint: '', picks: [{ cli: 'claude', model: '', effort: '', account: '' }] },
        { name: 'Images', hint: 'Pictures', picks: [
          { cli: 'claude', model: 'opus', effort: '', account: '' },
          { cli: 'codex', model: '', effort: '', account: '' },
        ] },
      ] },
    })
  })

  it('shows the validation reason when the save is refused', async () => {
    const saveReply = { ok: false, error: { code: 'BAD_REQUEST', message: 'x', details: { reason: 'invalid-name' } } }
    const { wrapper } = await mountTable({ saveReply })
    await wrapper.find(q('task-routing-add')).trigger('click')
    await wrapper.find(q('task-routing-save')).trigger('click')
    await flushPromises()
    expect(wrapper.find(q('task-routing-error')).text()).toBe(i18n.global.t('taskRouting.error.invalid-name'))
  })

  it('offers the CLI\'s accounts and notes an API key that agents may not use', async () => {
    const accounts = {
      profilesForAgent: (agent: string) => (agent === 'claude'
        ? [{ id: 'k1', agentKey: 'claude', name: 'Team key', authKind: 'api-key', allowAgents: false }, { id: 'a2', agentKey: 'claude', name: 'Work' }]
        : []),
    }
    const { wrapper } = await mountTable({ global: { categories: [{ name: 'A', picks: [{ cli: 'claude' }] }] }, accounts })
    const select = wrapper.find(q('task-routing-account'))
    expect(select.findAll('option').map((o) => o.text())).toEqual([i18n.global.t('commander.create.account-default'), 'Team key', 'Work'])
    expect(wrapper.find(q('task-routing-account-note')).exists()).toBe(false)
    await select.setValue('k1')
    expect(wrapper.find(q('task-routing-account-note')).text()).toBe(i18n.global.t('pane.routing.reason.agents-not-allowed'))
  })
})
