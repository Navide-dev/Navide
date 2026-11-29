import { describe, it, expect } from 'vitest'
import { stripKeyAction, type StripKey } from '../liveScreenKeys'

const k = (key: string, mods: Partial<StripKey> = {}): StripKey => ({ key, shiftKey: false, ctrlKey: false, altKey: false, metaKey: false, ...mods })
const mac = { isMac: true, isAgentPane: true, appCursorKeys: false }
const data = (e: StripKey, opts = mac): string | null => {
  const a = stripKeyAction(e, opts)
  return a?.kind === 'send' ? a.data : a?.kind ?? null
}

describe('stripKeyAction: the bytes the terminal sends', () => {
  it('sends Ctrl chords as control bytes (⌃C, ⌃D, ⌃R, ⌃[ …)', () => {
    expect(data(k('c', { ctrlKey: true, code: 'KeyC' }))).toBe('\x03')
    expect(data(k('d', { ctrlKey: true, code: 'KeyD' }))).toBe('\x04')
    expect(data(k('r', { ctrlKey: true, code: 'KeyR' }))).toBe('\x12')
    expect(data(k('[', { ctrlKey: true }))).toBe('\x1b')
    expect(data(k(' ', { ctrlKey: true }))).toBe('\x00')
  })

  it('leaves Ctrl+1–9 to the App, ⌘C to copy and ⌘V to paste', () => {
    expect(data(k('1', { ctrlKey: true, code: 'Digit1' }))).toBeNull()
    expect(data(k('9', { ctrlKey: true, code: 'Numpad9' }))).toBeNull()
    expect(data(k('c', { metaKey: true }))).toBeNull()
    expect(data(k('v', { metaKey: true }))).toBeNull()
    expect(data(k('w', { metaKey: true }))).toBeNull()
  })

  it('pastes Ctrl+V off macOS, sends ^V on macOS', () => {
    expect(data(k('v', { ctrlKey: true }), { ...mac, isMac: false })).toBeNull()
    expect(data(k('v', { ctrlKey: true }))).toBe('\x16')
  })

  it('uses the newline chords and Navide line-edit chords', () => {
    expect(data(k('Enter', { shiftKey: true }))).toBe('newline')
    expect(data(k('Enter', { ctrlKey: true }))).toBe('newline')
    expect(data(k('Enter', { ctrlKey: true }), { ...mac, isAgentPane: false })).toBeNull()
    expect(data(k('Enter'))).toBe('\r')
    expect(data(k('Backspace', { metaKey: true }))).toBe('\x15')
    expect(data(k('ArrowLeft', { metaKey: true }))).toBe('\x01')
    expect(data(k('Backspace', { altKey: true }))).toBe('\x17')
  })

  it('encodes arrows by cursor-key mode and modifiers', () => {
    expect(data(k('ArrowUp'))).toBe('\x1b[A')
    expect(data(k('ArrowUp'), { ...mac, appCursorKeys: true })).toBe('\x1bOA')
    expect(data(k('ArrowRight', { shiftKey: true }))).toBe('\x1b[C')
    expect(data(k('ArrowUp', { ctrlKey: true }))).toBe('\x1b[1;5A')
    expect(data(k('Home'))).toBe('\x1b[H')
    expect(data(k('Delete'))).toBe('\x1b[3~')
    expect(data(k('F5'))).toBe('\x1b[15~')
  })

  it('sends printable keys, Option-composed ones as the character on macOS', () => {
    expect(data(k('y'))).toBe('y')
    expect(data(k('å', { altKey: true }))).toBe('å')
    expect(data(k('b', { altKey: true }), { ...mac, isMac: false })).toBe('\x1bb')
    expect(data(k('Tab', { shiftKey: true }))).toBe('\x1b[Z')
    expect(data(k('Escape'))).toBe('\x1b')
    expect(data(k('Shift', { shiftKey: true }))).toBeNull()
  })

  it('leaves an IME composition alone', () => {
    expect(data(k('a', { isComposing: true }))).toBeNull()
  })
})
