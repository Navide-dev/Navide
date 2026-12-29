// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import type { Ref } from 'vue'
import TerminalPane from '../TerminalPane.vue'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'

// Coverage for the login-expired badge: hidden by default, rendered while the
// loginExpired prop is set, and clicking it emits 'fix-login' (App.vue owns
// the login-command injection and flag clearing). useTerminal is mocked out —
// no xterm instance, no backend traffic (same setup as
// TerminalPane.loopButton.test.ts).

const mockTerminal = vi.hoisted(() => ({ displayStatus: null as unknown as Ref<string>, silentStart: null as unknown as Ref<boolean> }))

vi.mock('@navide/terminal', async (importOriginal) => {
  const { ref } = await import('vue')
  const actual = await importOriginal<typeof import('@navide/terminal')>()
  mockTerminal.displayStatus = ref('idle')
  mockTerminal.silentStart = ref(false)
  return {
    ...actual,
    useTerminal: () => ({
      mount: vi.fn(),
      stopIneffective: { value: false },
      pasteText: vi.fn(),
      updateXtermTheme: vi.fn(),
      setDisableStdin: vi.fn(),
      displayStatus: mockTerminal.displayStatus,
      silentStart: mockTerminal.silentStart,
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

describe('TerminalPane – login-expired badge', () => {
  let wrapper: VueWrapper

  afterEach(() => {
    wrapper.unmount()
    mockTerminal.displayStatus.value = 'idle'
    mockTerminal.silentStart.value = false
  })

  it('does not render the badge by default', () => {
    wrapper = mountPane({})
    expect(wrapper.find('.login-expired-inline').exists()).toBe(false)
  })

  it('renders the badge when loginExpired is set and hides it when cleared', async () => {
    wrapper = mountPane({ loginExpired: true })
    const badge = wrapper.find('.login-expired-inline')
    expect(badge.exists()).toBe(true)
    expect(badge.attributes('role')).toBe('button')

    await wrapper.setProps({ loginExpired: false })
    expect(wrapper.find('.login-expired-inline').exists()).toBe(false)
  })

  it('emits fix-login when the badge is clicked', async () => {
    wrapper = mountPane({ loginExpired: true })
    await wrapper.find('.login-expired-inline').trigger('click')
    expect(wrapper.emitted('fix-login')).toHaveLength(1)
  })

  it('renders the newer-conversation badge only while the pane is behind, and asks on click', async () => {
    const conversation = { badge: null, card: null, running: true, switchTo() {}, choose() {}, keep() {}, more() {}, close() {} }
    wrapper = mountPane({ conversation })
    expect(wrapper.find('.session-drift-inline').exists()).toBe(false)
    await wrapper.setProps({ conversation: { ...conversation, badge: 'newer' } })
    expect(wrapper.get('.session-drift-inline').attributes('title')).toBe('pane.newer.badge-tooltip')
    await wrapper.get('.session-drift-inline').trigger('click')
    expect(wrapper.emitted('session-drift')).toHaveLength(1)
  })

  it('shows one badge at a time: the newer conversation, then needs-you, then the account not switched yet', async () => {
    const conversation = { badge: 'chosen', card: null, running: true, switchTo() {}, choose() {}, keep() {}, more() {}, close() {} }
    const switchPending = { state: 'queued', account: 'B', press: vi.fn() }
    const shown = (): string[] => wrapper.findAll('.session-drift-inline, .stuck-inline, .account-pending-indicator').map((mark) => mark.text())
    mockTerminal.silentStart.value = true
    // Picked and not there yet: the other two wait, as they do while it is to be picked.
    wrapper = mountPane({ conversation, switchPending })
    expect(shown()).toEqual(['pane.newer.chosen-badge'])
    await wrapper.setProps({ conversation: { ...conversation, badge: 'newer' } })
    expect(shown()).toEqual(['pane.newer.title'])
    await wrapper.setProps({ conversation: { ...conversation, badge: null } })
    expect(shown()).toEqual(['rescue.panel.needs-you'])
    mockTerminal.silentStart.value = false
    await wrapper.vm.$nextTick()
    expect(shown()).toEqual(['cli-account.pending-label'])
  })

  it('renders the tools-not-connected badge only while mcpNeverConnected is set', async () => {
    wrapper = mountPane({})
    expect(wrapper.find('.mcp-never-connected-inline').exists()).toBe(false)
    await wrapper.setProps({ mcpNeverConnected: true })
    const badge = wrapper.find('.mcp-never-connected-inline')
    expect(badge.exists()).toBe(true)
    expect(badge.text()).toBe('pane.terminal.mcp-never-connected-badge')
    await wrapper.setProps({ mcpNeverConnected: false })
    expect(wrapper.find('.mcp-never-connected-inline').exists()).toBe(false)
  })

  it('asks App.vue to reconnect when the tools-not-connected badge is clicked', async () => {
    const reconnectMcp = vi.fn()
    wrapper = mountPane({ mcpNeverConnected: true, reconnectMcp })
    const badge = wrapper.find('.mcp-never-connected-inline')
    expect(badge.attributes('role')).toBe('button')
    await badge.trigger('click')
    expect(reconnectMcp).toHaveBeenCalledTimes(1)
  })
})
