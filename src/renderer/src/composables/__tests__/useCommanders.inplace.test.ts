// @vitest-environment happy-dom
// Second batch (0.2.51): the in-pane settings drawer, the memory editor and the
// dispatcher card a child pane's chip opens.
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createCommanderStore, resetCommandersForTest } from '../useCommanders'
import { commanderSummary, fakeBackend, node, refusal, tree } from './commanderFixtures'

function backendWith(extra: Record<string, unknown> = {}) {
  return fakeBackend({
    'commander.list': { commanders: [commanderSummary()] },
    'commander.tree': tree('c1', [
      node('dev', 'working', { task: 'fix the queue', opened_at: 1700000000, children: [node('test', 'stalled', { opened_by: 'dev' })] }),
    ]),
    ...extra,
  })
}

describe('useCommanders – in-pane drawer and dispatcher card', () => {
  afterEach(() => resetCommandersForTest())

  it('marks carry the direct dispatcher, the task and when it was opened', async () => {
    const store = createCommanderStore()
    store.bind(backendWith())
    await flushPromises()
    expect(store.paneMarks.value.get('dev')).toMatchObject({
      dispatcherPaneId: 'body-1', dispatcherName: 'body-1', task: 'fix the queue', openedAt: 1700000000,
    })
    // A grandchild names the child that opened it, not the commander.
    expect(store.paneMarks.value.get('test')).toMatchObject({ dispatcherPaneId: 'dev', dispatcherName: 'dev' })
    store.unbind()
  })

  it('opens one surface at a time: the drawer closes the card and the card closes the drawer', async () => {
    const store = createCommanderStore()
    store.openDispatchCard('dev', { x: 10, y: 20 })
    expect(store.dispatchCard.value).toEqual({ paneId: 'dev', x: 10, y: 20 })
    store.openDrawer('c1')
    expect(store.drawerId.value).toBe('c1')
    expect(store.dispatchCard.value).toBeNull()
    store.openDispatchCard('dev', { x: 1, y: 2 })
    expect(store.drawerId.value).toBe('')
    store.closeDispatchCard()
    expect(store.dispatchCard.value).toBeNull()
  })

  it('writes memory with the contract payload and applies the answer', async () => {
    const store = createCommanderStore()
    const backend = backendWith({
      'commander.memory_write': (p: Record<string, unknown>) => ({
        commander: commanderSummary({ memory_lines: 2 }), memory: `${p.text as string}`, masked: false,
      }),
    })
    store.bind(backend)
    await flushPromises()
    const answer = await store.writeMemory('c1', 'a\nb\n')
    expect(backend.sent.find((m) => m.type === 'commander.memory_write')?.payload).toEqual({ id: 'c1', text: 'a\nb\n' })
    expect(answer).toEqual({ memory: 'a\nb\n', masked: false })
    expect(store.byId('c1')?.memory_lines).toBe(2)
    store.unbind()
  })

  it('reports a refused memory write and returns null', async () => {
    const store = createCommanderStore()
    store.bind(backendWith({ 'commander.memory_write': refusal('FORBIDDEN', 'only a Navide main window may do this') }))
    await flushPromises()
    expect(await store.writeMemory('c1', 'x')).toBeNull()
    expect(store.opError.value).toContain('main window')
    store.unbind()
  })
})
