import { describe, expect, it } from 'vitest'
import { hasComposerReader, readComposerLine, registerComposerReader } from '../richComposerReaders'

const RULE = '─'.repeat(40)

describe('readComposerLine', () => {
  it('has readers for Claude Code, Codex, Qwen Code and Aider', () => {
    for (const key of ['claude', 'codex', 'qwen', 'aider']) expect(hasComposerReader(key)).toBe(true)
    expect(readComposerLine('kiro', 'anything')).toBeNull()
  })

  it('reads Codex: the last › row and its indented continuation', () => {
    const screen = [
      '• Ran tests',
      '',
      '› fix the flaky test',
      '  and explain why',
      '',
      '  ? for shortcuts                                   100% context left',
    ].join('\n')
    expect(readComposerLine('codex', screen)).toBe('fix the flaky test\nand explain why')
  })

  it("reads an empty Codex composer as empty, never its placeholder", () => {
    expect(readComposerLine('codex', '› Ask Codex to do anything\n\n  ? for shortcuts')).toBe('')
    expect(readComposerLine('codex', '› Find and fix a bug in @filename')).toBe('')
  })

  it('does not take a Codex selection list for the composer', () => {
    expect(readComposerLine('codex', 'Trust this folder?\n› 1. Trust and continue\n  2. Quit')).toBeNull()
  })

  it('reads the Qwen Code box, never its placeholder', () => {
    const box = (text: string) => `╭${RULE}╮\n│ > ${text.padEnd(37)}│\n╰${RULE}╯`
    expect(readComposerLine('qwen', box('refactor utils'))).toBe('refactor utils')
    expect(readComposerLine('qwen', box('Type your message or @path/to/file'))).toBe('')
  })

  it("reads Aider's prompt line at the bottom of the screen", () => {
    expect(readComposerLine('aider', 'Added a.py\n\n> add a test   \n\n')).toBe('add a test')
    expect(readComposerLine('aider', 'architect> plan it')).toBe('plan it')
    expect(readComposerLine('aider', '> earlier\nsome reply text')).toBeNull()
  })

  it('takes a registered reader first and lets it be removed; a broken one is skipped', () => {
    const off = registerComposerReader('kiro', (s) => (s.startsWith('k>') ? s.slice(2).trim() : null))
    const broken = registerComposerReader('kiro', () => { throw new Error('boom') })
    expect(readComposerLine('kiro', 'k> hello')).toBe('hello')
    off()
    broken()
    expect(readComposerLine('kiro', 'k> hello')).toBeNull()
  })
})
