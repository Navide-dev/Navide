// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import type { ScreenRow } from '@navide/terminal'
import RichScreenStatus from '../RichScreenStatus.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'

// What the Formatted view shows of the screen in the conversation: a stopped
// CLI's last lines, and a panel the CLI opened over its input line as a card
// the keyboard works in. Nothing while the CLI rests or works.

const RULE = '─'.repeat(30)
const IDLE = ['⏺ Done.', '', RULE, '> ', RULE, '  ? for shortcuts'].join('\n')
const MENU = ['Select model', '❯ 1. Default', '  2. Opus', '', 'Enter to confirm · Esc to exit'].join('\n')
const PANEL = [
  'Settings',
  'Configure Claude Code preferences',
  '',
  '  Auto-compact     true',
  '❯ Theme            Light',
  '  Output style     default',
  '',
  '↑/↓ to select · Enter/Space to change · Esc to close',
].join('\n')

const rowsOf = (text: string): ScreenRow[] =>
  text.split('\n').map((t) => ({ sig: t, runs: t ? [{ text: t, style: '' }] : [] }))

function makeBridge(status = 'idle') {
  const state = { screen: IDLE, draft: '', app: false, listeners: [] as Array<() => void> }
  const displayStatus = ref(status)
  const bridge = {
    paneId: 'pane-1',
    agentKey: ref('claude'),
    displayStatus,
    fontSize: ref(14),
    typeKeys: vi.fn(),
    typeNewline: vi.fn(),
    insertText: vi.fn(() => true),
    draftText: () => state.draft,
    readVisibleScreen: () => state.screen,
    readScreenTail: () => state.screen,
    readStyledScreen: () => rowsOf(state.screen),
    onScreenChange: (l: () => void) => { state.listeners.push(l); return () => { state.listeners = state.listeners.filter((x) => x !== l) } },
    cursorKeysApplication: () => state.app,
    focusTerminal: vi.fn(),
  } as unknown as PaneInputBridge
  const paint = async (screen: string): Promise<void> => {
    state.screen = screen
    state.listeners.forEach((l) => l())
    await vi.advanceTimersToNextFrame()
    await vi.advanceTimersToNextFrame()
    await nextTick()
  }
  return { bridge, state, displayStatus, paint }
}

let wrapper: VueWrapper | null = null
function mountStatus(bridge: PaneInputBridge): VueWrapper {
  wrapper = mount(RichScreenStatus, { global: { plugins: [i18n], provide: { [paneInputKey as symbol]: bridge } } })
  return wrapper
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.useRealTimers()
})

const card = (w: VueWrapper) => w.find('[data-testid="rich-screen-card"]')
const typed = (bridge: PaneInputBridge) => (bridge.typeKeys as ReturnType<typeof vi.fn>).mock.calls.map((c) => c[0])

async function openPanel() {
  const made = makeBridge('idle')
  const w = mountStatus(made.bridge)
  await nextTick()
  await made.paint(PANEL)
  return { ...made, w }
}

describe('RichScreenStatus', () => {
  it('shows nothing on a resting idle screen, while the CLI works or asks', async () => {
    const { bridge, displayStatus, paint } = makeBridge('idle')
    const w = mountStatus(bridge)
    await nextTick()
    expect(w.html()).not.toContain('rich-')
    displayStatus.value = 'running'
    await paint('✻ Working…')
    expect(w.html()).not.toContain('rich-')
    displayStatus.value = 'awaiting'
    await paint('Do you want to proceed?\n❯ 1. Yes\n  2. No')
    expect(w.html()).not.toContain('rich-')
  })

  it('shows a stopped CLI\'s last lines, its exit message among them, without its input box', async () => {
    const { bridge, paint } = makeBridge('exited')
    const w = mountStatus(bridge)
    await nextTick()
    await paint([...IDLE.split('\n'), '', 'Session ended.'].join('\n'))
    const exit = w.find('[data-testid="rich-exit"]')
    expect(exit.text()).toContain('Session ended.')
    expect(exit.text()).toContain('Done.')
    expect(exit.text()).not.toContain('? for shortcuts')
  })

  it('leaves a menu on the idle screen to the prompt card', async () => {
    const { bridge, paint } = makeBridge('idle')
    const w = mountStatus(bridge)
    await nextTick()
    await paint(MENU)
    expect(card(w).exists()).toBe(false)
  })

  it('shows a numbered menu that draws no cursor, which the prompt card leaves alone, as a card', async () => {
    const { bridge, paint } = makeBridge('idle')
    const w = mountStatus(bridge)
    await nextTick()
    await paint(MENU.replace('❯', ' '))
    expect(card(w).exists()).toBe(true)
  })

  it('shows no card for a numbered line being written in the input box', async () => {
    const { bridge, state, paint } = makeBridge('idle')
    const w = mountStatus(bridge)
    await nextTick()
    await paint(IDLE)
    state.draft = '1. Make it blue'
    await paint(IDLE.replace(/^(\s*(?:│\s*)?[❯>]) .*$/m, '$1 1. Make it blue'))
    expect(state.screen).toContain('1. Make it blue')
    expect(card(w).exists()).toBe(false)
  })

  it('shows no card for a numbered line longer than the terminal tracks', async () => {
    const { bridge, state, paint } = makeBridge('idle')
    const line = '1. Make the button blue, keep the hover colour as it is now, and leave the border, the shadow and the label alone'
    wrapper = mount(
      { components: { RichScreenStatus }, template: '<div class="pane"><div class="rich-view"><RichScreenStatus /><textarea data-testid="rich-composer-input"></textarea></div></div>' },
      { global: { plugins: [i18n], provide: { [paneInputKey as symbol]: bridge } } }
    )
    await nextTick()
    await paint(IDLE)
    ;(wrapper.find('textarea').element as HTMLTextAreaElement).value = line
    state.draft = line.slice(-100)
    await paint(IDLE.replace('> ', '> ' + line))
    expect(card(wrapper).exists()).toBe(false)
  })

  it('shows a panel the CLI opened over its input box as a card, and hides it when the box is back', async () => {
    const { w, paint } = await openPanel()
    expect(card(w).exists()).toBe(true)
    expect(card(w).text()).toContain('Configure Claude Code preferences')
    expect(card(w).text()).toContain('Theme')
    await paint(IDLE)
    expect(card(w).exists()).toBe(false)
  })

  it('takes a screen for a panel by the keys it lists at the bottom, even when it was open before the view', async () => {
    const { bridge, state } = makeBridge('idle')
    state.screen = PANEL
    const w = mountStatus(bridge)
    await nextTick()
    expect(card(w).exists()).toBe(true)
  })

  it('never takes a screen for a panel with no input box ever seen and no keys listed', async () => {
    const { bridge, state, paint } = makeBridge('idle')
    state.screen = 'output'
    const w = mountStatus(bridge)
    await nextTick()
    await paint(PANEL.split('\n').slice(0, -1).join('\n'))
    expect(card(w).exists()).toBe(false)
  })

  it('keeps columns fixed-width and the rest in the conversation\'s font', async () => {
    const { w } = await openPanel()
    const rows = card(w).findAll('[data-testid="rich-screen-row"]')
    const theme = rows.find((r) => r.text().includes('Theme'))
    const title = rows.find((r) => r.text() === 'Settings')
    expect(theme?.classes()).toContain('aligned')
    expect(title?.classes()).not.toContain('aligned')
  })

  it('types keys on the card into the CLI as the terminal does', async () => {
    const { w, bridge, state } = await openPanel()
    const el = card(w)
    await el.trigger('keydown', { key: 'ArrowDown' })
    await el.trigger('keydown', { key: 'Enter' })
    await el.trigger('keydown', { key: ' ' })
    await el.trigger('keydown', { key: 'Escape' })
    await el.trigger('keydown', { key: 'Tab', shiftKey: true })
    state.app = true
    await el.trigger('keydown', { key: 'ArrowUp' })
    await el.trigger('keydown', { key: 'c', metaKey: true })
    expect(typed(bridge)).toEqual(['\x1b[B', '\r', ' ', '\x1b', '\x1b[Z', '\x1bOA'])
  })

  it('sends ⌃C as the terminal does, keeping it from the view-level interrupt key', async () => {
    const { w, bridge } = await openPanel()
    const outer = vi.fn()
    w.element.parentElement?.addEventListener('keydown', outer)
    const el = card(w)
    await el.trigger('keydown', { key: 'c', code: 'KeyC', ctrlKey: true })
    await el.trigger('keydown', { key: '1', code: 'Digit1', ctrlKey: true })
    expect(typed(bridge)).toEqual(['\x03'])
    expect(outer).toHaveBeenCalledTimes(1)
    await el.trigger('keydown', { key: 'Enter', shiftKey: true })
    expect(bridge.typeNewline).toHaveBeenCalledTimes(1)
  })

  it('moves the CLI\'s cursor to an option row that is clicked, and sends nothing for any other row', async () => {
    const { w, bridge } = await openPanel()
    const rows = card(w).findAll('[data-testid="rich-screen-row"]')
    await rows.find((r) => r.text().includes('Output style'))!.trigger('click')
    await rows.find((r) => r.text().includes('Auto-compact'))!.trigger('click')
    await rows.find((r) => r.text() === 'Settings')!.trigger('click')
    expect(typed(bridge)).toEqual(['\x1b[B', '\x1b[A'])
  })

  it('sends a click to the CLI as a click on the same screen cell when the CLI takes the mouse', async () => {
    const { w, bridge } = await openPanel()
    const clickCell = vi.fn(() => true)
    ;(bridge as unknown as { clickCell: unknown }).clickCell = clickCell
    const rows = card(w).findAll('[data-testid="rich-screen-row"]')
    await rows.find((r) => r.text().includes('Output style'))!.trigger('click')
    // Row 5 of the screen; the click landed at the row's start.
    expect(clickCell).toHaveBeenCalledWith(5, 0)
    expect(typed(bridge)).toEqual([])
  })

  it('pastes text and screenshots through the terminal paste path', async () => {
    const { w, bridge } = await openPanel()
    ;(bridge as unknown as { saveClipboardImage: unknown }).saveClipboardImage = vi.fn(async () => '/data/clip-1.png')
    const text = new Event('paste', { bubbles: true, cancelable: true }) as ClipboardEvent
    Object.defineProperty(text, 'clipboardData', { value: { getData: () => 'hello' } })
    card(w).element.dispatchEvent(text)
    expect(bridge.insertText).toHaveBeenCalledWith('hello')
    const file = new File([new Uint8Array([1])], 'shot.png', { type: 'image/png' })
    const shot = new Event('paste', { bubbles: true, cancelable: true }) as ClipboardEvent
    Object.defineProperty(shot, 'clipboardData', {
      value: { getData: () => '', items: [{ kind: 'file', type: 'image/png', getAsFile: () => file }], files: [file], types: ['Files'] },
    })
    card(w).element.dispatchEvent(shot)
    await vi.waitFor(() => expect(bridge.insertText).toHaveBeenCalledWith('/data/clip-1.png'))
  })

  it('the card waits while a dialog covers the pane, and has the keyboard once it closes', async () => {
    const { bridge, paint } = makeBridge()
    wrapper = mount(
      { components: { RichScreenStatus }, template: '<div class="pane"><div class="rich-view"><RichScreenStatus /></div></div>' },
      { global: { plugins: [i18n], provide: { [paneInputKey as symbol]: bridge } }, attachTo: document.body },
    )
    await nextTick()
    const dialog = document.createElement('div')
    dialog.className = 'nv-modal-overlay'
    document.body.appendChild(dialog)
    await paint(PANEL)
    await vi.advanceTimersByTimeAsync(400)
    expect(card(wrapper).exists()).toBe(true)
    ;(document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    expect(typed(bridge)).toEqual([])
    dialog.remove()
    await vi.advanceTimersByTimeAsync(400)
    expect(document.activeElement).toBe(card(wrapper).element)
  })

  it('stops listening when unmounted', () => {
    const { bridge, state } = makeBridge('running')
    mountStatus(bridge).unmount()
    wrapper = null
    expect(state.listeners).toEqual([])
  })
})
