// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import type { ScreenRow } from '@navide/terminal'
import RichLiveStrip from '../RichLiveStrip.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'
import { claimLiveScreen } from '../../lib/richLiveScreen'

// The live screen: the terminal screen as drawn, shown only while the CLI
// needs the person (a question, a menu, an error or exit screen).

const IDLE = ['⏺ Done.', '', '> ', '  ? for shortcuts'].join('\n')
const MENU = ['Select model', '❯ 1. Default', '  2. Opus', '', 'Enter to confirm · Esc to exit'].join('\n')

const rowsOf = (text: string): ScreenRow[] =>
  text.split('\n').map((t) => ({ sig: t, runs: t ? [{ text: t, style: '' }] : [] }))

function makeBridge(status = 'idle') {
  const state = { screen: IDLE, app: false, listeners: [] as Array<() => void> }
  const displayStatus = ref(status)
  const bridge = {
    paneId: 'pane-1',
    agentKey: ref('claude'),
    displayStatus,
    fontSize: ref(14),
    typeKeys: vi.fn(),
    typeNewline: vi.fn(),
    insertText: vi.fn(() => true),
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
    await nextTick()
  }
  return { bridge, state, displayStatus, paint }
}

let wrapper: VueWrapper | null = null
function mountStrip(bridge: PaneInputBridge): VueWrapper {
  wrapper = mount(RichLiveStrip, { global: { plugins: [i18n], provide: { [paneInputKey as symbol]: bridge } } })
  return wrapper
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.useRealTimers()
})

const strip = (w: VueWrapper) => w.find('[data-testid="rich-live"][data-open="true"]')

describe('RichLiveStrip', () => {
  it('stays away on a resting idle screen and while the CLI works', async () => {
    const { bridge, displayStatus, paint } = makeBridge('idle')
    const w = mountStrip(bridge)
    await nextTick()
    expect(w.find('[data-testid="rich-live"]').exists()).toBe(false)
    displayStatus.value = 'running'
    await paint('✻ Thinking… (3s · esc to interrupt)')
    expect(w.find('[data-testid="rich-live"]').exists()).toBe(false)
    displayStatus.value = 'starting'
    await paint(MENU)
    expect(w.find('[data-testid="rich-live"]').exists()).toBe(false)
  })

  it('stays away while the CLI asks something: the prompt card answers it', async () => {
    const { bridge, paint } = makeBridge('awaiting')
    const w = mountStrip(bridge)
    await paint('Do you want to proceed?\n❯ 1. Yes\n  2. No')
    expect(w.find('[data-testid="rich-live"]').exists()).toBe(false)
  })

  it('shows the screen of a CLI that stopped, and updates with each paint', async () => {
    const { bridge, paint } = makeBridge('exited')
    const w = mountStrip(bridge)
    await nextTick()
    expect(strip(w).text()).toContain('? for shortcuts')
    await paint('Session ended.\n$ ')
    expect(w.find('[data-testid="rich-live-screen"]').text()).toContain('Session ended.')
  })

  it('shows what appears on an idle screen (a /model menu) and hides on dismiss', async () => {
    const { bridge, paint } = makeBridge('idle')
    const w = mountStrip(bridge)
    vi.advanceTimersByTime(4000)
    await paint(MENU)
    expect(strip(w).exists()).toBe(true)
    expect(strip(w).text()).toContain('❯ 1. Default')
    await w.find('[data-testid="rich-live-dismiss"]').trigger('click')
    expect(strip(w).exists()).toBe(false)
    await paint(MENU.replace('❯ 1. Default', '  1. Default').replace('  2. Opus', '❯ 2. Opus'))
    expect(strip(w).exists()).toBe(true)
  })

  it('stays away when the screen changes after a turn ends: the reply is in the transcript', async () => {
    const { bridge, displayStatus, paint } = makeBridge('running')
    const w = mountStrip(bridge)
    displayStatus.value = 'idle'
    await nextTick()
    await paint(IDLE + '\n  ctx 12%')
    vi.advanceTimersByTime(700)
    await nextTick()
    expect(strip(w).exists()).toBe(false)
  })

  it('keeps an error screen up', async () => {
    const { bridge, displayStatus, paint } = makeBridge('running')
    const w = mountStrip(bridge)
    displayStatus.value = 'error'
    await paint('API Error: 529 overloaded')
    expect(strip(w).text()).toContain('API Error: 529 overloaded')
    expect(w.find('[data-testid="rich-live-dismiss"]').exists()).toBe(false)
  })

  it('types keys into the CLI as the terminal does', async () => {
    const { bridge, state } = makeBridge('error')
    const w = mountStrip(bridge)
    await nextTick()
    const screen = w.find('[data-testid="rich-live-screen"]')
    await screen.trigger('keydown', { key: 'ArrowDown' })
    await screen.trigger('keydown', { key: 'Enter' })
    await screen.trigger('keydown', { key: '2' })
    await screen.trigger('keydown', { key: 'Tab', shiftKey: true })
    state.app = true
    await screen.trigger('keydown', { key: 'ArrowUp' })
    await screen.trigger('keydown', { key: 'c', metaKey: true })
    expect((bridge.typeKeys as ReturnType<typeof vi.fn>).mock.calls.map((c) => c[0])).toEqual(['\x1b[B', '\r', '2', '\x1b[Z', '\x1bOA'])
  })

  it('sends ⌃C as the terminal does, and keeps it from the view-level interrupt key', async () => {
    const { bridge } = makeBridge('error')
    const w = mountStrip(bridge)
    await nextTick()
    const outer = vi.fn()
    w.element.parentElement?.addEventListener('keydown', outer)
    const screen = w.find('[data-testid="rich-live-screen"]')
    await screen.trigger('keydown', { key: 'c', code: 'KeyC', ctrlKey: true })
    await screen.trigger('keydown', { key: '1', code: 'Digit1', ctrlKey: true })
    expect((bridge.typeKeys as ReturnType<typeof vi.fn>).mock.calls.map((c) => c[0])).toEqual(['\x03'])
    // ⌃C stopped at the strip; Ctrl+1 passed on to the App.
    expect(outer).toHaveBeenCalledTimes(1)
    await screen.trigger('keydown', { key: 'Enter', shiftKey: true })
    expect(bridge.typeNewline).toHaveBeenCalledTimes(1)
  })

  it('pastes through the terminal paste path', async () => {
    const { bridge } = makeBridge('error')
    const w = mountStrip(bridge)
    await nextTick()
    const e = new Event('paste', { bubbles: true, cancelable: true }) as ClipboardEvent
    Object.defineProperty(e, 'clipboardData', { value: { getData: () => 'hello' } })
    w.find('[data-testid="rich-live-screen"]').element.dispatchEvent(e)
    expect(bridge.insertText).toHaveBeenCalledWith('hello')
  })

  it('opens for a menu on the idle screen even when it was there at rest', async () => {
    const { bridge, state } = makeBridge('idle')
    state.screen = ['Select model', '', '❯ 1. Default', '  2. Opus', '  3. Haiku', '', 'Enter to confirm · Esc to exit'].join('\n')
    const w = mountStrip(bridge)
    await nextTick()
    expect(strip(w).exists()).toBe(true)
  })

  it('keeps the bottom of the screen (the CLI\'s queued messages) in view', async () => {
    const { bridge, paint } = makeBridge('error')
    const w = mountStrip(bridge)
    await nextTick()
    const rows = Array.from({ length: 40 }, (_, i) => `line ${i}`)
    await paint([...rows, '✻ Working…', '  ⎿ queued: also run the linter', '> '].join('\n'))
    await nextTick()
    const el = w.find('[data-testid="rich-live-screen"]').element as HTMLElement
    expect(el.textContent).toContain('queued: also run the linter')
    expect(el.scrollTop).toBe(el.scrollHeight)
  })

  it('folds while the prompt card shows the same screen raw', async () => {
    const { bridge } = makeBridge('error')
    const w = mountStrip(bridge)
    await nextTick()
    expect(strip(w).exists()).toBe(true)
    const release = claimLiveScreen('pane-1')
    await nextTick()
    expect(w.find('[data-testid="rich-live"]').exists()).toBe(false)
    const other = claimLiveScreen('pane-2')
    release()
    release()
    await nextTick()
    expect(strip(w).exists()).toBe(true)
    other()
  })

  it('sizes the window to whole rows, so the top visible row is never cut', async () => {
    const { bridge } = makeBridge('error')
    const w = mountStrip(bridge)
    await nextTick()
    const el = w.find('[data-testid="rich-live-screen"]').element as HTMLElement
    // 14px × 1.2 → 17px rows on a whole-pixel grid; 10 rows, no vertical padding.
    expect(el.style.lineHeight).toBe('17px')
    expect(el.style.getPropertyValue('--rich-live-row')).toBe('17px')
    expect(el.style.maxHeight).toBe('170px')
  })

  it('pastes a screenshot as the terminal does: saved, then its path', async () => {
    const { bridge } = makeBridge('error')
    ;(bridge as unknown as { saveClipboardImage: unknown }).saveClipboardImage = vi.fn(async () => '/data/clip-1.png')
    const w = mountStrip(bridge)
    await nextTick()
    const file = new File([new Uint8Array([1])], 'shot.png', { type: 'image/png' })
    const e = new Event('paste', { bubbles: true, cancelable: true }) as ClipboardEvent
    Object.defineProperty(e, 'clipboardData', {
      value: { getData: () => '', items: [{ kind: 'file', type: 'image/png', getAsFile: () => file }], files: [file], types: ['Files'] },
    })
    w.find('[data-testid="rich-live-screen"]').element.dispatchEvent(e)
    await vi.waitFor(() => expect(bridge.insertText).toHaveBeenCalledWith('/data/clip-1.png'))
  })

  it('stops listening when unmounted', () => {
    const { bridge, state } = makeBridge('running')
    mountStrip(bridge).unmount()
    wrapper = null
    expect(state.listeners).toHaveLength(0)
  })
})
