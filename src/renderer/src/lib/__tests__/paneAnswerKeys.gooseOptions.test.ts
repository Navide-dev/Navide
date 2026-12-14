// goose's select rows are the options the chat card and cli_get_status show.
import { describe, expect, it } from 'vitest'
import { parseMenuOptions, resolveAnswerKeys, type PaneAnswer } from '../paneAnswerKeys'

const DOWN = '\x1b[B'

const APPROVAL = [
  '◆  Goose would like to call the above tool, do you allow?',
  '│  ● Allow (Allow the tool call once)',
  '│  ○ Always Allow',
  '│  ○ Deny',
  '│  ○ Cancel',
  '└',
].join('\n')

function resolve(answer: PaneAnswer, screen = APPROVAL) {
  return resolveAnswerKeys({ agentKey: 'goose', displayStatus: 'awaiting', awaitingKind: 'permission', screen, answer })
}

describe('goose: the select rows as options', () => {
  it('reads every row, the hint on the cursor row left out', () => {
    expect(parseMenuOptions(APPROVAL)).toEqual(['Allow', 'Always Allow', 'Deny', 'Cancel'])
  })

  it('reads no rows without the ◆ question above them', () => {
    expect(parseMenuOptions('● Bash(npm test)\n  ⎿  12 passed\n● Done.')).toEqual([])
  })

  it('an option number moves to that row and presses Enter', () => {
    expect(resolve({ kind: 'question', option: 3 })).toEqual({ ok: true, keys: `${DOWN}${DOWN}\r`, steps: [DOWN, DOWN, '\r'] })
    expect(resolve({ kind: 'question', option: 1 })).toEqual({ ok: true, keys: '\r', steps: ['\r'] })
  })

  it('refuses the Always Allow row by number', () => {
    expect(resolve({ kind: 'question', option: 2 }).ok).toBe(false)
  })

  it('refuses a row that is not there', () => {
    expect(resolve({ kind: 'question', option: 5 }).ok).toBe(false)
  })
})
