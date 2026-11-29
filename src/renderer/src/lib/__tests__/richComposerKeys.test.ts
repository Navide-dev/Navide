import { describe, expect, it } from 'vitest'
import { caretMoveKeys, codePointIndex, composerKeyAction, readComposerBox, seedDraft, type KeyLike } from '../richComposerKeys'

const key = (k: string, mods: Partial<KeyLike> = {}): KeyLike =>
  ({ key: k, shiftKey: false, ctrlKey: false, altKey: false, metaKey: false, ...mods })
const at = { isAgentPane: true, onFirstLine: true, onLastLine: true }

// Claude Code's input box between its two rules, as a screen read shows it.
const RULE = '─'.repeat(40)
const claudeScreen = (box: string) => `some output\n\n${RULE}\n❯ ${box}\n${RULE}\n  ? for shortcuts`

describe('composerKeyAction', () => {
  it('submits on a bare Enter and never while an IME is composing', () => {
    expect(composerKeyAction(key('Enter'), at)).toEqual({ kind: 'submit' })
    expect(composerKeyAction(key('Enter', { isComposing: true }), at)).toEqual({ kind: 'native' })
    expect(composerKeyAction(key('Enter', { keyCode: 229 }), at)).toEqual({ kind: 'native' })
  })

  it('takes the terminal newline chords as a line break', () => {
    expect(composerKeyAction(key('Enter', { shiftKey: true }), at)).toEqual({ kind: 'newline' })
    expect(composerKeyAction(key('Enter', { metaKey: true }), at)).toEqual({ kind: 'newline' })
    expect(composerKeyAction(key('Enter', { ctrlKey: true }), at)).toEqual({ kind: 'newline' })
    // Ctrl+Enter is a newline only in an agent pane, as in the terminal.
    expect(composerKeyAction(key('Enter', { ctrlKey: true }), { ...at, isAgentPane: false })).toEqual({ kind: 'native' })
  })

  it('maps the macOS line-edit chords to the bytes the terminal sends', () => {
    expect(composerKeyAction(key('Backspace'), at)).toEqual({ kind: 'delete', keys: '\x7f' })
    expect(composerKeyAction(key('Backspace', { metaKey: true }), at)).toEqual({ kind: 'delete', keys: '\x15' })
    expect(composerKeyAction(key('Backspace', { altKey: true }), at)).toEqual({ kind: 'delete', keys: '\x17' })
    expect(composerKeyAction(key('Delete'), at)).toEqual({ kind: 'delete', keys: '\x1b[3~' })
  })

  it('sends ↑/↓ to the CLI history only on the first/last line', () => {
    expect(composerKeyAction(key('ArrowUp'), at)).toEqual({ kind: 'forward', keys: '\x1b[A' })
    expect(composerKeyAction(key('ArrowDown'), at)).toEqual({ kind: 'forward', keys: '\x1b[B' })
    expect(composerKeyAction(key('ArrowUp'), { ...at, onFirstLine: false })).toEqual({ kind: 'native' })
    expect(composerKeyAction(key('ArrowDown'), { ...at, onLastLine: false })).toEqual({ kind: 'native' })
  })

  it('forwards Tab, ⇧Tab, Esc and Ctrl+letter; leaves caret moves and App chords alone', () => {
    expect(composerKeyAction(key('Tab'), at)).toEqual({ kind: 'forward', keys: '\t' })
    expect(composerKeyAction(key('Tab', { shiftKey: true }), at)).toEqual({ kind: 'forward', keys: '\x1b[Z' })
    expect(composerKeyAction(key('Escape'), at)).toEqual({ kind: 'forward', keys: '\x1b' })
    expect(composerKeyAction(key('c', { ctrlKey: true }), at)).toEqual({ kind: 'forward', keys: '\x03' })
    expect(composerKeyAction(key('u', { ctrlKey: true }), at)).toEqual({ kind: 'forward', keys: '\x15' })
    expect(composerKeyAction(key('v', { ctrlKey: true }), { ...at, ctrlVPastes: true })).toEqual({ kind: 'native' })
    expect(composerKeyAction(key('1', { ctrlKey: true, code: 'Digit1' }), at)).toEqual({ kind: 'native' })
    expect(composerKeyAction(key('ArrowLeft'), at)).toEqual({ kind: 'native' })
    expect(composerKeyAction(key('ArrowLeft', { metaKey: true }), at)).toEqual({ kind: 'native' })
    expect(composerKeyAction(key('w', { metaKey: true }), at)).toEqual({ kind: 'native' })
    expect(composerKeyAction(key('a'), at)).toEqual({ kind: 'native' })
  })
})

describe('caret helpers', () => {
  it('counts code points, so a CJK or emoji character is one cursor step', () => {
    expect(codePointIndex('a你😀b', 'a你😀'.length)).toBe(3)
    expect(caretMoveKeys(5, 3)).toBe('\x1b[D\x1b[D')
    expect(caretMoveKeys(1, 2)).toBe('\x1b[C')
    expect(caretMoveKeys(2, 2)).toBe('')
  })
})

describe('reading the line back', () => {
  it("reads Claude Code's box and no other CLI's", () => {
    expect(readComposerBox('claude', claudeScreen('hello there'))).toBe('hello there')
    expect(readComposerBox('claude', 'no box here')).toBeNull()
    expect(readComposerBox('codex', claudeScreen('hello'))).toBeNull()
  })

  it('seeds from the tracked draft, from the box only when it holds that draft', () => {
    expect(seedDraft('codex', '', 'half written')).toBe('half written')
    expect(seedDraft('claude', claudeScreen('first line half written'), 'half written')).toBe('first line half written')
    // An empty box's suggested prompt is never taken for the person's text.
    expect(seedDraft('claude', claudeScreen('Try "fix the tests"'), '')).toBe('')
    expect(seedDraft('claude', claudeScreen('something else'), 'my draft')).toBe('my draft')
  })
})
