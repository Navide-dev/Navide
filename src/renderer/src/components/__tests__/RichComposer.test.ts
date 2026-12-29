// @vitest-environment happy-dom
// The Formatted input box: what is typed stays in the box until Enter sends
// the whole of it; while the CLI's own line holds the text ("/", "@", Tab, a
// line begun in the terminal) every key reaches the CLI as the terminal sends
// it, through paneInputKey only, and the box echoes the CLI's input line.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { richPaneState } from '../../lib/richPaneState'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { i18n, useNotify } from '@navide/plugin-ui/foundation'
import RichComposer from '../RichComposer.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'

const RULE = '─'.repeat(40)
const claudeScreen = (box: string) => `${RULE}\n❯ ${box}\n${RULE}\n`

let wrapper: VueWrapper | undefined

function fakeBridge(over: Partial<PaneInputBridge> & { agent?: string; status?: string } = {}) {
  const sent: string[] = []
  const bridge: PaneInputBridge = {
    paneId: 'p1',
    agentKey: ref(over.agent ?? 'claude'),
    displayStatus: ref(over.status ?? 'idle'),
    typeKeys: vi.fn((d: string) => void sent.push(d)),
    answerKeys: vi.fn((d: string) => void sent.push(d)),
    typeNewline: vi.fn(() => void sent.push('<NL>')),
    // As the terminal does: a submit paste, once acked, asks canSubmit, then presses Enter.
    insertText: vi.fn((t: string, o?: { submit?: boolean; canSubmit?: () => boolean; onSubmit?: (sent: boolean) => void }) => {
      if (!o?.submit) {
        sent.push(`<PASTE:${t}>`)
        return true
      }
      const enter = o.canSubmit?.() ?? true
      sent.push(enter ? `<SEND:${t}>` : `<PASTE:${t}>`)
      o.onSubmit?.(enter)
      return true
    }),
    interrupt: vi.fn(async () => true),
    stop: vi.fn(),
    draftText: vi.fn(() => ''),
    readScreenTail: vi.fn(() => ''),
    readVisibleScreen: vi.fn(() => ''),
    readStyledScreen: vi.fn(() => []),
    onScreenChange: vi.fn(() => () => {}),
    cursorKeysApplication: vi.fn(() => false),
    fontSize: ref(13),
    saveClipboardImage: vi.fn(async () => '/data/clip-1.png'),
    drop: vi.fn(async () => {}),
    contextMenu: vi.fn(),
    openPath: vi.fn(),
    focusTerminal: vi.fn(),
    ...over,
  }
  return { bridge, sent }
}

function composer(bridge: PaneInputBridge) {
  wrapper = mount(RichComposer, { global: { plugins: [i18n], provide: { [paneInputKey as symbol]: bridge } }, attachTo: document.body })
  return wrapper
}

const input = () => wrapper!.find('textarea').element as HTMLTextAreaElement

async function type(text: string) {
  for (const ch of text) {
    const ev = new InputEvent('beforeinput', { inputType: 'insertText', data: ch, cancelable: true })
    input().dispatchEvent(ev)
    if (!ev.defaultPrevented) {
      // The edit the browser makes when the box leaves it alone.
      const el = input()
      const [from, to] = [el.selectionStart, el.selectionEnd]
      el.value = el.value.slice(0, from) + ch + el.value.slice(to)
      el.dispatchEvent(new Event('input'))
      await nextTick()
      el.setSelectionRange(from + ch.length, from + ch.length)
    }
    await nextTick()
  }
}

async function press(key: string, mods: KeyboardEventInit = {}) {
  input().dispatchEvent(new KeyboardEvent('keydown', { key, cancelable: true, bubbles: true, ...mods }))
  await nextTick()
  await nextTick()
}

afterEach(() => {
  delete (window as { agentTeam?: unknown }).agentTeam
  wrapper?.unmount()
  wrapper = undefined
  richPaneState.forget('p1')
  vi.useRealTimers()
  // The list keeps six: a test counts what it adds.
  const { toasts, dismissToast } = useNotify()
  for (const t of [...toasts.value]) dismissToast(t.id)
})

describe('RichComposer', () => {
  it('renders nothing outside a terminal pane', () => {
    wrapper = mount(RichComposer, { global: { plugins: [i18n] } })
    expect(wrapper.find('[data-testid="rich-composer"]').exists()).toBe(false)
  })

  it('keeps what is typed in the box and sends the whole of it with Enter', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('hi')
    expect(input().value).toBe('hi')
    expect(sent).toEqual([])
    await press('Enter')
    expect(sent).toEqual(['<SEND:hi>'])
    expect(input().value).toBe('')
  })

  it('adds a line with ⇧↩ in the box, and sends the lines as one', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('a')
    await press('Enter', { shiftKey: true })
    await type('b')
    expect(sent).toEqual([])
    expect(input().value).toBe('a\nb')
    await press('Enter')
    expect(sent).toEqual(['<SEND:a\nb>'])
  })

  it('types the lines with the CLI newline chord between them where a paste would split them, Enter once all were written', async () => {
    const { bridge, sent } = fakeBridge({ agent: 'aider', pastesLinesAsOne: () => false })
    composer(bridge)
    await type('a')
    await press('Enter', { shiftKey: true })
    await type('b')
    await press('Enter')
    await flushPromises()
    expect(sent).toEqual(['<PASTE:a>', '<NL>', '<PASTE:b>', '\r'])
    expect(input().value).toBe('')
  })

  it('stops when a menu came up after a line was written: sends nothing after it and no Enter', async () => {
    let screen = ''
    const lines: string[] = []
    const insertText = vi.fn((t: string, o?: { canSubmit?: () => boolean; onSubmit?: (sent: boolean) => void }) => {
      lines.push(t)
      screen = ['Select model', '❯ 1. Default', '  2. Opus', '', 'Enter to confirm · Esc to exit'].join('\n')
      o?.canSubmit?.()
      o?.onSubmit?.(false)
      return true
    })
    const { bridge, sent } = fakeBridge({ agent: 'aider', pastesLinesAsOne: () => false, insertText, readVisibleScreen: vi.fn(() => screen) })
    composer(bridge)
    await type('a')
    await press('Enter', { shiftKey: true })
    await type('b')
    await press('Enter')
    await flushPromises()
    expect(lines).toEqual(['a'])
    expect(sent).toEqual([])
    expect(input().value).toBe('a\nb')
  })

  /** A CLI that takes text one line at a time, whose line is read back from a
   *  Claude-like box; each line's fate: acked, in but acked too late, or lost. */
  function lineCli(fate: (line: string, n: number) => 'ok' | 'late' | 'lost') {
    let cli = ''
    let n = 0
    const lines: string[] = []
    return {
      lines,
      cli: () => cli,
      over: {
        agent: 'claude',
        pastesLinesAsOne: () => false,
        typeNewline: vi.fn(() => { cli += '\n' }),
        readVisibleScreen: vi.fn(() => claudeScreen(cli.replace(/\n/g, '\n  '))),
        insertText: vi.fn((t: string, o?: { canSubmit?: () => boolean; onSubmit?: (sent: boolean) => void }) => {
          lines.push(t)
          const f = fate(t, n++)
          if (f !== 'lost') cli += t
          if (f === 'ok') o?.canSubmit?.()
          o?.onSubmit?.(false)
          return true
        }),
      },
    }
  }
  async function typeABC(): Promise<void> {
    await type('a')
    await press('Enter', { shiftKey: true })
    await type('b')
    await press('Enter', { shiftKey: true })
    await type('c')
    await press('Enter')
    await flushPromises()
  }

  it.each([
    ['in, its acks too late', 'late', ['a', 'b', 'c']],
    ['lost', 'lost', ['a', 'b', 'b', 'c']],
  ] as const)('sends again only what the CLI line lacks after a line %s', async (_what, fate, lines) => {
    const c = lineCli((t, n) => (n === 1 ? fate : 'ok'))
    const { bridge, sent } = fakeBridge(c.over)
    composer(bridge)
    await typeABC()
    expect(c.cli()).not.toContain('c')
    await press('Enter')
    await flushPromises()
    expect(c.cli()).toBe('a\nb\nc')
    expect(c.lines).toEqual(lines)
    expect(sent).toEqual(['\r'])
    expect(input().value).toBe('')
  })

  it('sends nothing again where the CLI line cannot be read after a line without acks', async () => {
    const lines: string[] = []
    const insertText = vi.fn((t: string, o?: { canSubmit?: () => boolean; onSubmit?: (sent: boolean) => void }) => {
      lines.push(t)
      if (t !== 'b') o?.canSubmit?.()
      o?.onSubmit?.(false)
      return true
    })
    const { bridge, sent } = fakeBridge({ agent: 'aider', pastesLinesAsOne: () => false, insertText })
    const { toasts } = useNotify()
    composer(bridge)
    await typeABC()
    const before = toasts.value.length
    await press('Enter')
    await flushPromises()
    expect(lines).toEqual(['a', 'b'])
    expect(sent).toEqual(['<NL>'])
    expect(input().value).toBe('a\nb\nc')
    expect(toasts.value.slice(before).map((t) => t.message)).toEqual([i18n.global.t('pane.rich.input.partly-sent')])
  })

  it('shows the CLI line once the box is emptied after a stop, and follows it', async () => {
    const c = lineCli((t, n) => (n === 1 ? 'lost' : 'ok'))
    const { bridge, sent } = fakeBridge(c.over)
    composer(bridge)
    await typeABC()
    input().value = ''
    input().dispatchEvent(new Event('input'))
    await nextTick()
    // The box shows the CLI's line as read: the first line and its line break.
    expect(input().value.trim()).toBe('a')
    await type('/')
    expect(sent).toEqual(['/'])
  })

  it('says where the text is once the box is emptied after a stop and the CLI line is not read, and "/" goes to the CLI', async () => {
    const insertText = vi.fn((t: string, o?: { canSubmit?: () => boolean; onSubmit?: (sent: boolean) => void }) => {
      if (t !== 'b') o?.canSubmit?.()
      o?.onSubmit?.(false)
      return true
    })
    const { bridge, sent } = fakeBridge({ agent: 'aider', pastesLinesAsOne: () => false, insertText })
    const { toasts } = useNotify()
    composer(bridge)
    await typeABC()
    const before = toasts.value.length
    input().value = ''
    input().dispatchEvent(new Event('input'))
    await nextTick()
    expect(input().value).toBe('')
    expect(toasts.value.slice(before).map((t) => t.message)).toEqual([i18n.global.t('pane.rich.input.partly-sent')])
    await type('/')
    expect(sent).toEqual(['<NL>', '/'])
  })

  it('neither sends again nor mixes in a text cut down to one line after a stop', async () => {
    const c = lineCli((t, n) => (n === 1 ? 'lost' : 'ok'))
    const { bridge, sent } = fakeBridge(c.over)
    composer(bridge)
    await typeABC()
    input().value = 'a'
    input().dispatchEvent(new Event('input'))
    await nextTick()
    await press('Enter')
    await flushPromises()
    expect(c.cli()).toBe('a\n')
    expect(sent).toEqual([])
    expect(input().value).toBe('a')
  })

  it('sends nothing again where the part already in the CLI line was changed in the box', async () => {
    const lines: string[] = []
    const insertText = vi.fn((t: string, o?: { canSubmit?: () => boolean; onSubmit?: (sent: boolean) => void }) => {
      lines.push(t)
      if (t !== 'b') o?.canSubmit?.()
      o?.onSubmit?.(false)
      return true
    })
    const { bridge, sent } = fakeBridge({ agent: 'aider', pastesLinesAsOne: () => false, insertText })
    const { toasts } = useNotify()
    composer(bridge)
    await type('a')
    await press('Enter', { shiftKey: true })
    await type('b')
    await press('Enter')
    await flushPromises()
    input().value = 'x\nb'
    input().dispatchEvent(new Event('input'))
    await nextTick()
    const before = toasts.value.length
    await press('Enter')
    await flushPromises()
    expect(lines).toEqual(['a', 'b'])
    expect(sent).toEqual(['<NL>'])
    expect(input().value).toBe('x\nb')
    expect(toasts.value.slice(before).map((t) => t.message)).toEqual([i18n.global.t('pane.rich.input.partly-sent')])
  })

  it('stops at a line that was not written: sends nothing after it and no Enter', async () => {
    const lines: string[] = []
    const insertText = vi.fn((t: string, o?: { canSubmit?: () => boolean; onSubmit?: (sent: boolean) => void }) => {
      lines.push(t)
      // The second line's acks never come: canSubmit is not asked.
      if (t !== 'b') o?.canSubmit?.()
      o?.onSubmit?.(false)
      return true
    })
    const { bridge, sent } = fakeBridge({ agent: 'aider', pastesLinesAsOne: () => false, insertText })
    composer(bridge)
    await type('a')
    await press('Enter', { shiftKey: true })
    await type('b')
    await press('Enter', { shiftKey: true })
    await type('c')
    await press('Enter')
    await flushPromises()
    expect(lines).toEqual(['a', 'b'])
    expect(sent).toEqual(['<NL>'])
    expect(input().value).toBe('a\nb\nc')
  })

  it('keeps the lines where the pane takes no input now', async () => {
    const { bridge, sent } = fakeBridge({ agent: 'aider', pastesLinesAsOne: () => false, insertText: vi.fn(() => false) })
    composer(bridge)
    await type('a')
    await press('Enter', { shiftKey: true })
    await type('b')
    await press('Enter')
    expect(sent).toEqual([])
    expect(input().value).toBe('a\nb')
  })

  it('keeps the text when it could not be sent', async () => {
    const { bridge } = fakeBridge({ insertText: vi.fn(() => false) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(input().value).toBe('hi')
  })

  it('puts the text back when the CLI never got it, and sends the whole of it again', async () => {
    const insertText = vi.fn((_t: string, o?: { onSubmit?: (sent: boolean) => void }) => (o?.onSubmit?.(false), true))
    const { bridge, sent } = fakeBridge({ insertText })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(input().value).toBe('hi')
    await press('Enter')
    expect(insertText.mock.calls.map(([t]) => t)).toEqual(['hi', 'hi'])
    expect(sent).toEqual([])
  })

  it('keeps what was typed while a send that then failed was on its way', async () => {
    let report: ((sent: boolean) => void) | undefined
    const { bridge } = fakeBridge({ insertText: vi.fn((_t: string, o?: { onSubmit?: (sent: boolean) => void }) => ((report = o?.onSubmit), true)) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    await type('more')
    report!(false)
    await nextTick()
    expect(input().value).toBe('hi\nmore')
  })

  it('presses no Enter into a menu that came up after the text went in, and does not send the text twice', async () => {
    let screen = ''
    const { bridge, sent } = fakeBridge({
      readVisibleScreen: vi.fn(() => screen),
      insertText: vi.fn((t: string, o?: { submit?: boolean; canSubmit?: () => boolean; onSubmit?: (sent: boolean) => void }) => {
        sent.push(`<PASTE:${t}>`)
        screen = ['Select model', '❯ 1. Default', '  2. Opus', '', 'Enter to confirm · Esc to exit'].join('\n')
        const ok = o?.canSubmit?.() ?? true
        if (ok) sent.push('\r')
        o?.onSubmit?.(ok)
        return true
      }),
    })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(sent).toEqual(['<PASTE:hi>'])
    expect(input().value).toBe('hi')
    // The text is in the CLI's line: the next Enter, the menu gone, sends only Enter.
    screen = ''
    await press('Enter')
    expect(sent).toEqual(['<PASTE:hi>', '\r'])
  })

  it('does not submit while an IME is composing, and keeps the committed text in the box', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    input().dispatchEvent(new CompositionEvent('compositionstart'))
    await press('Enter', { isComposing: true, keyCode: 229 } as KeyboardEventInit)
    // happy-dom's CompositionEvent drops `data`.
    const end = new CompositionEvent('compositionend')
    Object.defineProperty(end, 'data', { value: '你好' })
    input().dispatchEvent(end)
    // The browser writes the committed text into the box.
    input().value = '你好'
    input().dispatchEvent(new Event('input'))
    await nextTick()
    expect(sent).toEqual([])
    // Past the moment the Enter that commits a composition is not a send.
    await new Promise((r) => setTimeout(r, 60))
    await press('Enter')
    expect(sent).toEqual(['<SEND:你好>'])
  })

  it.each(['o', 't', 'r', 'b'])('sends ⌃%s to the CLI while the box holds text, and keeps the text', async (key) => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('hi')
    await press(key, { ctrlKey: true })
    expect(sent).toEqual([String.fromCharCode(key.charCodeAt(0) - 96)])
    expect(input().value).toBe('hi')
  })

  it('leaves ⌃K to the box while it holds text', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('hi')
    const ev = new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true, bubbles: true })
    input().dispatchEvent(ev)
    expect(ev.defaultPrevented).toBe(false)
    expect(sent).toEqual([])
  })

  it.each([
    ['Claude, its box framed', 'claude', (t: string) => claudeScreen(t.replace(/\n/g, '\n  '))],
    ['Codex, its line unframed', 'codex', (t: string) => `› ${t.replace(/\n/g, '\n  ')}\n\n  ? for shortcuts`],
  ])('presses Enter after a numbered list of lines the person wrote, gone into the CLI line (%s)', async (_what, agent, shown) => {
    const held = '1. buy milk\n2. call Bob'
    let screen = ''
    const { bridge, sent } = fakeBridge({ agent, readVisibleScreen: vi.fn(() => screen) })
    const insertText = bridge.insertText as ReturnType<typeof vi.fn>
    const fake = insertText.getMockImplementation()!
    insertText.mockImplementation((t: string, o?: object) => {
      screen = shown(t)
      return fake(t, o)
    })
    composer(bridge)
    input().value = held
    input().dispatchEvent(new Event('input'))
    await nextTick()
    await press('Enter')
    expect(sent).toEqual([`<SEND:${held}>`])
  })

  it('leaves ↑, Backspace and a Ctrl chord to the box while it holds text, and sends ⌃C to the CLI', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('hi')
    for (const [key, mods] of [['ArrowUp', {}], ['ArrowDown', {}], ['Backspace', {}], ['a', { ctrlKey: true }]] as const) {
      const ev = new KeyboardEvent('keydown', { key, cancelable: true, bubbles: true, ...mods })
      input().dispatchEvent(ev)
      expect(ev.defaultPrevented).toBe(false)
    }
    await press('c', { ctrlKey: true })
    expect(input().value).toBe('hi')
    expect(sent).toEqual(['\x03'])
  })

  it('sends Esc and ⇧Tab to the CLI whatever the box holds', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('hi')
    await press('Escape')
    await press('Tab', { shiftKey: true })
    expect(sent).toEqual(['\x1b', '\x1b[Z'])
    expect(input().value).toBe('hi')
  })
})

describe('RichComposer with the text in the CLI line', () => {
  const MENU = ['Select model', '❯ 1. Default', '  2. Opus', '', 'Enter to confirm · Esc to exit'].join('\n')

  it('types a command key by key from its "/", and submits with Enter', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('/mo')
    expect(sent).toEqual(['/', 'm', 'o'])
    await press('Enter')
    expect(sent).toEqual(['/', 'm', 'o', '\r'])
    expect(input().value).toBe('')
    // The next line is held again.
    await type('hi')
    expect(sent).toEqual(['/', 'm', 'o', '\r'])
  })

  it('types a shell line key by key from its "!"', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('!ls')
    expect(sent).toEqual(['!', 'l', 's'])
    await press('Enter')
    expect(sent).toEqual(['!', 'l', 's', '\r'])
  })

  it('keeps a "!" after other text in the box', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('hi!')
    expect(sent).toEqual([])
  })

  it('puts the text in the CLI line at "@", then types key by key', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('see @f')
    expect(sent).toEqual(['<PASTE:see >', '@', 'f'])
    expect(input().value).toBe('see @f')
  })

  it('puts the text in the CLI line at Tab, then sends Tab', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('src')
    await press('Tab')
    expect(sent).toEqual(['<PASTE:src>', '\t'])
  })

  it.each([['a menu on screen', { readVisibleScreen: vi.fn(() => MENU) }], ['a prompt the pane waits on', { status: 'awaiting' }]])('keeps "/", "@" and Tab in the box under %s', async (_what, over) => {
    const { bridge, sent } = fakeBridge(over)
    composer(bridge)
    await type('/')
    await type('a@')
    await press('Tab')
    expect(sent).toEqual([])
    expect(input().value).toBe('/a@')
  })

  it.each([['a menu on screen', { readVisibleScreen: vi.fn(() => MENU) }], ['a prompt the pane waits on', { status: 'awaiting' }]])('types no digit into %s from a line begun in the terminal', async (_what, over) => {
    const { bridge, sent } = fakeBridge({ agent: 'codex', draftText: vi.fn(() => 'half'), ...over })
    composer(bridge)
    await nextTick()
    await type('2')
    expect(sent).toEqual([])
    expect(input().value).toBe('half')
  })

  it('types on, key by key, in a line begun in the terminal', async () => {
    const { bridge, sent } = fakeBridge({ agent: 'codex', draftText: vi.fn(() => 'half') })
    composer(bridge)
    await nextTick()
    await type('!')
    await press('Enter')
    expect(sent).toEqual(['!', '\r'])
  })

  it('takes dictated text in ahead of the text the box held', async () => {
    vi.useFakeTimers()
    let draft = ''
    const { bridge, sent } = fakeBridge({ agent: 'codex', draftText: vi.fn(() => draft) })
    composer(bridge)
    await type('typed')
    draft = 'spoken '
    vi.advanceTimersByTime(600)
    await nextTick()
    expect(sent).toEqual(['<PASTE:typed>'])
    expect(input().value).toBe('spoken typed')
    await press('Enter')
    expect(sent).toEqual(['<PASTE:typed>', '\r'])
  })

  it('adds a line with ⇧↩ through the terminal newline chord, without submitting', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('/a')
    await press('Enter', { shiftKey: true })
    await type('b')
    expect(sent).toEqual(['/', 'a', '<NL>', 'b'])
    expect(input().value).toBe('/a\nb')
  })

  it('does not submit while an IME is composing, and sends the committed text once', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('/')
    input().dispatchEvent(new CompositionEvent('compositionstart'))
    await press('Enter', { isComposing: true, keyCode: 229 } as KeyboardEventInit)
    // happy-dom's CompositionEvent drops `data`.
    const end = new CompositionEvent('compositionend')
    Object.defineProperty(end, 'data', { value: '你好' })
    input().dispatchEvent(end)
    expect(sent).toEqual(['/', '你好'])
  })

  it('moves the CLI cursor to the caret before an edit in the middle', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('/abc')
    input().setSelectionRange(2, 2)
    await type('X')
    expect(sent).toEqual(['/', 'a', 'b', 'c', '\x1b[D\x1b[D', 'X'])
    expect(input().value).toBe('/aXbc')
  })

  it('deletes a selection in the CLI before typing over it', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('/abcd')
    input().setSelectionRange(2, 4)
    await type('Z')
    // cursor to the selection end (already 5 → 4), then two backspaces
    expect(sent.slice(5)).toEqual(['\x1b[D', '\x7f', '\x7f', 'Z'])
    expect(input().value).toBe('/aZd')
  })

  it('maps Backspace and ⌘⌫ to the terminal bytes and mirrors them', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('/one two')
    await press('Backspace')
    expect(input().value).toBe('/one tw')
    await press('Backspace', { metaKey: true })
    expect(sent.slice(-2)).toEqual(['\x7f', '\x15'])
    expect(input().value).toBe('')
  })

  it('sends ↑ to the CLI history and takes the recalled line from the screen', async () => {
    vi.useFakeTimers()
    let screen = claudeScreen('')
    const { bridge, sent } = fakeBridge({ readVisibleScreen: vi.fn(() => screen) })
    composer(bridge)
    await press('ArrowUp')
    expect(sent).toEqual(['\x1b[A'])
    screen = claudeScreen('the previous prompt')
    vi.advanceTimersByTime(500)
    await nextTick()
    expect(input().value).toBe('the previous prompt')
  })

  it('reads a Codex line back too, and never its placeholder', async () => {
    vi.useFakeTimers()
    let screen = '› Ask Codex to do anything\n\n  ? for shortcuts'
    const { bridge } = fakeBridge({ agent: 'codex', readVisibleScreen: vi.fn(() => screen) })
    composer(bridge)
    await type('/draft')
    screen = '› /draft\n\n  ? for shortcuts'
    await press('c', { ctrlKey: true })
    screen = '› Explain this codebase\n\n  ? for shortcuts'
    vi.advanceTimersByTime(500)
    await nextTick()
    // Ctrl+C emptied the line: the box empties too, it does not take the
    // example prompt an empty composer shows.
    expect(input().value).toBe('')
    await press('ArrowUp')
    screen = '› the last prompt\n\n  ? for shortcuts'
    vi.advanceTimersByTime(500)
    await nextTick()
    expect(input().value).toBe('the last prompt')
  })

  it('forwards Tab and Esc as the terminal does', async () => {
    const { bridge, sent } = fakeBridge({ agent: 'codex' })
    composer(bridge)
    await press('Tab')
    await press('Escape')
    expect(sent).toEqual(['\t', '\x1b'])
  })

  it('keeps pasted text in the box, and sends its lines as one', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    const ev = new Event('paste', { cancelable: true }) as ClipboardEvent
    Object.defineProperty(ev, 'clipboardData', { value: { getData: () => 'line1\r\nline2' } })
    input().dispatchEvent(ev)
    await nextTick()
    expect(sent).toEqual([])
    expect(input().value).toBe('line1\nline2')
    await press('Enter')
    expect(sent).toEqual(['<SEND:line1\nline2>'])
  })

  it('starts with the line the person was writing in the terminal', async () => {
    const { bridge } = fakeBridge({ agent: 'codex', draftText: vi.fn(() => 'half written') })
    composer(bridge)
    await nextTick()
    expect(input().value).toBe('half written')
  })

  it('shows dictated text that reaches the CLI line from elsewhere', async () => {
    vi.useFakeTimers()
    let draft = ''
    const { bridge } = fakeBridge({ agent: 'codex', draftText: vi.fn(() => draft) })
    composer(bridge)
    draft = 'dictated words'
    vi.advanceTimersByTime(600)
    await nextTick()
    expect(input().value).toBe('dictated words')
  })

  it('is disabled once the CLI has exited', () => {
    const { bridge } = fakeBridge({ status: 'exited' })
    composer(bridge)
    expect(input().disabled).toBe(true)
  })

  it('puts a pasted screenshot in the box as the path the terminal would paste', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('see ')
    const image = new File(['x'], 'shot.png', { type: 'image/png' })
    const ev = new Event('paste', { cancelable: true }) as ClipboardEvent
    Object.defineProperty(ev, 'clipboardData', {
      value: { getData: () => '', items: [{ kind: 'file', type: 'image/png', getAsFile: () => image }] },
    })
    input().dispatchEvent(ev)
    await flushPromises()
    expect(bridge.saveClipboardImage).toHaveBeenCalledWith(image)
    expect(sent).toEqual([])
    expect(input().value).toBe('see /data/clip-1.png')
  })

  it('puts dropped files in the box as escaped paths, like a drop on the terminal', async () => {
    ;(window as { agentTeam?: unknown }).agentTeam = { getPathForFile: (f: File) => `/Users/me/${f.name}` }
    const { bridge, sent } = fakeBridge()
    const w = composer(bridge)
    const files = [new File(['a'], 'my shot.png'), new File(['b'], 'b.txt')]
    const dt = { types: ['Files'], items: files.map((f) => ({ kind: 'file', getAsFile: () => f })), files, getData: () => '' }
    ;(w.vm as unknown as { drop(e: DragEvent): void }).drop({ dataTransfer: dt } as unknown as DragEvent)
    await flushPromises()
    expect(sent).toEqual([])
    expect(bridge.drop).not.toHaveBeenCalled()
    expect(input().value).toBe('/Users/me/my\\ shot.png /Users/me/b.txt')
  })

  it('hands a dropped plan to the terminal drop handler', async () => {
    const { bridge } = fakeBridge()
    const w = composer(bridge)
    const e = { dataTransfer: { types: ['application/x-plan-ref'], getData: () => '' } } as unknown as DragEvent
    ;(w.vm as unknown as { drop(e: DragEvent): void }).drop(e)
    expect(bridge.drop).toHaveBeenCalledWith(e)
  })
})

describe('RichComposer Enter with a menu on screen', () => {
  const MENU = ['Select model', '❯ 1. Default', '  2. Opus', '', 'Enter to confirm · Esc to exit'].join('\n')
  const LOGIN = [' Select login method:', '', ' ❯ 1. Claude account with subscription', '   2. Anthropic Console account'].join('\n')

  it.each([
    ['a menu with the cursor on a row', MENU, 'pane.rich.input.answer-on-card'],
    ['a sign-in step', LOGIN, 'pane.rich.input.sign-in-in-terminal'],
  ])('keeps the text, sends no Enter and says where to answer on %s', async (_what, screen, word) => {
    const { toasts } = useNotify()
    const before = toasts.value.length
    const { bridge, sent } = fakeBridge({ readVisibleScreen: vi.fn(() => screen) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(sent).toEqual([])
    expect(input().value).toBe('hi')
    expect(toasts.value.slice(before).map((t) => t.message)).toEqual([i18n.global.t(word)])
  })

  it('still sends Enter from an empty box, which picks the row', async () => {
    const { bridge, sent } = fakeBridge({ readVisibleScreen: vi.fn(() => MENU) })
    composer(bridge)
    await press('Enter')
    expect(sent).toEqual(['\r'])
  })

  it('sends as before under a list in a reply and with its own text in the CLI box', async () => {
    const screen = ['⏺ Two things:', '  1. Colour', '  2. Width', '', claudeScreen('hi')].join('\n')
    const { bridge, sent } = fakeBridge({ readVisibleScreen: vi.fn(() => screen) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(sent).toEqual(['<SEND:hi>'])
    expect(input().value).toBe('')
  })

  // A numbered message the user sent keeps its "❯ 1." on screen. Where the
  // CLI's box cannot be read to hold what is typed here, it is still no menu:
  // the CLI's own input line is under it.
  it.each([
    ['an input line with no mark the box is known by', ['❯ 1. Make it blue', '  2. Make it wide', '', '⏺ Done.', '', '┃ hi']],
    ['a draft the box shows only the end of', ['❯ 1. Make it blue', '  2. Make it wide', '', '⏺ Done.', '', '─── ↑ 7 more ───', '  …and the last words', '────────────']],
    ['the CLI\'s own footer naming keys under its box', ['❯ 1. Make it blue', '  2. Make it wide', '', '⏺ Done.', '', '─── ↑ 7 more ───', '  …and the last words', '────────────', '  ⏵⏵ bypass permissions on (shift+tab to cycle) · ← for agents']],
  ])('sends under a numbered message the user sent, with %s', async (_what, rows) => {
    const { bridge, sent } = fakeBridge({ readScreenTail: vi.fn(() => rows.join('\n')), readVisibleScreen: vi.fn(() => rows.join('\n')) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(sent).toEqual(['<SEND:hi>'])
  })

  it.each([
    ['● High effort (default) ←/→ to adjust', 'Enter to save · Esc to cancel'],
    ['● Recommended', '↑↓ select  1-3 / ↵ choose  esc cancel'],
    ['● Recommended', '    ↓ 1 more'],
  ])('holds Enter and Send back on a menu with a marked line and its keys under the rows (%s / %s)', async (marked, keys) => {
    const rows = ['Select model', '❯ 1. Default', '  2. Opus', '', marked, '', keys]
    const { bridge, sent } = fakeBridge({ readVisibleScreen: vi.fn(() => rows.join('\n')) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    ;(wrapper!.vm as unknown as { sendNow: () => void }).sendNow()
    expect(sent).toEqual([])
  })

  it.each(['full/80x24-e1.txt', 'full/60x16-e1.txt', 'full/60x12-e2.txt'])('holds Enter and Send back on a menu whose first rows are scrolled out of view (%s)', async (name) => {
    const screen = readFileSync(join(__dirname, '../../lib/__tests__/fixtures/claude-2.1.329', name), 'utf8')
    const { bridge, sent } = fakeBridge({ readVisibleScreen: vi.fn(() => screen) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    ;(wrapper!.vm as unknown as { sendNow: () => void }).sendNow()
    expect(sent).toEqual([])
  })

  it.each(['codex', 'gemini', 'some-new-cli'])('sends for %s under a reply that ends on numbered rows and a count of more', async (agent) => {
    const rows = ['⏺ The rest of the list:', '  4. Make it blue', '  5. Make it wide', '  ↓ 3 more']
    const { bridge, sent } = fakeBridge({ agent, readVisibleScreen: vi.fn(() => rows.join('\n')) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(sent).toEqual(['<SEND:hi>'])
  })

  // A reply names keys in its own words: not a menu's line of keys.
  it.each([
    ['an arrow', ['⏺ Done: blue → wide.']],
    ['Enter', ['⏺ Done. Press Enter to go on.']],
    ['return, on its second line', ['⏺ Done. The function now has an early', '  return for the empty case.']],
  ])('sends under a numbered message the user sent, the reply naming %s', async (_what, reply) => {
    const rows = ['❯ 1. Make it blue', '  2. Make it wide', '', ...reply, '', '┃ hi']
    const { bridge, sent } = fakeBridge({ readVisibleScreen: vi.fn(() => rows.join('\n')) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(sent).toEqual(['<SEND:hi>'])
  })

  it('sends under a numbered message the user sent while the CLI works, its line naming Esc', async () => {
    const rows = ['❯ 1. Make it blue', '  2. Make it wide', '', '⏺ On it.', '', '✻ Working… (12s · esc to interrupt)', '', '┃ hi']
    const { bridge, sent } = fakeBridge({ readVisibleScreen: vi.fn(() => rows.join('\n')) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(sent).toEqual(['<SEND:hi>'])
  })

  it('sends under a numbered message the user sent, the reply naming a key over a box that shows only the end of a draft', async () => {
    const rows = ['❯ 1. Make it blue', '  2. Make it wide', '', '⏺ Done: blue → wide. Press Esc to undo.', '', '─── ↑ 7 more ───', '  …and the last words', '────────────', '  ⏵⏵ bypass permissions on (shift+tab to cycle) · ← for agents']
    const { bridge, sent } = fakeBridge({ readVisibleScreen: vi.fn(() => rows.join('\n')) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(sent).toEqual(['<SEND:hi>'])
  })

  // Not in any captured screen, and let through: a menu whose marked line under
  // its rows names its keys itself, or has them right under it, with no empty
  // line between (read as a reply and its next line). Claude's model menu has
  // an empty line before its keys.
  it.each([
    ['on the marked line only', ['Select model', '❯ 1. Default', '  2. Opus', '', '● High effort ←/→ to adjust']],
    ['right under the marked line', ['Select model', '❯ 1. Default', '  2. Opus', '', '● High effort', '  Enter to save · Esc to cancel']],
  ])('sends under a menu with its keys %s', async (_what, rows) => {
    const { bridge, sent } = fakeBridge({ readVisibleScreen: vi.fn(() => rows.join('\n')) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(sent).toEqual(['<SEND:hi>'])
  })

  // Not told apart, and held: a CLI's line under its input row, with no rule between, that names a key.
  it('still holds Enter back where the line under an unframed input row names a key', async () => {
    const rows = ['❯ 1. Make it blue', '  2. Make it wide', '', '⏺ Done.', '', '┃ hi', '  ⏵⏵ accept edits on (shift+tab to cycle)']
    const { bridge, sent } = fakeBridge({ readVisibleScreen: vi.fn(() => rows.join('\n')) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(sent).toEqual([])
  })

  // Not told apart, and held: a later paragraph of the reply that names a key, with no rule before it.
  it('still holds Enter back where a later paragraph of the reply names a key', async () => {
    const rows = ['❯ 1. Make it blue', '  2. Make it wide', '', '⏺ Done.', '', '  Press Enter to go on.', '', '┃ hi']
    const { bridge, sent } = fakeBridge({ readVisibleScreen: vi.fn(() => rows.join('\n')) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(sent).toEqual([])
  })

  it('sends for Claude Code under a reply that ends on a numbered list, right above an input box that holds more than it shows', async () => {
    const rows = ['⏺ The plan:', '  1. Make it blue', '  2. Make it wide', '─── ↑ 7 more ───', '  …and the last words', '────────────']
    const { bridge, sent } = fakeBridge({ readVisibleScreen: vi.fn(() => rows.join('\n')) })
    composer(bridge)
    await type('hi')
    await press('Enter')
    expect(sent).toEqual(['<SEND:hi>'])
  })

  it('keeps the text and sends nothing while the pane waits on a prompt the CLI opened', async () => {
    const { bridge, sent } = fakeBridge({ status: 'awaiting', readVisibleScreen: vi.fn(() => 'Allow this? (y/n)') })
    composer(bridge)
    await type('y')
    await press('Enter')
    expect(sent).toEqual([])
    expect(input().value).toBe('y')
  })
})

describe('RichComposer Send while the pane waits', () => {
  const canSend = () => (wrapper!.vm as unknown as { canSend: boolean }).canSend
  const sendNow = () => (wrapper!.vm as unknown as { sendNow: () => void }).sendNow()

  it('sends an answer to a question asked in the text of a reply', async () => {
    const { bridge, sent } = fakeBridge({ status: 'awaiting', awaitingKind: ref('question'), readVisibleScreen: vi.fn(() => claudeScreen('yes')) })
    composer(bridge)
    await type('yes')
    expect(canSend()).toBe(true)
    sendNow()
    expect(sent).toEqual(['<SEND:yes>'])
  })

  it.each([['a prompt the CLI opened', ref<'permission' | null>('permission')], ['a wait of a kind not given', undefined]])('does not send on %s', async (_what, awaitingKind) => {
    const { bridge, sent } = fakeBridge({ status: 'awaiting', awaitingKind, readVisibleScreen: vi.fn(() => claudeScreen('yes')) })
    composer(bridge)
    await type('yes')
    expect(canSend()).toBe(false)
    sendNow()
    expect(sent).toEqual([])
  })
})

describe('RichComposer placeholder', () => {
  const placeholder = () => input().getAttribute('placeholder') ?? ''

  it('names @ for files and / for commands when the CLI takes both', () => {
    for (const agent of ['claude', 'codex', 'qwen', 'copilot', 'cursor', 'opencode', 'droid']) {
      composer(fakeBridge({ agent }).bridge)
      expect(placeholder()).toBe(i18n.global.t('pane.rich.input.placeholder-files-commands'))
      wrapper!.unmount()
    }
    wrapper = undefined
    expect(i18n.global.t('pane.rich.input.placeholder-files-commands')).toMatch(/@.*\//)
  })

  it('names only / for a CLI without @ file references', () => {
    composer(fakeBridge({ agent: 'aider' }).bridge)
    expect(placeholder()).toBe(i18n.global.t('pane.rich.input.placeholder-commands'))
    expect(placeholder()).toContain('/')
    expect(placeholder()).not.toContain('@')
  })

  it('names neither for a CLI whose syntax is not known', () => {
    composer(fakeBridge({ agent: 'goose' }).bridge)
    expect(placeholder()).toBe(i18n.global.t('pane.rich.input.placeholder'))
    expect(placeholder()).not.toContain('@')
  })

  it('says the CLI has ended once it has', () => {
    composer(fakeBridge({ agent: 'claude', status: 'exited' }).bridge)
    expect(placeholder()).toBe(i18n.global.t('pane.rich.input.closed'))
  })
})

describe('RichComposer behind a dialog', () => {
  const covered = () => {
    const dialog = document.createElement('div')
    dialog.className = 'nv-modal-overlay'
    document.body.appendChild(dialog)
    return dialog
  }

  it('does not take the keyboard as it opens, but has it once the dialog closes', async () => {
    const dialog = covered()
    composer(fakeBridge().bridge)
    await nextTick()
    await nextTick()
    expect(document.activeElement).toBe(document.body)
    dialog.remove()
    await new Promise((r) => setTimeout(r, 250))
    expect(document.activeElement).toBe(input())
  })

  it('leaves the keyboard where the user has put it since', async () => {
    const dialog = covered()
    composer(fakeBridge().bridge)
    await nextTick()
    const elsewhere = document.createElement('input')
    document.body.appendChild(elsewhere)
    dialog.remove()
    elsewhere.focus()
    await new Promise((r) => setTimeout(r, 250))
    expect(document.activeElement).toBe(elsewhere)
    elsewhere.remove()
  })

  it('takes the keyboard as it opens when nothing covers it', async () => {
    composer(fakeBridge().bridge)
    await nextTick()
    await nextTick()
    expect(document.activeElement).toBe(input())
  })
})
