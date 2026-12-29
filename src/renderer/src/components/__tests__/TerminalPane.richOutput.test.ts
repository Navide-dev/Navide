// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { richPaneState } from '../../lib/richPaneState'
import { nextTick } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'
import TerminalPane from '../TerminalPane.vue'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'
import { createRichTurns, richTurnsKey } from '../../composables/useRichTurns'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'
import RichOutputView from '../RichOutputView.vue'
import { i18n } from '@navide/plugin-ui/foundation'

// The "Terminal | Formatted" toggle: the formatted view is laid over the
// terminal, which stays mounted and is never cleared. Same useTerminal mock
// as TerminalPane.bypassBadge.test.ts.

const terminalMocks = vi.hoisted(() => ({
  clear: vi.fn(), fit: vi.fn(), typeKeys: vi.fn(), typeNewline: vi.fn(), insertText: vi.fn(() => true),
  interrupt: vi.fn(async () => true), draftText: vi.fn(() => 'half typed'), readScreenTail: vi.fn(() => 'tail'),
  readVisibleScreen: vi.fn(() => 'screen'), readVisibleLines: vi.fn(() => ['screen']), focus: vi.fn(),
  readBufferLines: vi.fn((): { row: number; text: string }[] => []),
  viewport: vi.fn(() => ({ top: 0, atBottom: true })),
  scrollToRow: vi.fn(), scrollToBottom: vi.fn(),
  readStyledScreenRows: vi.fn(() => []), onScreenChange: vi.fn(() => () => {}), cursorKeysApplication: vi.fn(() => false),
}))

vi.mock('@navide/terminal', async (importOriginal) => {
  const { ref } = await import('vue')
  const actual = await importOriginal<typeof import('@navide/terminal')>()
  return {
    ...actual,
    useTerminal: () => ({
      mount: vi.fn(),
      clear: terminalMocks.clear,
      fit: terminalMocks.fit,
      typeKeys: terminalMocks.typeKeys,
      typeNewline: terminalMocks.typeNewline,
      insertText: terminalMocks.insertText,
      interrupt: terminalMocks.interrupt,
      draftText: terminalMocks.draftText,
      readScreenTail: terminalMocks.readScreenTail,
      readVisibleScreen: terminalMocks.readVisibleScreen,
      readVisibleLines: terminalMocks.readVisibleLines,
      readStyledScreenRows: terminalMocks.readStyledScreenRows,
      onScreenChange: terminalMocks.onScreenChange,
      cursorKeysApplication: terminalMocks.cursorKeysApplication,
      focus: terminalMocks.focus,
      readBufferLines: terminalMocks.readBufferLines,
      viewport: terminalMocks.viewport,
      scrollToRow: terminalMocks.scrollToRow,
      scrollToBottom: terminalMocks.scrollToBottom,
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

type Handler = (payload: unknown) => void

function makeStore(accepts: (paneId: string) => boolean = (id) => id === 'pane-1') {
  const handlers: Handler[] = []
  const store = createRichTurns(
    { on: ((event: string, h: Handler) => { if (event === 'agent.activity') handlers.push(h) }) as never },
    { accepts }
  )
  return { store, emit: (p: unknown) => handlers.forEach((h) => h(p)) }
}

function mountPane(props: Record<string, unknown>, made = makeStore()): { wrapper: VueWrapper; emit: Handler; store: ReturnType<typeof createRichTurns> } {
  const richTurns = made.store
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const wrapper = mount(TerminalPane as any, {
    props: { paneId: 'pane-1', title: 'Claude', terminalPort: createTerminalDockStub(), cliProfiles: {}, ...props },
    global: { plugins: [i18n], mocks: { $t: (key: string) => key }, provide: { [richTurnsKey as symbol]: richTurns } }
  })
  return { wrapper, emit: made.emit, store: made.store }
}

describe('TerminalPane – rich output toggle', () => {
  let wrapper: VueWrapper

  afterEach(() => {
    wrapper.unmount()
    richPaneState.forget('pane-1')
  })

  it('starts on the terminal and lays the formatted view over it', async () => {
    const pane = mountPane({ agentKey: 'claude' })
    wrapper = pane.wrapper
    expect(wrapper.find('[data-testid="rich-toggle-terminal"]').attributes('aria-pressed')).toBe('true')
    expect(wrapper.find('[data-testid="rich-output"]').exists()).toBe(false)

    pane.emit({ pane_id: 'pane-1', event_type: 'turn_complete', text: 'All **done**' })
    await wrapper.find('[data-testid="rich-toggle-rich"]').trigger('click')
    expect(wrapper.find('[data-testid="rich-output"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="rich-reply"]').text()).toContain('done')
    // The terminal stays mounted underneath, untouched.
    expect(wrapper.find('.xterm-host').exists()).toBe(true)

    await wrapper.find('[data-testid="rich-toggle-terminal"]').trigger('click')
    expect(wrapper.find('[data-testid="rich-output"]').exists()).toBe(false)
    expect(terminalMocks.clear).not.toHaveBeenCalled()
    expect(terminalMocks.fit).not.toHaveBeenCalled()
  })

  it('gives the formatted view this terminal\'s own input paths', async () => {
    const showContextMenu = vi.fn()
    const saveClipboardImage = vi.fn(async () => '/data/clip.png')
    const stopPane = vi.fn()
    const pane = mountPane({ agentKey: 'claude', stopPane, terminalPort: { ...createTerminalDockStub(), showContextMenu, saveClipboardImage } })
    wrapper = pane.wrapper
    await wrapper.find('[data-testid="rich-toggle-rich"]').trigger('click')
    const view = wrapper.findComponent(RichOutputView)
    const bridge = (view.vm.$ as unknown as { provides: Record<symbol, PaneInputBridge> }).provides[paneInputKey as symbol]
    expect(bridge.paneId).toBe('pane-1')
    expect(bridge.agentKey.value).toBe('claude')
    expect(bridge.displayStatus.value).toBe('running')
    bridge.typeKeys('\x1b')
    expect(terminalMocks.typeKeys).toHaveBeenCalledWith('\x1b')
    bridge.typeNewline()
    expect(terminalMocks.typeNewline).toHaveBeenCalled()
    expect(bridge.insertText('hi', { submit: true })).toBe(true)
    expect(terminalMocks.insertText).toHaveBeenCalledWith('hi', { submit: true })
    await bridge.interrupt()
    expect(terminalMocks.interrupt).toHaveBeenCalled()
    // STOP in the view is the sidebar's: App.vue passes it in as stopPane.
    bridge.stop()
    expect(stopPane).toHaveBeenCalledTimes(1)
    expect(bridge.draftText()).toBe('half typed')
    expect(bridge.readScreenTail(30)).toBe('tail')
    expect(terminalMocks.readScreenTail).toHaveBeenCalledWith(30)
    expect(bridge.readVisibleScreen()).toBe('screen')
    bridge.contextMenu('picked text')
    expect(showContextMenu).toHaveBeenCalledWith('picked text')
    bridge.focusTerminal()
    expect(terminalMocks.focus).toHaveBeenCalled()
    const image = new File(['x'], 'x.png', { type: 'image/png' })
    expect(await bridge.saveClipboardImage(image)).toBe('/data/clip.png')
    expect(saveClipboardImage).toHaveBeenCalledWith(image)
    // The dock the interactive parts mount in sits under the transcript.
    expect(wrapper.find('[data-testid="rich-view"] > [data-testid="rich-dock"]').exists()).toBe(true)
  })

  it('keeps the reader on the same turn across a switch', async () => {
    const pane = mountPane({ agentKey: 'claude' })
    wrapper = pane.wrapper
    for (const ask of ['first ask', 'second ask', 'third ask']) {
      pane.emit({ pane_id: 'pane-1', event_type: 'agent_active', detail: 'user', text: ask })
      pane.emit({ pane_id: 'pane-1', event_type: 'turn_complete', text: `${ask} reply` })
    }
    terminalMocks.readBufferLines.mockReturnValue([
      { row: 0, text: '> first ask' }, { row: 30, text: '> second ask' }, { row: 60, text: '> third ask' },
    ])
    const ids = pane.store.turnsFor('pane-1').map((t) => t.id)
    // Each turn 100px tall, stacked in order.
    const offset = vi.spyOn(HTMLElement.prototype, 'offsetTop', 'get').mockImplementation(function (this: HTMLElement) {
      return this.dataset.turnId ? ids.indexOf(Number(this.dataset.turnId)) * 100 : 0
    })
    const height = vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(100)
    // The terminal is scrolled up into the second turn.
    terminalMocks.viewport.mockReturnValue({ top: 42, atBottom: false })
    await wrapper.find('[data-testid="rich-toggle-rich"]').trigger('click')
    const view = wrapper.findComponent(RichOutputView)
    expect(view.props('anchorTurnId')).toBe(ids[1])
    await nextTick()
    const scroller = wrapper.find('[data-testid="rich-output"]').element as HTMLElement
    expect(scroller.scrollTop).toBe(100)
    // Back to the terminal from the first turn: it scrolls to that turn's row.
    scroller.scrollTop = 0
    await wrapper.find('[data-testid="rich-toggle-terminal"]').trigger('click')
    expect(terminalMocks.scrollToRow).toHaveBeenCalledWith(0)
    offset.mockRestore()
    height.mockRestore()
    // At the bottom on either side, it stays at the bottom.
    terminalMocks.viewport.mockReturnValue({ top: 60, atBottom: true })
    await wrapper.find('[data-testid="rich-toggle-rich"]').trigger('click')
    expect(wrapper.findComponent(RichOutputView).props('anchorTurnId')).toBeNull()
    await wrapper.find('[data-testid="rich-toggle-terminal"]').trigger('click')
    expect(terminalMocks.scrollToBottom).toHaveBeenCalled()
    expect(terminalMocks.clear).not.toHaveBeenCalled()
  })

  it('updates an open view as the pane\'s turn goes on', async () => {
    const pane = mountPane({ agentKey: 'claude' })
    wrapper = pane.wrapper
    await wrapper.find('[data-testid="rich-toggle-rich"]').trigger('click')
    pane.emit({ pane_id: 'pane-1', event_type: 'agent_active', detail: 'user', text: 'first ask' })
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="rich-prompt"]').text()).toContain('first ask')
    pane.emit({ pane_id: 'pane-1', event_type: 'turn_complete', text: 'first reply' })
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="rich-reply"]').text()).toContain('first reply')
    pane.emit({ pane_id: 'pane-1', event_type: 'agent_active', detail: 'user', text: 'second ask' })
    pane.emit({ pane_id: 'pane-1', event_type: 'turn_complete', text: 'second reply' })
    await wrapper.vm.$nextTick()
    expect(wrapper.findAll('[data-testid="rich-reply"]').map((r) => r.text())).toEqual(['first reply', 'second reply'])
  })

  it('ignores turns of other panes', async () => {
    const pane = mountPane({ agentKey: 'codex' })
    wrapper = pane.wrapper
    pane.emit({ pane_id: 'pane-2', event_type: 'turn_complete', text: 'elsewhere' })
    await wrapper.find('[data-testid="rich-toggle-rich"]').trigger('click')
    // The mocked terminal is running: the progress card stands in for the empty note.
    expect(wrapper.find('[data-testid="rich-reply"]').exists()).toBe(false)
  })

  it('keeps nothing for a pane the window refuses (sign-in or not held)', async () => {
    const made = makeStore(() => false)
    const pane = mountPane({ agentKey: 'claude' }, made)
    wrapper = pane.wrapper
    pane.emit({ pane_id: 'pane-1', event_type: 'turn_complete', text: 'https://login.example/device?code=x' })
    await wrapper.find('[data-testid="rich-toggle-rich"]').trigger('click')
    // The mocked terminal is running: the progress card stands in for the empty note.
    expect(wrapper.find('[data-testid="rich-reply"]').exists()).toBe(false)
  })

  it('forgets a pane\'s turns and still shows the ones after', async () => {
    const pane = mountPane({ agentKey: 'claude' })
    wrapper = pane.wrapper
    pane.emit({ pane_id: 'pane-1', event_type: 'turn_complete', text: 'before' })
    await wrapper.find('[data-testid="rich-toggle-rich"]').trigger('click')
    expect(wrapper.find('[data-testid="rich-reply"]').text()).toContain('before')
    pane.store.forget('pane-1')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="rich-reply"]').exists()).toBe(false)
    pane.emit({ pane_id: 'pane-1', event_type: 'turn_complete', text: 'after' })
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="rich-reply"]').text()).toContain('after')
  })

  it('offers the toggle where no conversation log is read: Navide records those turns itself', () => {
    for (const props of [{ agentKey: 'kiro' }, { agentKey: 'claude', sshRemote: { host: 'h', cli: 'claude' } }]) {
      const pane = mountPane(props)
      const group = pane.wrapper.find('[data-testid="rich-toggle"]')
      expect(group.attributes('title')).toBeUndefined()
      expect(pane.wrapper.find('[data-testid="rich-toggle-rich"]').attributes('disabled')).toBeUndefined()
      pane.wrapper.unmount()
    }
    wrapper = mountPane({ agentKey: 'terminal' }).wrapper
    expect(wrapper.find('[data-testid="rich-toggle"]').exists()).toBe(false)
  })
})
