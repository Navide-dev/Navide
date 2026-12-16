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
