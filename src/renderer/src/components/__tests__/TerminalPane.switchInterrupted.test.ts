// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import type { Ref } from 'vue'
import TerminalPane from '../TerminalPane.vue'
import { clearSwitchInterrupted, markSwitchInterrupted, switchInterruptedMark } from '../../composables/useSwitchInterrupted'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'

// Coverage for the switch-interrupted badge (plan fb667e): an account switch
// that restarted the pane mid-turn marks it; a click dismisses the mark. useTerminal is mocked out —
// no xterm instance, no backend traffic (same setup as
// TerminalPane.loopButton.test.ts).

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

function tMock(key: string): string {
  return key
}

function mountPane(props: Record<string, unknown>): VueWrapper {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  return mount(TerminalPane as any, {
    props: {
      paneId: 'pane-1',
      title: 'Claude',
      terminalPort: createTerminalDockStub(),
      cliProfiles: {},
      ...props,
    },
    global: { mocks: { $t: tMock } }
  })
}

describe('TerminalPane – switch-interrupted badge', () => {
  let wrapper: VueWrapper

  afterEach(() => {
    wrapper.unmount()
    clearSwitchInterrupted('pane-1')
  })

  it('does not render the badge for an unmarked pane', () => {
    wrapper = mountPane({})
    expect(wrapper.find('.switch-interrupted-inline').exists()).toBe(false)
  })

  it('renders for the marked pane only and a click dismisses it', async () => {
    markSwitchInterrupted('other-pane', 'B')
    wrapper = mountPane({})
    expect(wrapper.find('.switch-interrupted-inline').exists()).toBe(false)
    markSwitchInterrupted('pane-1', 'Account B')
    await wrapper.vm.$nextTick()
    const badge = wrapper.find('.switch-interrupted-inline')
    expect(badge.exists()).toBe(true)
    expect(badge.text()).toBe('pane.terminal.switch-interrupted-badge')
    await badge.trigger('click')
    expect(switchInterruptedMark('pane-1')).toBeUndefined()
    expect(wrapper.find('.switch-interrupted-inline').exists()).toBe(false)
    expect(switchInterruptedMark('other-pane')).toBeDefined()
    clearSwitchInterrupted('other-pane')
  })
})
