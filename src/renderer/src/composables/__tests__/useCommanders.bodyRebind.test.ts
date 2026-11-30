// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createCommanderStore, resetCommandersForTest } from '../useCommanders'
import { commanderSummary, fakeBackend, node, tree } from './commanderFixtures'

// The commander's own pane got a new id (a rebuild, a reload resume, an
// account-switch restart). The backend re-keys the body and broadcasts; a
// window that missed that broadcast still heals on its next tree poll, because
// the tree's root already names the new id.
describe('a commander body that changed pane id', () => {
  afterEach(() => resetCommandersForTest())

  function rebuilt() {
    const moved = commanderSummary({
      body: { commander_id: 'c1', pane_id: 'body-2', workspace: '/work/Agent-Team', agent_key: 'claude', session_id: 's', attached_at: 1, detached_at: 0 },
    })
    const rekeyed = tree('c1', [node('kid', 'working', { opened_by: 'body-2' })])
    rekeyed.root.pane_id = 'body-2'
    return { moved, rekeyed }
  }

  it('follows the commander.changed broadcast', async () => {
    const store = createCommanderStore()
    const backend = fakeBackend({ 'commander.list': { commanders: [commanderSummary()] }, 'commander.tree': tree('c1', []) })
    store.bind(backend)
    await flushPromises()
    const { moved } = rebuilt()
    backend.emit('commander.changed', { id: 'c1', commander: moved })
    expect(store.bodyPanes.value.get('body-2')).toBe('c1')
    expect(store.bodyPanes.value.has('body-1')).toBe(false)
    store.unbind()
  })

  it('re-reads a summary whose body the tree root no longer matches', async () => {
    const store = createCommanderStore()
    const { moved, rekeyed } = rebuilt()
    let current = tree('c1', [])
    const backend = fakeBackend({
      'commander.list': { commanders: [commanderSummary()] },
      'commander.tree': () => current,
      'commander.get': { commander: moved, tree: rekeyed, memory: '' },
    })
    store.bind(backend)
    await flushPromises()
    expect(store.bodyPanes.value.get('body-1')).toBe('c1')
    current = rekeyed
    await store.loadTree('c1')
    await flushPromises()
    expect(store.byId('c1')?.body?.pane_id).toBe('body-2')
    expect(store.bodyPanes.value.get('body-2')).toBe('c1')
    // The child is still the commander's, not an unassigned pane.
    expect(store.paneMarks.value.get('kid')?.commanderId).toBe('c1')
    store.unbind()
  })

  it('does not re-read when the body and the root agree', async () => {
    const store = createCommanderStore()
    const backend = fakeBackend({ 'commander.list': { commanders: [commanderSummary()] }, 'commander.tree': tree('c1', []) })
    store.bind(backend)
    await flushPromises()
    backend.sent.length = 0
    await store.loadTree('c1')
    expect(backend.sent.map((s) => s.type)).toEqual(['commander.tree'])
    store.unbind()
  })
})
