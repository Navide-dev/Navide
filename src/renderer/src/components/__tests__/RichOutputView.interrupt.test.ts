// @vitest-environment happy-dom
// W4: interrupting from the Formatted view does what Terminal does — Esc and
// Ctrl+C type the same bytes, the Stop button is the sidebar's STOP.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import RichOutputView from '../RichOutputView.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'
import { interruptKeyBytes } from '../../lib/richInterruptKeys'

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

function bridge(status: string) {
  const displayStatus = ref(status)
  const b = {
    paneId: 'p1',
    agentKey: ref('claude'),
    displayStatus,
    typeKeys: vi.fn(),
    typeNewline: vi.fn(),
    insertText: vi.fn(() => true),
    interrupt: vi.fn(async () => true),
    stop: vi.fn(),
    draftText: () => '',
    readScreenTail: () => '',
    readVisibleScreen: () => '',
    readStyledScreen: () => [],
    onScreenChange: () => () => {},
    cursorKeysApplication: () => false,
    fontSize: ref(13),
    saveClipboardImage: vi.fn(async () => null),
    drop: vi.fn(async () => {}),
    contextMenu: vi.fn(),
    openPath: vi.fn(),
    focusTerminal: vi.fn(),
  } satisfies PaneInputBridge
  return { b, displayStatus }
}

function view(status: string) {
  const { b, displayStatus } = bridge(status)
  wrapper = mount(RichOutputView, {
    props: { turns: [] },
    global: { plugins: [i18n], provide: { [paneInputKey as symbol]: b } },
    attachTo: document.body,
  })
  return { w: wrapper, b, displayStatus }
}

const key = (init: KeyboardEventInit) => new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init })

describe('interruptKeyBytes', () => {
  it('maps Esc and Ctrl+C to the bytes the terminal sends', () => {
    expect(interruptKeyBytes(key({ key: 'Escape' }))).toBe('\x1b')
    expect(interruptKeyBytes(key({ key: 'c', ctrlKey: true }))).toBe('\x03')
    expect(interruptKeyBytes(key({ key: 'C', ctrlKey: true }))).toBe('\x03')
  })

  it('leaves copy, other chords, IME and handled keys alone', () => {
    expect(interruptKeyBytes(key({ key: 'c', metaKey: true }))).toBeNull()
    expect(interruptKeyBytes(key({ key: 'c', ctrlKey: true, shiftKey: true }))).toBeNull()
    expect(interruptKeyBytes(key({ key: 'Escape', altKey: true }))).toBeNull()
    expect(interruptKeyBytes(key({ key: 'a' }))).toBeNull()
    expect(interruptKeyBytes(key({ key: 'Escape', isComposing: true }))).toBeNull()
    const handled = key({ key: 'Escape' })
    handled.preventDefault()
    expect(interruptKeyBytes(handled)).toBeNull()
  })
})

describe('RichOutputView interrupt', () => {
  it('types Esc and Ctrl+C into the terminal, whatever the status', () => {
    const { w, b } = view('idle')
    const root = w.find('[data-testid="rich-view"]').element as HTMLElement
    expect(root.getAttribute('tabindex')).toBe('-1')
    const esc = key({ key: 'Escape' })
    root.dispatchEvent(esc)
    root.dispatchEvent(key({ key: 'c', ctrlKey: true }))
    expect(b.typeKeys.mock.calls).toEqual([['\x1b'], ['\x03']])
    expect(esc.defaultPrevented).toBe(true)
    expect(b.interrupt).not.toHaveBeenCalled()
  })

  it('reaches keys pressed on a control inside the view', () => {
    const { w, b } = view('running')
    ;(w.find('[data-testid="rich-interrupt-stop"]').element as HTMLElement).dispatchEvent(key({ key: 'Escape' }))
    expect(b.typeKeys).toHaveBeenCalledWith('\x1b')
  })

  it('sends Esc once when the input box has it: the composer forwards it itself', () => {
    const { w, b } = view('running')
    const box = w.find('[data-testid="rich-composer"] textarea').element as HTMLElement
    box.dispatchEvent(key({ key: 'Escape' }))
    box.dispatchEvent(key({ key: 'c', ctrlKey: true }))
    const sent = b.typeKeys.mock.calls.map((c) => c[0]).filter((k) => k === '\x1b' || k === '\x03')
    expect(sent).toEqual(['\x1b', '\x03'])
  })

  it('shows the Stop bar only while running, and Stop is the sidebar STOP', async () => {
    const { w, b, displayStatus } = view('idle')
    expect(w.find('[data-testid="rich-interrupt"]').exists()).toBe(false)
    displayStatus.value = 'running'
    await nextTick()
    expect(w.find('[data-testid="rich-interrupt"]').text()).toContain('Esc to interrupt')
    await w.find('[data-testid="rich-interrupt-stop"]').trigger('click')
    expect(b.stop).toHaveBeenCalledTimes(1)
    expect(b.interrupt).not.toHaveBeenCalled()
    displayStatus.value = 'awaiting'
    await nextTick()
    expect(w.find('[data-testid="rich-interrupt"]').exists()).toBe(false)
  })

  it('still takes drops alongside its keys: a plan goes to the terminal drop handler', async () => {
    const { w, b } = view('idle')
    const root = w.find('[data-testid="rich-view"]')
    const dataTransfer = { types: ['application/x-plan-ref'], getData: () => '' }
    const over = new Event('dragover', { bubbles: true, cancelable: true })
    Object.defineProperty(over, 'dataTransfer', { value: dataTransfer })
    root.element.dispatchEvent(over)
    await nextTick()
    expect(root.classes()).toContain('drag-over')
    const drop = new Event('drop', { bubbles: true, cancelable: true })
    Object.defineProperty(drop, 'dataTransfer', { value: dataTransfer })
    root.element.dispatchEvent(drop)
    await nextTick()
    expect(root.classes()).not.toContain('drag-over')
    expect(b.drop).toHaveBeenCalledTimes(1)
    root.element.dispatchEvent(key({ key: 'Escape' }))
    expect(b.typeKeys).toHaveBeenCalledWith('\x1b')
  })

  it('does nothing without a pane bridge', () => {
    wrapper = mount(RichOutputView, { props: { turns: [] }, global: { plugins: [i18n] }, attachTo: document.body })
    expect(wrapper.find('[data-testid="rich-interrupt"]').exists()).toBe(false)
    wrapper.find('[data-testid="rich-view"]').element.dispatchEvent(key({ key: 'Escape' }))
  })
})
