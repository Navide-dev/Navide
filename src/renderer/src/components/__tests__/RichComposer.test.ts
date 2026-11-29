// @vitest-environment happy-dom
// The Formatted input box: every key reaches the CLI as the terminal sends it,
// through paneInputKey only, and the box echoes the CLI's input line.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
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
    typeNewline: vi.fn(() => void sent.push('<NL>')),
    insertText: vi.fn((t: string) => (sent.push(`<PASTE:${t}>`), true)),
    interrupt: vi.fn(async () => true),
    stop: vi.fn(),
    draftText: vi.fn(() => ''),
    readScreenTail: vi.fn(() => ''),
    readVisibleScreen: vi.fn(() => ''),
    readStyledScreen: vi.fn(() => []),
    onScreenChange: vi.fn(() => () => {}),
    cursorKeysApplication: vi.fn(() => false),
    fontSize: ref(13),
    drop: vi.fn(async () => {}),
    contextMenu: vi.fn(),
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
    await nextTick()
  }
}

async function press(key: string, mods: KeyboardEventInit = {}) {
  input().dispatchEvent(new KeyboardEvent('keydown', { key, cancelable: true, bubbles: true, ...mods }))
  await nextTick()
  await nextTick()
}

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.useRealTimers()
})

describe('RichComposer', () => {
  it('renders nothing outside a terminal pane', () => {
    wrapper = mount(RichComposer, { global: { plugins: [i18n] } })
    expect(wrapper.find('[data-testid="rich-composer"]').exists()).toBe(false)
  })

  it('types each character into the CLI and submits with Enter', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('hi')
    expect(input().value).toBe('hi')
    await press('Enter')
    expect(sent).toEqual(['h', 'i', '\r'])
    expect(input().value).toBe('')
  })

  it('adds a line with ⇧↩ through the terminal newline chord, without submitting', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('a')
    await press('Enter', { shiftKey: true })
    await type('b')
    expect(sent).toEqual(['a', '<NL>', 'b'])
    expect(input().value).toBe('a\nb')
  })

  it('does not submit while an IME is composing, and sends the committed text once', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    input().dispatchEvent(new CompositionEvent('compositionstart'))
    await press('Enter', { isComposing: true, keyCode: 229 } as KeyboardEventInit)
    // happy-dom's CompositionEvent drops `data`.
    const end = new CompositionEvent('compositionend')
    Object.defineProperty(end, 'data', { value: '你好' })
    input().dispatchEvent(end)
    expect(sent).toEqual(['你好'])
  })

  it('moves the CLI cursor to the caret before an edit in the middle', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('abc')
    input().setSelectionRange(1, 1)
    await type('X')
    expect(sent).toEqual(['a', 'b', 'c', '\x1b[D\x1b[D', 'X'])
    expect(input().value).toBe('aXbc')
  })

  it('deletes a selection in the CLI before typing over it', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('abcd')
    input().setSelectionRange(1, 3)
    await type('Z')
    // cursor to the selection end (already 4 → 3), then two backspaces
    expect(sent.slice(4)).toEqual(['\x1b[D', '\x7f', '\x7f', 'Z'])
    expect(input().value).toBe('aZd')
  })

  it('maps Backspace and ⌘⌫ to the terminal bytes and mirrors them', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    await type('one two')
    await press('Backspace')
    expect(input().value).toBe('one tw')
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

  it('forwards Tab and Esc as the terminal does', async () => {
    const { bridge, sent } = fakeBridge({ agent: 'codex' })
    composer(bridge)
    await press('Tab')
    await press('Escape')
    expect(sent).toEqual(['\t', '\x1b'])
  })

  it('pastes text through the terminal paste path', async () => {
    const { bridge, sent } = fakeBridge()
    composer(bridge)
    const ev = new Event('paste', { cancelable: true }) as ClipboardEvent
    Object.defineProperty(ev, 'clipboardData', { value: { getData: () => 'line1\r\nline2' } })
    input().dispatchEvent(ev)
    await nextTick()
    expect(sent).toEqual(['<PASTE:line1\nline2>'])
    expect(input().value).toBe('line1\nline2')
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
})
