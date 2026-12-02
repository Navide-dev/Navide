// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import type { Ref } from 'vue'
import TerminalPane from '../TerminalPane.vue'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'

// The narrow CLI header folds its controls behind "…". Container queries do the
// hiding (no layout in happy-dom), so this covers the button: it counts the
// controls it folds, toggles the open class, and never shows on a shell pane.
// Same harness as TerminalPane.muteBadge.test.ts.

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
    global: { mocks: { $t: (key: string) => key } }
  })
}

describe('TerminalPane – header "…" button', () => {
  let wrapper: VueWrapper

  afterEach(() => {
    wrapper.unmount()
  })

  it('counts the controls it folds and toggles the open state', async () => {
    wrapper = mountPane({ agentKey: 'claude', muted: true, askSeveral: () => {} })
    const more = wrapper.find('[data-testid="header-more-badges"]')
    expect(more.exists()).toBe(true)
    // loop picker, ask several, view toggle, mute
    expect(more.attributes('aria-label')).toBe('agentPane.header.more-badges')
    expect((wrapper.vm as unknown as { cliFoldedBadges: number }).cliFoldedBadges).toBe(4)
    expect(more.attributes('aria-expanded')).toBe('false')

    await more.trigger('click')
    expect(wrapper.find('.pane').classes()).toContain('header-badges-open')
    expect(wrapper.find('[data-testid="header-more-badges"]').attributes('aria-expanded')).toBe('true')
    expect(wrapper.emitted('set-focus')).toBeUndefined()

    await wrapper.find('[data-testid="header-more-badges"]').trigger('click')
    expect(wrapper.find('.pane').classes()).not.toContain('header-badges-open')
  })

  it('is absent when there is nothing to fold', () => {
    mockTerminal.displayStatus.value = 'exited'
    wrapper = mountPane({ agentKey: 'terminal' })
    expect(wrapper.find('[data-testid="header-more-badges"]').exists()).toBe(false)
    mockTerminal.displayStatus.value = 'idle'
  })
})
