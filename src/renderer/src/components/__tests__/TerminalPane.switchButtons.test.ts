// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import type { Ref } from 'vue'
import TerminalPane from '../TerminalPane.vue'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'
import { paneSendKey } from '../../composables/usePaneSend'
import { i18n } from '@navide/plugin-ui/foundation'

// The title bar's "Switch CLI" and "Switch model" chips, beside the usage
// badge. Both show in the terminal view (and the Formatted one: the header is
// shared), and neither depends on a usage reading being there.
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

  // The account's own marks (API key, 📌) sit right beside the usage badge;
  // the chip follows them.
  it('shows for a pane that can switch, after the usage badge and its API key mark', () => {
    wrapper = mountPane({ switchCli: vi.fn() })
    const chip = wrapper.find('[data-testid="pane-switch-cli"]')
    expect(chip.exists()).toBe(true)
    expect(chip.find('.composer-chip-label').text()).toBe('Claude Code')
    expect(chip.attributes('aria-label')).toBe('paneCliSwitch.title')
    expect(chip.attributes('title')).toBe('paneCliSwitch.button-tooltip')
    const order = wrapper.findAll('.header-main > *').map((e) => e.element)
    const badge = wrapper.find('usage-badge-stub').element
    const apiKey = wrapper.find('api-key-pane-chip-stub').element
    expect(order.indexOf(apiKey)).toBe(order.indexOf(badge) + 1)
    expect(order.indexOf(chip.element)).toBe(order.indexOf(apiKey) + 1)
  })

  it('names the CLI the pane runs, and follows a switch', async () => {
    wrapper = mountPane({ switchCli: vi.fn(), agentKey: 'codex' })
    const name = () => wrapper.find('[data-testid="pane-switch-cli"] .composer-chip-label').text()
    expect(name()).toBe('Codex CLI')
    await wrapper.setProps({ agentKey: 'claude' })
    expect(name()).toBe('Claude Code')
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

describe('TerminalPane – Switch model chip', () => {
  let wrapper: VueWrapper
  afterEach(() => {
    wrapper.unmount()
    vi.restoreAllMocks()
  })

  it('shows after the Switch CLI chip for a pane whose CLI can switch models', async () => {
    wrapper = mountPane({ switchCli: vi.fn() }, { ...CLAUDE, model: 'claude-opus-5-5', label: 'Opus 5.5' })
    await flushPromises()
    const chip = wrapper.find('[data-testid="pane-model-chip"]')
    expect(chip.exists()).toBe(true)
    // Named as the chat /model names it; "Switch model" is its tooltip.
    expect(chip.find('.composer-chip-label').text()).toBe('Opus 5.5')
    expect(chip.attributes('title')).toBe('Switch model')
    const order = wrapper.findAll('.header-main > *').map((e) => e.element)
    const cli = wrapper.find('[data-testid="pane-switch-cli"]').element
    expect(order.indexOf(cli) + 1).toBe(order.indexOf(wrapper.find('[data-testid="pane-model"]').element))
  })

  it('is absent on a pane that cannot switch CLIs, such as a sign-in pane', async () => {
    // App.vue gives a sign-in pane no switchCli (paneCanSwitchCli), and its
    // input is refused, so a model switch there could only fail.
    wrapper = mountPane({ switchCli: undefined })
    await flushPromises()
    expect(wrapper.find('[data-testid="pane-model-chip"]').exists()).toBe(false)
  })

  it('is absent where the CLI cannot switch models', async () => {
    wrapper = mountPane({ switchCli: vi.fn() }, { ...CLAUDE, supports_model: false, model: 'opus' })
    await flushPromises()
    expect(wrapper.find('[data-testid="pane-model-chip"]').exists()).toBe(false)
  })

  it('opens the model and effort menu in the terminal view', async () => {
    wrapper = mountPane({ switchCli: vi.fn() })
    await flushPromises()
    await wrapper.find('[data-testid="pane-model-chip"]').trigger('click')
    const menu = wrapper.find('[data-testid="rich-model-menu"]')
    expect(menu.exists()).toBe(true)
    expect(menu.findAll('[data-testid="rich-model-item"]').map((i) => i.text())).toEqual(['Default model', 'Opus'].map((s) => expect.stringContaining(s)))
    expect(menu.findAll('[data-testid="rich-model-effort"]')).toHaveLength(3)
    expect(wrapper.emitted('set-focus')).toBeUndefined()
  })
})
