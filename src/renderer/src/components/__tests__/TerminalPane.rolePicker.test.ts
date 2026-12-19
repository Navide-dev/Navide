// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import type { Ref } from 'vue'
import TerminalPane from '../TerminalPane.vue'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'

// The header's role picker: the way to give an open CLI pane a role, or change
// it, now that the ＋ menu has no role dropdown. useTerminal is mocked out (same
// setup as TerminalPane.autoNameMark.test.ts).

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

const ROLES = [
  { key: 'reviewer', label: 'Reviewer', one_line: '', system_prompt: 'You review.' },
  { key: 'architect', label: 'Architect', one_line: '', system_prompt: 'You design.' },
]

function mountPane(props: Record<string, unknown>): VueWrapper {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  return mount(TerminalPane as any, {
    props: {
      paneId: 'pane-1',
      title: 'Worker',
      agentKey: 'claude',
      roles: ROLES,
      terminalPort: createTerminalDockStub(),
      cliProfiles: {},
      ...props,
    },
    global: { mocks: { $t: (key: string) => key }, stubs: { teleport: true } }
  })
}

/** Opens the role menu the way the header offers it: "⋯", then Role. */
async function openRoleMenu(w: VueWrapper): Promise<void> {
  await w.get('[data-testid="header-more"]').trigger('click')
  await w.get('[data-testid="more-menu-role"]').trigger('click')
}

describe('TerminalPane – role picker', () => {
  let wrapper: VueWrapper

  afterEach(() => {
    wrapper.unmount()
  })

  it('offers Role in the header\'s ⋯ with the current role beside it, not as a header chip', async () => {
    wrapper = mountPane({ roleKey: 'reviewer', setRole: vi.fn() })
    expect(wrapper.find('[data-testid="role-chip"]').exists()).toBe(false)
    await wrapper.get('[data-testid="header-more"]').trigger('click')
    const item = wrapper.get('[data-testid="more-menu-role"]')
    expect(item.attributes('aria-haspopup')).toBe('menu')
    expect(item.find('.more-menu-text').text()).toBe('pipelineEditor.inspector.role')
    expect(item.find('.more-menu-role').text()).toBe('Reviewer')
  })

  it('shows the plain role label when the pane has none', async () => {
    wrapper = mountPane({ roleKey: '', setRole: vi.fn() })
    await wrapper.get('[data-testid="header-more"]').trigger('click')
    const item = wrapper.get('[data-testid="more-menu-role"]')
    expect(item.text()).toBe('pipelineEditor.inspector.role')
    expect(item.find('.more-menu-role').exists()).toBe(false)
  })

  it('is never offered on a plain terminal pane', async () => {
    wrapper = mountPane({ agentKey: 'terminal', setRole: vi.fn() })
    await wrapper.get('[data-testid="header-more"]').trigger('click')
    expect(wrapper.find('[data-testid="more-menu-role"]').exists()).toBe(false)
  })

  it('is hidden when the host gives no setter', async () => {
    wrapper = mountPane({ roleKey: 'reviewer' })
    await wrapper.get('[data-testid="header-more"]').trigger('click')
    expect(wrapper.find('[data-testid="more-menu-role"]').exists()).toBe(false)
  })

  it('closes ⋯ and opens the role menu in its place', async () => {
    wrapper = mountPane({ roleKey: 'reviewer', setRole: vi.fn() })
    await openRoleMenu(wrapper)
    expect(wrapper.find('[data-testid="header-more-menu"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="role-menu"]').exists()).toBe(true)
  })

  it('lists no role plus every role, and hands the pick to the host', async () => {
    const setRole = vi.fn()
    wrapper = mountPane({ roleKey: 'reviewer', setRole })
    await openRoleMenu(wrapper)

    const items = wrapper.findAll('.role-menu-item')
    expect(items.map((i) => i.text())).toEqual(['label.no-role', 'Reviewer', 'Architect'])
    expect(items[1].attributes('aria-checked')).toBe('true')

    await items[2].trigger('click')
    expect(setRole).toHaveBeenCalledWith('architect')
    expect(wrapper.find('[data-testid="role-menu"]').exists()).toBe(false)
  })

  it('can clear the role, and treats picking the current one as a no-op', async () => {
    const setRole = vi.fn()
    wrapper = mountPane({ roleKey: 'reviewer', setRole })
    await openRoleMenu(wrapper)
    await wrapper.get('[data-role-key="reviewer"]').trigger('click')
    expect(setRole).not.toHaveBeenCalled()

    await openRoleMenu(wrapper)
    await wrapper.get('[data-role-key=""]').trigger('click')
    expect(setRole).toHaveBeenCalledWith('')
  })

  it('closes on a click outside the menu', async () => {
    wrapper = mountPane({ roleKey: '', setRole: vi.fn() })
    await openRoleMenu(wrapper)
    expect(wrapper.find('[data-testid="role-menu"]').exists()).toBe(true)
    document.dispatchEvent(new MouseEvent('mousedown'))
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="role-menu"]').exists()).toBe(false)
  })
})
