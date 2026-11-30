// @vitest-environment happy-dom
// Second batch (0.2.51): the commander's own pane gets a chip and an identity
// row that open the in-pane settings drawer; a child's commander chip opens the
// dispatcher card. Same harness as TerminalPane.commanderChip.test.ts.
import { describe, it, expect, vi, afterEach } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import type { Ref } from 'vue'
import TerminalPane from '../TerminalPane.vue'
import { i18n } from '@navide/plugin-ui/foundation'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'
import { resetCommandersForTest, useCommanders } from '../../composables/useCommanders'
import { commanderSummary, fakeBackend, node, tree } from '../../composables/__tests__/commanderFixtures'

const mockTerminal = vi.hoisted(() => ({ displayStatus: null as unknown as Ref<string> }))

vi.mock('@navide/terminal', async (importOriginal) => {
  const { ref } = await import('vue')
  const actual = await importOriginal<typeof import('@navide/terminal')>()
  mockTerminal.displayStatus = ref('idle')
  return {
    ...actual,
    useTerminal: () => ({
      mount: vi.fn(),
      stopIneffective: { value: false },
      pasteText: vi.fn(),
      updateXtermTheme: vi.fn(),
      setDisableStdin: vi.fn(),
      displayStatus: mockTerminal.displayStatus,
      sessionId: { value: '' },
      isAltBuffer: ref(false)
    })
  }
})

function mountPane(paneId: string): VueWrapper {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  return mount(TerminalPane as any, {
    props: { paneId, title: 'Test pane with a rather long name', terminalPort: createTerminalDockStub(), cliProfiles: {} },
    global: { mocks: { $t: (key: string) => key } }
  })
}

async function bindStore(): Promise<void> {
  useCommanders().bind(fakeBackend({
    'commander.list': { commanders: [commanderSummary()] },
    'commander.tree': tree('c1', [node('dev', 'waiting', { children: [node('test', 'stalled', { opened_by: 'dev' })] })]),
  }))
  await flushPromises()
}

describe('TerminalPane – commander in-pane (second batch)', () => {
  let wrapper: VueWrapper

  afterEach(() => {
    wrapper.unmount()
    resetCommandersForTest()
  })

  it('marks the commander body with a chip and an identity row', async () => {
    await bindStore()
    wrapper = mountPane('body-1')
    expect(wrapper.find('[data-testid="commander-body-chip"]').text()).toBe('◎ commander.chip.body')
    const identity = wrapper.find('[data-testid="commander-identity"]')
    expect(identity.exists()).toBe(true)
    expect(identity.text()).toContain('Navide App development and releases')
    expect(identity.text()).toContain('commander.identity.settings')
  })

  it('counts dispatched panes from the dispatch tree, not the summary snapshot', async () => {
    // The summary's dispatch_counts are all zero (it predates the dispatches);
    // the tree, which the sidebar and the dispatch tree read, has two open ones.
    useCommanders().bind(fakeBackend({
      'commander.list': { commanders: [commanderSummary()] },
      'commander.tree': tree('c1', [
        node('dev', 'waiting', { children: [node('test', 'stalled', { opened_by: 'dev' })] }),
        node('done', 'gone', { closed_at: 200 }),
      ]),
    }))
    await flushPromises()
    wrapper = mountPane('body-1')
    const text = wrapper.find('[data-testid="commander-identity"]').text()
    expect(text).toContain(i18n.global.t('commander.identity.dispatched', { count: 2 }))
  })

  it('puts the body chip right after the title', async () => {
    await bindStore()
    wrapper = mountPane('body-1')
    const order = [...wrapper.find('.header-main').element.children].map((el) => el.className)
    const title = order.findIndex((c) => c.includes('title'))
    expect(order[title + 1]).toContain('commander-body-chip')
  })

  it('opens the settings drawer from the chip or the identity row, without focusing the pane', async () => {
    await bindStore()
    wrapper = mountPane('body-1')
    await wrapper.find('[data-testid="commander-identity"]').trigger('click')
    expect(useCommanders().drawerId.value).toBe('c1')
    useCommanders().drawerId.value = ''
    await wrapper.find('[data-testid="commander-body-chip"]').trigger('click')
    expect(useCommanders().drawerId.value).toBe('c1')
    expect(wrapper.emitted('set-focus')).toBeUndefined()
  })

  it('shows neither on a pane that is not a body', async () => {
    await bindStore()
    wrapper = mountPane('dev')
    expect(wrapper.find('[data-testid="commander-body-chip"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="commander-identity"]').exists()).toBe(false)
  })

  it("a child's commander chip opens its dispatcher card", async () => {
    await bindStore()
    wrapper = mountPane('test')
    await wrapper.find('[data-testid="commander-chip"]').trigger('click')
    expect(useCommanders().dispatchCard.value?.paneId).toBe('test')
    expect(useCommanders().detailId.value).toBe('')
    expect(wrapper.emitted('set-focus')).toBeUndefined()
  })
})
