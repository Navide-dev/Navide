// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import type { Ref } from 'vue'
import TerminalPane from '../TerminalPane.vue'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'
import { paneSendKey } from '../../composables/usePaneSend'
import { i18n } from '@navide/plugin-ui/foundation'

// The title bar's "Switch CLI" chip, beside the usage badge. It shows in the
// terminal view (and the Formatted one: the header is shared), and does not
// depend on a usage reading being there.
// useTerminal is mocked out, as in TerminalPane.quotaSwitch.test.ts.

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

const CLAUDE = {
  agent_key: 'claude', model: '', effort: '', supports_model: true, efforts: ['low', 'high'],
  models: [{ id: 'opus', label: 'Opus' }], listed: true,
}

function mountPane(props: Record<string, unknown>, options: Record<string, unknown> = CLAUDE): VueWrapper {
  const send = vi.fn(async (type: string) => ({
    id: '1', type, ok: true, error: null, timestamp: '',
    payload: type === 'pane.model_options' ? options : { ok: true },
  }))
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  return mount(TerminalPane as any, {
    props: {
      paneId: 'pane-1',
      title: 'Claude',
      agentKey: 'claude',
      terminalPort: createTerminalDockStub(),
      cliProfiles: {},
      ...props,
    },
    global: {
      plugins: [i18n],
      mocks: { $t: (key: string) => key },
      stubs: { teleport: true, UsageBadge: true, ApiKeyPaneChip: true },
      provide: { [paneSendKey as symbol]: send },
    },
    attachTo: document.body,
  })
}

describe('TerminalPane – Switch CLI chip', () => {
  let wrapper: VueWrapper
  afterEach(() => {
    wrapper.unmount()
    vi.restoreAllMocks()
  })

  it('shows for a pane that can switch, right after the usage badge', () => {
    wrapper = mountPane({ switchCli: vi.fn() })
    const chip = wrapper.find('[data-testid="pane-switch-cli"]')
    expect(chip.exists()).toBe(true)
    expect(chip.text()).toContain('paneCliSwitch.button')
    const order = wrapper.findAll('.header-main > *').map((e) => e.element)
    const badge = wrapper.find('usage-badge-stub').element
    expect(order.indexOf(chip.element)).toBe(order.indexOf(badge) + 1)
  })

  it('still shows when there is no usage reading (the badge renders nothing)', () => {
    wrapper = mountPane({ switchCli: vi.fn() }, CLAUDE)
    // UsageBadge stubbed to nothing is the no-reading case: the chip does not hang on it.
    expect(wrapper.find('.usage-badge').exists()).toBe(false)
    expect(wrapper.find('[data-testid="pane-switch-cli"]').exists()).toBe(true)
  })

  it('is absent for a pane that cannot switch', () => {
    wrapper = mountPane({ switchCli: undefined })
    expect(wrapper.find('[data-testid="pane-switch-cli"]').exists()).toBe(false)
    const unset = mountPane({})
    expect(unset.find('[data-testid="pane-switch-cli"]').exists()).toBe(false)
    unset.unmount()
  })

  it('asks the window to open the Switch CLI dialog, without focusing the pane', async () => {
    const switchCli = vi.fn()
    wrapper = mountPane({ switchCli })
    await wrapper.find('[data-testid="pane-switch-cli"]').trigger('click')
    expect(switchCli).toHaveBeenCalledTimes(1)
    expect(wrapper.emitted('set-focus')).toBeUndefined()
  })
})
