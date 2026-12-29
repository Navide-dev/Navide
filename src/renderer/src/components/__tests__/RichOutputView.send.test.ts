// @vitest-environment happy-dom
// The Send button at the end of the row under the Formatted input: Enter by
// mouse, there whether the CLI is idle or working.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { i18n, useNotify } from '@navide/plugin-ui/foundation'
import RichOutputView from '../RichOutputView.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

/** Claude Code's input box, empty: what the screen shows between two turns. */
const BOX = ['────────────────────', '❯ ', '────────────────────', '  ? for shortcuts'].join('\n')

function view(status = 'idle', screen = BOX) {
  const sent: string[] = []
  const continueAvailable = ref(false)
  const b = {
    paneId: 'p1',
    agentKey: ref('claude'),
    displayStatus: ref(status),
    typeKeys: vi.fn((d: string) => void sent.push(d)),
    answerKeys: vi.fn(),
    typeNewline: vi.fn(),
    insertText: vi.fn((t: string, o?: { submit?: boolean; onSubmit?: (sent: boolean) => void }) => {
      sent.push(o?.submit ? `<SEND:${t}>` : `<PASTE:${t}>`)
      o?.onSubmit?.(true)
      return true
    }),
    interrupt: vi.fn(async () => true),
    stop: vi.fn(),
    draftText: () => '',
    readScreenTail: () => '',
    readVisibleScreen: () => screen,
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
  const ev = new InputEvent('beforeinput', { inputType: 'insertText', data: text, cancelable: true })
  box(w).dispatchEvent(ev)
  if (!ev.defaultPrevented) {
    // The edit the browser makes when the box leaves it alone.
    box(w).value += text
    box(w).dispatchEvent(new Event('input'))
  }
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
    expect(expected).toEqual(['<SEND:hello>'])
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
    expect(sent).toEqual(['<SEND: hi>'])
  })

  it('is disabled once the CLI has exited', async () => {
    const { w, b } = view()
    await type(w, 'hi')
    b.displayStatus.value = 'exited'
    await nextTick()
    expect(button(w).attributes('disabled')).toBeDefined()
  })

  it('is disabled while the CLI waits on a menu', async () => {
    const { w, b, sent } = view()
    await type(w, 'hi')
    b.displayStatus.value = 'awaiting'
    await nextTick()
    expect(button(w).attributes('disabled')).toBeDefined()
    await button(w).trigger('click')
    expect(sent).toEqual([])
    expect(box(w).value).toBe('hi')
  })

  // The status can still read idle: the screen is looked at once more.
  it.each([
    ['a menu that can charge', ['You have hit your session limit', '', 'What do you want to do?', '', '❯ 1. Upgrade your plan', '  2. Stop and wait for limit to reset', '', 'Enter to confirm · Esc to cancel'].join('\n')],
    ['a menu that is free to answer', ['Select model', '', '  1. Default (recommended)', '❯ 2. Sonnet', '  3. Haiku', '', 'Enter to confirm · Esc to exit'].join('\n')],
    ['a permission prompt', ['╭──────────────────╮', '│ Do you want to proceed? │', '│ ❯ 1. Yes │', '│   2. No │', '╰──────────────────╯'].join('\n')],
    ['a sign-in step', ['Select login method:', '', '❯ 1. Claude account with subscription', '  2. Anthropic Console account'].join('\n')],
    ['a screen that cannot be read', ''],
  ])('sends nothing on %s, keeps the text and says where to answer', async (_what, screen) => {
    const { toasts } = useNotify()
    const before = toasts.value.length
    const { w, sent } = view('idle', screen)
    await type(w, 'hello')
    await button(w).trigger('click')
    expect(sent).toEqual([])
    expect(box(w).value).toBe('hello')
    const word = !screen ? 'paneMenu.why.reclaim-draft' : screen.includes('login method') ? 'pane.rich.input.sign-in-in-terminal' : 'pane.rich.input.answer-on-card'
    expect(toasts.value.slice(before).map((t) => t.message)).toEqual([i18n.global.t(word)])
  })

  it.each([
    ['a numbered list the user typed', '1. buy milk\n2. call Bob', ['────────────────────', '❯ 1. buy milk', '  2. call Bob', '────────────────────', '  ? for shortcuts']],
    ['a numbered list in the reply above', 'the second', ['⏺ Pick one:', '  1. Tests', '  2. Docs', '', '────────────────────', '❯ the second', '────────────────────', '  ? for shortcuts']],
  ])('sends on %s', async (_what, draft, rows) => {
    const { w, sent } = view('idle', rows.join('\n'))
    if (box(w).value !== draft) {
      box(w).value = draft
      box(w).dispatchEvent(new Event('input'))
      await nextTick()
    }
    await button(w).trigger('click')
    expect(sent).toEqual([`<SEND:${draft}>`])
    expect(box(w).value).toBe('')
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
