import { describe, expect, it } from 'vitest'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { menuIsOpen, menuIsScrolled } from '../paneAnswerKeys'

// A numbered menu the CLI has open with rows scrolled out of view (Claude
// Code's model picker in a pane too short for it): the Formatted view shows
// the screen for it, where the card reads no options.

const ROOT = join(__dirname, 'fixtures')
const names = (readdirSync(ROOT, { recursive: true }) as string[]).filter((n) => n.endsWith('.txt')).sort()
const rows = (name: string): string[] => readFileSync(join(ROOT, name), 'utf8').replace(/\n$/, '').split('\n')
const scrolled = (lines: string[]): boolean => menuIsScrolled(lines.join('\n'), lines.join('\n'))
const OLD_LIST = ['⏺ Two things changed:', '  1. The colour of the button', '  2. The width of the panel', '']

// The model picker, its cursor on row 4 of 5, in panes 12, 16 and 24 rows high;
// in two of the 12-row ones the cursor's row is out of view as well.
const PICKERS = names.filter((n) => /^claude-2\.1\.329\/(?:classic|full)\/\d+x\d+-e[12]\.txt$/.test(n))

describe('menuIsScrolled', () => {
  it('has the model picker at each height', () => {
    expect(PICKERS).toHaveLength(12)
    expect(new Set(PICKERS.map((n) => /x(\d+)-/.exec(n)![1]))).toEqual(new Set(['12', '16', '24']))
  })

  it.each(PICKERS)('%s: row 1 is out of view, so no options are read, and it is a scrolled menu', (name) => {
    const screen = rows(name).slice(-25)
    expect(menuIsOpen(screen.join('\n'), screen.join('\n'))).toBe(false)
    expect(scrolled(screen)).toBe(true)
  })

  it.each(PICKERS)('%s: under an older list too', (name) => {
    expect(scrolled([...OLD_LIST, ...rows(name).slice(-21)])).toBe(true)
  })

  it('is no other captured screen', () => {
    const others = names.filter((n) => !PICKERS.includes(n))
    expect(others.length).toBeGreaterThan(100)
    expect(others.filter((name) => scrolled(rows(name).slice(-25)))).toEqual([])
    expect(others.filter((name) => scrolled([...OLD_LIST, ...rows(name).slice(-21)]))).toEqual([])
  })

  it('reads a picker with only its first row in view', () => {
    expect(scrolled(['Select model', '  ❯ 1. Default ✔', '    ↓ 4 more', '', '  Enter to save · Esc to cancel'])).toBe(true)
  })

  it('takes a list in a reply or one the user sent for no menu', () => {
    const RULE = '─'.repeat(40)
    const BOX = [RULE, '❯ ', RULE, '  ? for shortcuts']
    expect(scrolled([...OLD_LIST, ...BOX])).toBe(false)
    expect(scrolled(['❯ 4. Make it blue', '  5. Make it wide', '', '⏺ Done.', '', ...BOX])).toBe(false)
    expect(scrolled(['    ↑ 3 more', '❯ 4. Make it blue', '', '⏺ Done.', '', ...BOX])).toBe(false)
    expect(scrolled(['⏺ See the list:', '  ↑ 3 more', '  4. Make it blue', '', ...BOX])).toBe(false)
  })

  it('takes a list at the end of a reply for no menu, right above an input box that holds more than it shows', () => {
    const box = ['─── ↑ 7 more ───', '  …and the last words', '────────────']
    expect(scrolled(['⏺ The plan:', '  1. Make it blue', '  2. Make it wide', ...box])).toBe(false)
    expect(scrolled(['⏺ The rest:', '  4. Make it blue', '  5. Make it wide', ...box])).toBe(false)
  })

  it('takes a menu with every row in view for one that is not scrolled', () => {
    expect(scrolled(['Select model', '❯ 1. Default', '  2. Opus', '', 'Enter to confirm · Esc to exit'])).toBe(false)
  })
})
