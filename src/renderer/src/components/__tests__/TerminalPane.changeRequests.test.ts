// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { nextTick } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import TerminalPane from '../TerminalPane.vue'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'

// Changes the pane's agent asked for show on top of the pane, beside the
// terminal host, never inside it. Same useTerminal mock as TerminalPane.bypassBadge.test.ts.

vi.mock('@navide/terminal', async (importOriginal) => {
  const { ref } = await import('vue')
  const actual = await importOriginal<typeof import('@navide/terminal')>()
  return {
    ...actual,
    useTerminal: () => ({
      mount: vi.fn(),
      stopIneffective: { value: false },
      pasteText: vi.fn(),
      updateXtermTheme: vi.fn(),
      setDisableStdin: vi.fn(),
      displayStatus: ref('running'),
      sessionId: { value: '' },
      isAltBuffer: ref(false)
    })
  }
})

const entry = (id: string) => ({
  request: {
    request_id: id, kind: 'scheduler.remove', status: 'pending', created_at: 0, expires_at: 0, items: [{ id: 'a' }],
    card: { en: { title: `ask ${id}`, lines: [], items: [{ id: 'a', lines: ['Nightly'] }] } },
  },
  selected: ['a'], expanded: true, busy: false, error: '',
})
const actions = { toggleItem: vi.fn(), toggleList: vi.fn(), decide: vi.fn(async () => {}) }

function mountPane(props: Record<string, unknown>): VueWrapper {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  return mount(TerminalPane as any, {
    props: { paneId: 'pane-1', title: 'Codex', terminalPort: createTerminalDockStub(), cliProfiles: {}, ...props },
    global: { plugins: [i18n], mocks: { $t: (key: string) => key } }
  })
}

describe('TerminalPane – change requests', () => {
  let wrapper: VueWrapper

  afterEach(() => wrapper.unmount())

  it('stacks the cards over the terminal, outside the terminal host', async () => {
    wrapper = mountPane({ changeRequests: [entry('r1'), entry('r2')], changeRequestActions: actions })
    const box = wrapper.get('[data-testid="pane-change-requests"]')
    expect(box.findAll('[data-testid="change-request-card"]').map((c) => c.attributes('data-request-id'))).toEqual(['r1', 'r2'])
    expect(wrapper.get('.xterm-host').find('[data-testid="change-request-card"]').exists()).toBe(false)
    await box.get('[data-act="approve"]').trigger('click')
    expect(actions.decide).toHaveBeenCalledWith('r1', true)
    await wrapper.setProps({ changeRequests: undefined })
    expect(wrapper.find('[data-testid="pane-change-requests"]').exists()).toBe(false)
  })

  it('starts the cards under the header, and lets them go up to the bottom of the name', async () => {
    vi.spyOn(HTMLElement.prototype, 'offsetTop', 'get').mockReturnValue(138)
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      return { top: 200, bottom: this.classList.contains('title') ? 221.4 : 338 } as DOMRect
    })
    wrapper = mountPane({ changeRequests: [entry('r1')], changeRequestActions: actions })
    await nextTick()
    await nextTick()
    const style = wrapper.get('[data-testid="pane-change-requests"]').attributes('style')
    expect(style).toContain('--change-top: 138px')
    expect(style).toContain('--change-name-bottom: 22px')
    vi.restoreAllMocks()
  })

  it('shows nothing without requests', () => {
    wrapper = mountPane({ changeRequests: [], changeRequestActions: actions })
    expect(wrapper.find('[data-testid="pane-change-requests"]').exists()).toBe(false)
  })
})
