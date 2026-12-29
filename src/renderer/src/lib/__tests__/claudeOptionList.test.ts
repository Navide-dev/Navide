import { describe, expect, it } from 'vitest'
import { listAsksOther, listTakesAnswer } from '../claudeOptionList'

const RULE = '─'.repeat(100)
const LIST = [RULE, ' ☐ 顏色 ', '', '今天的報告要用哪一種顏色？', '', '❯ 1. 紅色', '     用紅色', '  2. 藍色', '     用藍色', '  3. Type something.', RULE, '  4. Chat about this', '', 'Enter to select · ↑/↓ to navigate · Esc to cancel'].join('\n')

describe('the question a list of options asks', () => {
  it.each([
    ['the one with its options', [{ options: ['紅色', '藍色'] }], false],
    ['one known by its words alone', [{ options: [] }], false],
    ['one with none of its options', [{ options: ['宋體', '黑體'] }], true],
    ['one of several answered together', [{ options: ['紅色'] }, { options: [] }], true],
  ])('%s', (_name, questions, other) => {
    expect(listTakesAnswer(LIST)).toBe(true)
    expect(listAsksOther(LIST, questions)).toBe(other)
  })

  it('is told by the list, not by what is said above it', () => {
    expect(listAsksOther(`⏺ 宋體 or 黑體?\n${LIST}`, [{ options: ['宋體', '黑體'] }])).toBe(true)
  })

  it('is asked of no other screen', () => {
    expect(listAsksOther(`${LIST}\n\n${RULE}\n❯ \n${RULE}\n  ? for shortcuts`, [{ options: ['宋體'] }])).toBe(false)
  })
})
