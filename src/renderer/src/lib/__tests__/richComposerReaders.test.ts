import { describe, expect, it } from 'vitest'
import { hasComposerReader, inputBoxEmpty, readComposerLine, registerComposerReader } from '../richComposerReaders'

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

describe('inputBoxEmpty', () => {
  const agy = (line: string, footer: string): string => ['─────────────', `> ${line}`, '─────────────', footer].join('\n')
  const READY = '? for shortcuts      Gemini 3.8 Flash · medium'

  it("sees Antigravity's empty box at rest, and leaves its reader list alone", () => {
    expect(inputBoxEmpty('antigravity', agy('', READY))).toBe(true)
    expect(hasComposerReader('antigravity')).toBe(false)
  })

  it.each([
    ['text in the box', agy('half a line', READY)],
    ['a turn going', agy('', 'esc to cancel   Gemini 3.8 Flash · medium')],
    ['something under the box', `${agy('', READY)}\n  Allow this command?`],
    ['a menu', `  1. Yes\n> 2. No\n${agy('', READY)}`],
    ['no box', '  Allow this command?'],
    ['the menu of a used-up quota, under an empty box', `${RULE}\n>\n${RULE}\nQuota limit reached\n\n> Upgrade to AI Ultra\n  Add AI credits\n  Not now\n\nKeyboard: ↑/↓ Navigate  enter Select  esc Close\n\n        auto · Gemini Neon · high`],
  ])('does not on %s', (_name, screen) => {
    expect(inputBoxEmpty('antigravity', screen)).toBe(false)
  })

  it.each([['claude', '❯'], ['qwen', '>']])('does not on a menu without numbers under an empty %s box', (agentKey, glyph) => {
    const box = `${RULE}\n${glyph} \n${RULE}`
    expect(inputBoxEmpty(agentKey, box)).toBe(true)
    expect(inputBoxEmpty(agentKey, `${glyph} an earlier question\n${box}\n  model · high`)).toBe(true)
    expect(inputBoxEmpty(agentKey, `${box}\n\n${glyph} Upgrade the plan\n  Not now\n\n  model · high`)).toBe(false)
  })

  it.each(['copilot', 'cursor', 'droid', 'goose', 'kilo', 'kimi', 'muse', 'opencode', 'pi'])('never for %s, whose box is not known', (agentKey) => {
    expect(inputBoxEmpty(agentKey, agy('', READY))).toBe(false)
  })
})
