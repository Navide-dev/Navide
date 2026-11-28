// @vitest-environment happy-dom
// The in-pane commander settings drawer (0.2.51, second batch).
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import CommanderDrawer from '../CommanderDrawer.vue'
import { resetCommandersForTest, useCommanders } from '../../composables/useCommanders'
import { commanderSummary, fakeBackend, tree } from '../../composables/__tests__/commanderFixtures'

const t = i18n.global.t

async function open(extra: Record<string, unknown> = {}) {
  const summary = commanderSummary({
    memory_lines: 2,
    bindings: [
      { kind: 'channel_binding', ref_id: 'b1', label: '@navide_bot', target: 'body-1', paused: false },
      { kind: 'scheduler_job', ref_id: 'j1', label: 'watchdog', target: 'body-1', paused: true },
    ],
  })
  const backend = fakeBackend({
    'commander.list': { commanders: [summary] },
    'commander.tree': tree('c1', []),
    'commander.get': { commander: summary, memory: 'line one\nline two\n', tree: tree('c1', []) },
    'commander.update': (p: Record<string, unknown>) => ({ commander: { ...summary, ...(p.changes as object) } }),
    'commander.memory_write': (p: Record<string, unknown>) => ({
      commander: { ...summary, memory_lines: 3 }, memory: (p.text as string).replace('SECRET', '[masked]'),
      masked: (p.text as string).includes('SECRET'),
    }),
    'commander.downgrade': { id: 'c1' },
    ...extra,
  })
  const store = useCommanders()
  store.bind(backend)
  await flushPromises()
  store.openDrawer('c1')
  const wrapper = mount(CommanderDrawer, { global: { plugins: [i18n], stubs: { teleport: true } } })
  await flushPromises()
  return { wrapper, store, backend }
}

const sentOf = (backend: { sent: { type: string; payload: Record<string, unknown> }[] }, type: string) =>
  backend.sent.filter((m) => m.type === type).map((m) => m.payload)

describe('CommanderDrawer', () => {
  afterEach(() => resetCommandersForTest())

  it('shows name, duty, stall minutes, bindings and the loaded memory', async () => {
    const { wrapper } = await open()
    expect((wrapper.find('[data-testid="commander-drawer-name"]').element as HTMLInputElement).value).toBe('Navide指揮')
    expect((wrapper.find('[data-testid="commander-drawer-duty"]').element as HTMLTextAreaElement).value).toBe('Navide App development and releases')
    expect((wrapper.find('[data-testid="commander-drawer-stall"]').element as HTMLInputElement).value).toBe('20')
    expect((wrapper.find('[data-testid="commander-drawer-memory"]').element as HTMLTextAreaElement).value).toBe('line one\nline two\n')
    const bindings = wrapper.find('[data-testid="commander-drawer-bindings"]').text()
    expect(bindings).toContain('@navide_bot')
    expect(bindings).toContain(t('commander.drawer.kind-chat'))
    expect(bindings).toContain(t('commander.detail.binding-paused'))
    expect(wrapper.find('[data-testid="commander-drawer-local"]').text()).toBe(t('commander.drawer.memory-local'))
    expect(wrapper.find('[data-testid="commander-drawer-save"]').attributes('disabled')).toBeDefined()
  })

  it('saves only what changed: fields through update, memory through memory_write', async () => {
    const { wrapper, backend } = await open()
    await wrapper.find('[data-testid="commander-drawer-duty"]').setValue('New duty')
    await wrapper.find('[data-testid="commander-drawer-stall"]').setValue(45)
    await wrapper.find('[data-testid="commander-drawer-save"]').trigger('click')
    await flushPromises()
    expect(sentOf(backend, 'commander.update')).toEqual([{ id: 'c1', changes: { duty: 'New duty', stall_minutes: 45 } }])
    expect(sentOf(backend, 'commander.memory_write')).toEqual([])
    await wrapper.find('[data-testid="commander-drawer-memory"]').setValue('line one\nline two\nline three\n')
    await wrapper.find('[data-testid="commander-drawer-save"]').trigger('click')
    await flushPromises()
    expect(sentOf(backend, 'commander.memory_write')).toEqual([{ id: 'c1', text: 'line one\nline two\nline three\n' }])
    expect(sentOf(backend, 'commander.update')).toHaveLength(1)
    expect(wrapper.text()).toContain(t('commander.detail.saved'))
  })

  it('renames, ignoring a blank name', async () => {
    const { wrapper, backend } = await open()
    await wrapper.find('[data-testid="commander-drawer-name"]').setValue('   ')
    expect(wrapper.find('[data-testid="commander-drawer-save"]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-testid="commander-drawer-name"]').setValue('AWS指揮 ')
    await wrapper.find('[data-testid="commander-drawer-save"]').trigger('click')
    await flushPromises()
    expect(sentOf(backend, 'commander.update')).toEqual([{ id: 'c1', changes: { name: 'AWS指揮' } }])
  })

  it('shows the masked text and says it was masked', async () => {
    const { wrapper } = await open()
    await wrapper.find('[data-testid="commander-drawer-memory"]').setValue('key SECRET\n')
    await wrapper.find('[data-testid="commander-drawer-save"]').trigger('click')
    await flushPromises()
    expect((wrapper.find('[data-testid="commander-drawer-memory"]').element as HTMLTextAreaElement).value).toBe('key [masked]\n')
    expect(wrapper.find('[data-testid="commander-drawer-masked"]').exists()).toBe(true)
  })

  it('downgrades on the second click and closes', async () => {
    const { wrapper, store, backend } = await open()
    await wrapper.find('[data-testid="commander-drawer-downgrade"]').trigger('click')
    expect(sentOf(backend, 'commander.downgrade')).toEqual([])
    expect(wrapper.find('[data-testid="commander-drawer-downgrade"]').text()).toBe(t('commander.detail.confirm-again'))
    await wrapper.find('[data-testid="commander-drawer-downgrade"]').trigger('click')
    await flushPromises()
    expect(sentOf(backend, 'commander.downgrade')).toEqual([{ id: 'c1' }])
    expect(store.drawerId.value).toBe('')
  })

  it('closes on the close button and on Escape', async () => {
    const { wrapper, store } = await open()
    await wrapper.find('[data-testid="commander-drawer-close"]').trigger('click')
    expect(store.drawerId.value).toBe('')
    store.openDrawer('c1')
    await flushPromises()
    await wrapper.find('[data-testid="commander-drawer"]').trigger('keydown', { key: 'Escape' })
    expect(store.drawerId.value).toBe('')
  })
})
