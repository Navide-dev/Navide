// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import type { Ref } from 'vue'
import TerminalPane from '../TerminalPane.vue'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'
import { i18n } from '@navide/plugin-ui/foundation'

// The narrow CLI header folds its controls behind "…", which opens them as a
// floating menu (Teleported to body) so the header stays one row. Container
// queries do the hiding (no layout in happy-dom), so this covers the button
// and the menu: aria, keyboard, actions, and closing.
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

function mountPane(props: Record<string, unknown>, plugins: unknown[] = []): VueWrapper {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  return mount(TerminalPane as any, {
    attachTo: document.body,
    props: {
      paneId: 'pane-1',
      title: 'Claude',
      terminalPort: createTerminalDockStub(),
      cliProfiles: {},
      ...props,
    },
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    global: { mocks: { $t: (key: string) => key }, plugins: plugins as any[] }
  })
}

describe('TerminalPane – header "…" menu', () => {
  let wrapper: VueWrapper

  afterEach(() => {
    wrapper.unmount()
    document.body.innerHTML = ''
  })

  const menu = () => document.querySelector<HTMLElement>('[data-testid="header-more-menu"]')

  it('opens a menu with the folded controls, focused on the first item', async () => {
    wrapper = mountPane({ agentKey: 'claude', muted: true, readbackAvailable: true, askSeveral: () => {} })
    const more = wrapper.find('[data-testid="header-more-badges"]')
    expect(more.attributes('aria-haspopup')).toBe('menu')
    expect(more.attributes('aria-expanded')).toBe('false')
    expect((wrapper.vm as unknown as { cliFoldedBadges: number }).cliFoldedBadges).toBe(5)

    await more.trigger('click')
    await new Promise((r) => setTimeout(r, 0))
    const m = menu()
    expect(m?.getAttribute('role')).toBe('menu')
    expect(m?.id).toBe(more.attributes('aria-controls'))
    expect(more.attributes('aria-expanded')).toBe('true')
    expect(m?.querySelector('[data-testid="more-menu-loop"]')).not.toBeNull()
    expect(m?.querySelector('[data-testid="more-menu-ask-several"]')).not.toBeNull()
    expect(m?.querySelector('[data-testid="more-menu-readback"]')?.getAttribute('role')).toBe('menuitemcheckbox')
    expect(m?.querySelector('[data-testid="more-menu-mute"]')?.getAttribute('aria-checked')).toBe('true')
    expect(document.activeElement).toBe(m?.querySelector('[role^="menuitem"]'))
    expect(wrapper.find('.pane').classes()).not.toContain('header-badges-open')
  })

  it('moves focus with the arrow keys and closes on Escape back to "…"', async () => {
    wrapper = mountPane({ agentKey: 'claude', askSeveral: () => {} })
    await wrapper.find('[data-testid="header-more-badges"]').trigger('click')
    await new Promise((r) => setTimeout(r, 0))
    const items = [...menu()!.querySelectorAll<HTMLElement>('[role^="menuitem"]:not([disabled])')]
    menu()!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    expect(document.activeElement).toBe(items[1])
    menu()!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
    menu()!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
    expect(document.activeElement).toBe(items[items.length - 1])
    menu()!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await wrapper.vm.$nextTick()
    expect(menu()).toBeNull()
    expect(document.activeElement).toBe(wrapper.find('[data-testid="header-more-badges"]').element)
  })

  it('runs the picked control and closes', async () => {
    const askSeveral = vi.fn()
    wrapper = mountPane({ agentKey: 'claude', muted: true, askSeveral })
    await wrapper.find('[data-testid="header-more-badges"]').trigger('click')
    menu()!.querySelector<HTMLElement>('[data-testid="more-menu-ask-several"]')!.click()
    await wrapper.vm.$nextTick()
    expect(askSeveral).toHaveBeenCalledOnce()
    expect(menu()).toBeNull()

    await wrapper.find('[data-testid="header-more-badges"]').trigger('click')
    menu()!.querySelector<HTMLElement>('[data-testid="more-menu-mute"]')!.click()
    await wrapper.find('[data-testid="header-more-badges"]').trigger('click')
    menu()!.querySelector<HTMLElement>('[data-testid="more-menu-loop"]')!.click()
    expect(wrapper.emitted('toggle-mute')).toHaveLength(1)
    expect(wrapper.emitted('toggle-loop')).toHaveLength(1)
    expect(wrapper.emitted('set-focus')).toBeUndefined()
  })

  it('closes on a mousedown outside the menu', async () => {
    wrapper = mountPane({ agentKey: 'claude' })
    await wrapper.find('[data-testid="header-more-badges"]').trigger('click')
    expect(menu()).not.toBeNull()
    document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    await wrapper.vm.$nextTick()
    expect(menu()).toBeNull()
  })

  it('names the routing chip in the "…" tip once it drops its CLI or leaves the row, never the pane name', async () => {
    const routing = { category: 'Write code', layer: 'global', rank: 2, skipped: [], overridden: [], agent: 'goose' }
    wrapper = mountPane({ agentKey: 'goose', routing }, [i18n])  // the chip translates its tooltip
    const more = wrapper.get('[data-testid="header-more-badges"]')
    const row = more.element.parentElement!
    const chip = wrapper.get('[data-testid="routing-pane-chip"]').element as HTMLElement
    const cliPart = chip.querySelector('.routing-chip-cli') as HTMLElement
    const shown = [{ top: 0, left: 0, right: 10, bottom: 10 }] as unknown as DOMRectList
    // Everything in the row is laid out and fits; only what a test hides is not.
    row.getBoundingClientRect = () => ({ top: 0, bottom: 20, left: 0, right: 500 }) as DOMRect
    for (const el of [...row.querySelectorAll<HTMLElement>('*')]) el.getClientRects = () => shown
    const tip = () => (wrapper.vm as unknown as { hiddenBadgeText: string }).hiddenBadgeText

    await more.trigger('mouseenter')
    expect(tip()).toBe('')

    // Category only: the CLI part is not displayed.
    cliPart.getClientRects = () => [] as unknown as DOMRectList
    await more.trigger('mouseenter')
    expect(tip()).toBe('Write code → Goose (AAIF)')

    // Out of the row entirely.
    chip.getClientRects = () => [] as unknown as DOMRectList
    await more.trigger('mouseenter')
    expect(tip()).toBe('Write code → Goose (AAIF)')
    expect(tip()).not.toContain('Claude')
  })

  it('is absent when there is nothing to fold', () => {
    mockTerminal.displayStatus.value = 'exited'
    wrapper = mountPane({ agentKey: 'terminal' })
    expect(wrapper.find('[data-testid="header-more-badges"]').exists()).toBe(false)
    mockTerminal.displayStatus.value = 'idle'
  })
})
