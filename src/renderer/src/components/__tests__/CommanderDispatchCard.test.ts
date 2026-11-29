// @vitest-environment happy-dom
// The dispatcher card a child pane's commander chip opens (0.2.51, second batch).
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import CommanderDispatchCard from '../CommanderDispatchCard.vue'
import { resetCommandersForTest, useCommanders } from '../../composables/useCommanders'
import { commanderSummary, fakeBackend, node, tree } from '../../composables/__tests__/commanderFixtures'

const t = i18n.global.t

async function open(paneId: string) {
  const store = useCommanders()
  store.bind(fakeBackend({
    'commander.list': { commanders: [commanderSummary()] },
    'commander.tree': {
      ...tree('c1', [node('dev', 'working', { name: '開發-佇列', task: 'fix the queue', children: [node('test', 'stalled', { opened_by: 'dev' })] })]),
    },
  }))
  await flushPromises()
  store.trees.value.c1.root.name = 'Navide指揮'
  store.openDispatchCard(paneId, { x: 40, y: 60 })
  const wrapper = mount(CommanderDispatchCard, { global: { plugins: [i18n], stubs: { teleport: true } } })
  await flushPromises()
  return { wrapper, store }
}

describe('CommanderDispatchCard', () => {
  afterEach(() => resetCommandersForTest())

  it('names the commander, the direct dispatcher, the task and the state', async () => {
    const { wrapper } = await open('dev')
    const text = wrapper.text()
    expect(text).toContain('Navide指揮')
    expect(text).toContain(t('commander.state.working'))
    expect(wrapper.find('[data-testid="commander-dispatch-card-dispatcher"]').text()).toBe('Navide指揮')
    expect(wrapper.find('[data-testid="commander-dispatch-card-task"]').text()).toBe('fix the queue')
  })

  it('says when a child passed the work on', async () => {
    const { wrapper } = await open('test')
    expect(wrapper.find('[data-testid="commander-dispatch-card-dispatcher"]').text())
      .toBe(`開發-佇列 · ${t('commander.dispatch-card.via-child')}`)
    expect(wrapper.find('[data-testid="commander-dispatch-card-task"]').text()).toBe(t('commander.dispatch-card.no-task'))
  })

  it('goes on to the commander detail or the dispatcher pane, closing itself', async () => {
    const { wrapper, store } = await open('test')
    await wrapper.find('[data-testid="commander-dispatch-card-focus"]').trigger('click')
    expect(wrapper.emitted('focus-pane')?.[0]).toEqual(['dev'])
    expect(store.dispatchCard.value).toBeNull()
    store.openDispatchCard('test', { x: 0, y: 0 })
    await flushPromises()
    await wrapper.find('[data-testid="commander-dispatch-card-open"]').trigger('click')
    expect(store.detailId.value).toBe('c1')
    expect(store.dispatchCard.value).toBeNull()
  })

  it('closes on Escape and on a click outside', async () => {
    const { store } = await open('dev')
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(store.dispatchCard.value).toBeNull()
    store.openDispatchCard('dev', { x: 0, y: 0 })
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    expect(store.dispatchCard.value).toBeNull()
  })
})
