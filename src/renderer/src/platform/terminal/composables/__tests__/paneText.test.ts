// @vitest-environment happy-dom
// Pane text: ⌘= / ⌘- / ⌘0 size the conversation text inside a rich view and
// the terminal everywhere else; both sizes and the text values sync with the
// settings store (the Settings page, other windows, agents).
import { afterEach, beforeAll, describe, expect, it } from 'vitest'
import { flushSettingsOnExit, initSettingsBackend, settingsGet } from '@navide/plugin-ui/shared'
import { createMockBackend } from '../../../../composables/__tests__/mockBackend'
import {
  DEFAULT_CHAT_FONT_SIZE,
  PANE_TEXT_KEYS,
  chatFontSize,
  cleanFontName,
  cleanHexColor,
  paneText,
  setChatFontSize,
  setPaneText,
} from '../paneText'
import {
  DEFAULT_FONT_SIZE,
  installTerminalZoomShortcuts,
  setTerminalFontSize,
  terminalFontSize,
} from '../useTerminalFontSize'

let emit: (type: string, payload: unknown) => void

function press(target: EventTarget, key: string, code: string): KeyboardEvent {
  const e = new KeyboardEvent('keydown', { key, code, metaKey: true, bubbles: true, cancelable: true })
  target.dispatchEvent(e)
  return e
}

function richView(): { root: HTMLElement; composer: HTMLTextAreaElement } {
  const root = document.createElement('div')
  root.className = 'rich-view'
  const composer = document.createElement('textarea')
  root.appendChild(composer)
  document.body.appendChild(root)
  return { root, composer }
}

beforeAll(() => {
  const mock = createMockBackend('connected')
  initSettingsBackend(mock.backend)
  emit = mock.emit
  installTerminalZoomShortcuts()
})

afterEach(() => {
  setChatFontSize(DEFAULT_CHAT_FONT_SIZE)
  setTerminalFontSize(DEFAULT_FONT_SIZE)
  for (const key of Object.keys(paneText) as (keyof typeof paneText)[]) setPaneText(key, '')
  document.body.replaceChildren()
})

describe('zoom shortcuts route by where the key was pressed', () => {
  it('inside a rich view (its composer) they size only the conversation text', () => {
    const { composer } = richView()
    const e = press(composer, '=', 'Equal')
    expect(e.defaultPrevented).toBe(true)
    expect(chatFontSize.value).toBe(DEFAULT_CHAT_FONT_SIZE + 1)
    expect(terminalFontSize.value).toBe(DEFAULT_FONT_SIZE)
    press(composer, '-', 'Minus')
    press(composer, '-', 'Minus')
    expect(chatFontSize.value).toBe(DEFAULT_CHAT_FONT_SIZE - 1)
    press(composer, '0', 'Digit0')
    expect(chatFontSize.value).toBe(DEFAULT_CHAT_FONT_SIZE)
    expect(terminalFontSize.value).toBe(DEFAULT_FONT_SIZE)
  })

  it('on the rich view itself (focused transcript) they size the conversation text', () => {
    const { root } = richView()
    press(root, '=', 'Equal')
    expect(chatFontSize.value).toBe(DEFAULT_CHAT_FONT_SIZE + 1)
    expect(terminalFontSize.value).toBe(DEFAULT_FONT_SIZE)
  })

  it('anywhere else they size only the terminal, as before', () => {
    const host = document.createElement('div')
    host.className = 'xterm-host'
    document.body.appendChild(host)
    press(host, '=', 'Equal')
    expect(terminalFontSize.value).toBe(DEFAULT_FONT_SIZE + 1)
    expect(chatFontSize.value).toBe(DEFAULT_CHAT_FONT_SIZE)
    press(host, '0', 'Digit0')
    expect(terminalFontSize.value).toBe(DEFAULT_FONT_SIZE)
  })

  it('leaves ⇧⌘= to interface zoom in a rich view too', () => {
    const { composer } = richView()
    const e = new KeyboardEvent('keydown', { key: '=', code: 'Equal', metaKey: true, shiftKey: true, bubbles: true, cancelable: true })
    composer.dispatchEvent(e)
    expect(e.defaultPrevented).toBe(false)
    expect(chatFontSize.value).toBe(DEFAULT_CHAT_FONT_SIZE)
  })
})

describe('settings store sync', () => {
  it('writes the conversation size, and clears it at the default', () => {
    setChatFontSize(17)
    expect(settingsGet(PANE_TEXT_KEYS.chatFontSize, null)).toBe(17)
    setChatFontSize(DEFAULT_CHAT_FONT_SIZE)
    expect(settingsGet(PANE_TEXT_KEYS.chatFontSize, null)).toBeNull()
  })

  it('keeps the terminal size in localStorage and mirrors it to the store', () => {
    setTerminalFontSize(15)
    expect(localStorage.getItem('terminal.fontSize')).toBe('15')
    expect(settingsGet(PANE_TEXT_KEYS.codeFontSize, null)).toBe(15)
  })

  it('follows a change from another window or an agent', async () => {
    // A write of this window's own still waiting to be sent wins over a
    // broadcast; let the earlier tests' writes land first.
    flushSettingsOnExit()
    for (let i = 0; i < 10; i++) await Promise.resolve()
    emit('ui.settings_changed', {
      settings: {
        [PANE_TEXT_KEYS.chatFontSize]: 18,
        [PANE_TEXT_KEYS.codeFontSize]: 16,
        [PANE_TEXT_KEYS.chatColor]: '#3d2f1f',
        [PANE_TEXT_KEYS.codeFontFamily]: 'Monaco',
      },
    })
    expect(chatFontSize.value).toBe(18)
    expect(terminalFontSize.value).toBe(16)
    expect(localStorage.getItem('terminal.fontSize')).toBe('16')
    expect(paneText.chatColor.value).toBe('#3d2f1f')
    expect(paneText.codeFontFamily.value).toBe('Monaco')
    emit('ui.settings_changed', { settings: { [PANE_TEXT_KEYS.chatColor]: null } })
    expect(paneText.chatColor.value).toBe('')
  })

  it('stores text values and removes them when cleared', () => {
    setPaneText('codeBackground', '#F6F8FA')
    expect(paneText.codeBackground.value).toBe('#f6f8fa')
    expect(settingsGet(PANE_TEXT_KEYS.codeBackground, null)).toBe('#f6f8fa')
    setPaneText('codeBackground', '')
    expect(settingsGet(PANE_TEXT_KEYS.codeBackground, null)).toBeNull()
  })
})

describe('value cleaning', () => {
  it('accepts only #rrggbb colours', () => {
    expect(cleanHexColor('#ABCDEF')).toBe('#abcdef')
    expect(cleanHexColor('#abc')).toBe('')
    expect(cleanHexColor('red')).toBe('')
  })

  it('refuses font names that could break out of a CSS value', () => {
    expect(cleanFontName(' Fira Code ')).toBe('Fira Code')
    expect(cleanFontName('x"; color: red')).toBe('')
    expect(cleanFontName('a{b}')).toBe('')
    expect(cleanFontName('')).toBe('')
  })
})
