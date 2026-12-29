import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { menuIsOpen } from '../paneAnswerKeys'

// Whether numbered rows on a screen whose status names no box are a menu the
// CLI has open (the Formatted view's prompt card), or a list in the conversation.

const RULE = '─'.repeat(40)
const BOX = [RULE, '❯ ', RULE, '  ? for shortcuts']
const LIST = ['⏺ Two things changed:', '  1. The colour of the button', '  2. The width of the panel', '']
const open = (lines: string[]): boolean => menuIsOpen(lines.join('\n'), lines.join('\n'))

describe('menuIsOpen', () => {
  it('takes a list in a reply for no menu, with or without a frame around the input line', () => {
    expect(open([...LIST, ...BOX])).toBe(false)
    expect(open([...LIST, '❯ '])).toBe(false)
  })

  it('takes a list the user sent, shown above the input box, for no menu', () => {
    expect(open(['❯ 1. Make it blue', '  2. Make it wide', '', '⏺ Done.', '', ...BOX])).toBe(false)
  })

  it('takes a list above a menu without numbers for no menu', () => {
    expect(open([...LIST, 'Do you trust this folder?', '❯ No, exit', '  Yes, continue', '', 'Enter to confirm · Esc to cancel'])).toBe(false)
  })

  it('takes a list the user sent for no menu when what is open below it has no numbers, or is an input line with no frame', () => {
    const sent = ['❯ 1. Make it blue', '  2. Make it wide', '', '⏺ Done.', '']
    expect(open([...sent, 'Do you trust this folder?', '❯ No, exit', '  Yes, continue', '', 'Enter to confirm · Esc to cancel'])).toBe(false)
    expect(open([...sent, '› '])).toBe(false)
  })

  it('takes a single numbered row for no menu', () => {
    expect(open(['Pick one', '❯ 1. Only'])).toBe(false)
  })

  it('reads a picker with its cursor on a row, in a frame too', () => {
    expect(open(['Select model', '❯ 1. Default', '  2. Opus', '', 'Enter to confirm · Esc to exit'])).toBe(true)
    expect(open(['╭──────────────╮', '│ ❯ 1. Default │', '│   2. Opus    │', '╰──────────────╯'])).toBe(true)
  })

  // Every captured screen in fixtures/ whose last 25 lines hold numbered options.
  const MENUS = [
    'claude-2.1.327-first-run-login-method.txt',
    'claude-2.1.352/59x19-question-pasted.txt',
    'claude-2.1.352/59x19-question.txt',
    'claude-question/classic-pasted.txt',
    'claude-question/classic.txt',
    'claude-question/full-pasted.txt',
    'claude-question/full.txt',
    'cli-prompts/copilot-folder-trust.txt',
    'cli-prompts/copilot-permission.txt',
    'cli-prompts/qwen-permission.from-source.txt',
    'hermes-1.0.3-classic-approval.txt',
    'hermes-classic-approval.composed.txt',
    'hermes-classic-smart-deny.composed.txt',
    'kimi-0.39.0-approval.composed.txt',
    'muse-1.4.28-approval.txt',
  ]
  it.each(MENUS)('still reads the menu on %s', (name) => {
    const screen = readFileSync(join(__dirname, 'fixtures', name), 'utf8')
    const tail = screen.replace(/\s+$/, '').split('\n').slice(-25).join('\n')
    expect(menuIsOpen(tail, screen)).toBe(true)
  })
})
