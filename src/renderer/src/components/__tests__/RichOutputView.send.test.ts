// @vitest-environment happy-dom
// The Send button at the end of the row under the Formatted input: Enter by
// mouse, there whether the CLI is idle or working.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import RichOutputView from '../RichOutputView.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

function view(status = 'idle') {
  const sent: string[] = []
  const continueAvailable = ref(false)
  const b = {
    paneId: 'p1',
    agentKey: ref('claude'),
    displayStatus: ref(status),
    typeKeys: vi.fn((d: string) => void sent.push(d)),
    answerKeys: vi.fn(),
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
    continueAvailable,
  } satisfies PaneInputBridge
  wrapper = mount(RichOutputView, {
    props: { turns: [] },
    global: { plugins: [i18n], provide: { [paneInputKey as symbol]: b } },
    attachTo: document.body,
  })
  return { w: wrapper, b, sent, continueAvailable }
}

const button = (w: VueWrapper) => w.get('[data-testid="rich-send"]')
const box = (w: VueWrapper) => w.get('textarea').element as HTMLTextAreaElement

async function type(w: VueWrapper, text: string) {
  box(w).dispatchEvent(new InputEvent('beforeinput', { inputType: 'insertText', data: text, cancelable: true }))
  await nextTick()
  await nextTick()
}

describe('RichOutputView – Send', () => {
  it.each(['idle', 'running'])('sends what Enter sends while the CLI is %s, and keeps the keyboard in the box', async (status) => {
    const byKey = view(status)
    await type(byKey.w, 'hello')
    box(byKey.w).dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true }))
    await nextTick()
    const expected = [...byKey.sent]
    expect(expected.at(-1)).toBe('\r')
    wrapper!.unmount()

    const { w, b, sent } = view(status)
    await type(w, 'hello')
    await button(w).trigger('click')
    expect(sent).toEqual(expected)
    expect(box(w).value).toBe('')
    expect(document.activeElement).toBe(box(w))
    expect(b.stop).not.toHaveBeenCalled()
  })

  it('is last in the row, after Stop while the CLI works', () => {
    const { w } = view('running')
    const row = [...w.get('.rich-meta').element.children]
    expect(row.at(-1)).toBe(button(w).element)
    expect(row.at(-2)).toBe(w.get('[data-testid="rich-interrupt-stop"]').element)
  })

  it('is disabled while the box is blank', async () => {
    const { w, sent } = view()
    expect(button(w).attributes('disabled')).toBeDefined()
    await type(w, ' ')
    expect(button(w).attributes('disabled')).toBeDefined()
    await type(w, 'hi')
    expect(button(w).attributes('disabled')).toBeUndefined()
    await button(w).trigger('click')
    expect(button(w).attributes('disabled')).toBeDefined()
    expect(sent.filter((k) => k === '\r')).toHaveLength(1)
  })

  it('is disabled once the CLI has exited', async () => {
    const { w, b } = view()
    await type(w, 'hi')
    b.displayStatus.value = 'exited'
    await nextTick()
    expect(button(w).attributes('disabled')).toBeDefined()
  })

  it('leaves room for the Continue button at the right end of the row while it shows', async () => {
    const { w, continueAvailable } = view()
    expect(w.get('.rich-meta').classes()).not.toContain('with-continue')
    continueAvailable.value = true
    await nextTick()
    expect(w.get('.rich-meta').classes()).toContain('with-continue')
  })

  it('has a label for screen readers', () => {
    const { w } = view()
    expect(button(w).text()).toContain('Send')
    expect(button(w).attributes('aria-label')).toBe('Send to the CLI')
  })
})
