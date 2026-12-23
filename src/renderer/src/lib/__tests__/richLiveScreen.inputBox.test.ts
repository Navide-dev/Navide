import { describe, expect, it } from 'vitest'
import { inputBoxRows } from '../richLiveScreen'

const hidden = (rows: string[]) => [...inputBoxRows(rows)].sort((a, b) => a - b)
const RULE = '─'.repeat(40)

describe('inputBoxRows', () => {
  it('leaves out a ruled input box and the key hints under it', () => {
    const rows = ['⏺ Done.', '', RULE, '> ', RULE, '  ? for shortcuts                 auto · Opus']
    expect(hidden(rows)).toEqual([2, 3, 4, 5])
  })

  it('leaves out a framed input box and keeps the footer it cannot name', () => {
    const rows = ['output', '╭──────────╮', '│ > Type your message │', '╰──────────╯', '~/repo   no sandbox   model']
    expect(hidden(rows)).toEqual([1, 2, 3])
  })

  it('leaves out an input that wraps onto more rows', () => {
    expect(hidden([RULE, '> line one', '  line two', RULE])).toEqual([0, 1, 2, 3])
  })

  it('keeps what a dead CLI printed after its box', () => {
    const rows = ['⏺ Done.', '', RULE, '> ', RULE, '  ? for shortcuts', '', 'Session ended.']
    expect(hidden(rows)).toEqual([2, 3, 4, 5, 6])
  })

  it('keeps a menu whole, the option on the cursor included', () => {
    expect(hidden(['Select model', '', '❯ 1. Default', '  2. Sonnet', '', 'Enter to confirm · Esc to exit'])).toEqual([])
    expect(hidden(['Do you want to proceed?', '  1. Yes', '❯ 2. No', '', 'Esc to cancel'])).toEqual([])
  })

  it('keeps everything when the input line has no frame around it', () => {
    expect(hidden(['output', '', '› ', '', '⏎ send'])).toEqual([])
  })

  it('keeps everything when output sits between the input line and a rule', () => {
    expect(hidden([RULE, '> fix it', '⏺ Done.', RULE])).toEqual([])
  })

  it('keeps a screen with no input line', () => {
    expect(hidden(['Session ended.'])).toEqual([])
  })
})

import { cardColumn, cursorMoveKeys, screenCardRows } from '../richLiveScreen'

const rowsOf = (lines: string[]) => lines.map((t) => ({ runs: t ? [{ text: t, style: '' }] : [] }))

describe('screenCardRows', () => {
  it('drops the input box, frame-only rows and a panel\'s edges, keeping one blank between blocks', () => {
    const rows = screenCardRows(rowsOf(['╭────╮', '│ Bash command │', '│ │', '│ │', '│ Do you want to proceed? │', '╰────╯', '', RULE, '> ', RULE, '  ? for shortcuts']))
    expect(rows.map((r) => r.text)).toEqual(['Bash command', '', 'Do you want to proceed?'])
  })

  it('keeps each row\'s place on the screen and the cells cut off its left edge, for a click', () => {
    const rows = screenCardRows(rowsOf(['', '╭────╮', '│ 選項 Theme │', '╰────╯']))
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({ text: '選項 Theme', screenRow: 2, cut: 2 })
    // "選項 " is five cells wide: T sits at column 2 + 5.
    expect(cardColumn(rows[0], 3)).toBe(7)
  })

  it('marks rows with columns or inner drawings as aligned', () => {
    const rows = screenCardRows(rowsOf(['Settings', '  Theme      Light', '  a ┼ b']))
    expect(rows.map((r) => r.aligned)).toEqual([false, true, true])
  })
})

describe('cursorMoveKeys', () => {
  const rows = screenCardRows(rowsOf(['Settings', '', '  Auto-compact  true', '❯ Theme         Light', '  Output style  default', '', 'Esc to close']))
  const at = (text: string) => rows.findIndex((r) => r.text.includes(text))

  it('moves down or up through option rows to the one clicked', () => {
    expect(cursorMoveKeys(rows, at('Output style'))).toBe('\x1b[B')
    expect(cursorMoveKeys(rows, at('Auto-compact'))).toBe('\x1b[A')
  })

  it('sends nothing for a row that is not an option, the cursor\'s own row, or a list with no cursor', () => {
    expect(cursorMoveKeys(rows, at('Settings'))).toBeNull()
    expect(cursorMoveKeys(rows, at('Esc to close'))).toBeNull()
    expect(cursorMoveKeys(rows, at('Theme'))).toBeNull()
    expect(cursorMoveKeys(screenCardRows(rowsOf(['a', 'b'])), 1)).toBeNull()
  })
})
