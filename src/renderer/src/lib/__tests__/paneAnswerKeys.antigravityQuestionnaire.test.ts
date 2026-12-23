// agy's ask_question with several questions, answered one at a time from chat.
// Screens rewritten from the structure of a real capture (agy 1.1.13); the
// questions and rows are neutral stand-ins.
import { describe, expect, it } from 'vitest'
import { awaitingPromptText, parseMenuOptions, resolveAnswerKeys, stillOnMenu, writeAnswerSteps, type PaneAnswer } from '../paneAnswerKeys'

const DOWN = '\x1b[B'

const Q1 = [
  'Question',
  '──────────────────────────────────────────────────',
  'Question 1/2: Which area should be done first?',
  '> 1. Area A',
  '  2. Area B',
  '  3. Area C',
  '  4. Write-in...',
  '  ↑/↓ Navigate · enter Select · esc Skip',
].join('\n')

const Q2 = [
  'Question',
  '──────────────────────────────────────────────────',
  'Question 2/2: How should the work be split?',
  '> 1. Plan first, then build',
  '  2. Build straight away',
  '  3. Write-in...',
  '  ↑/↓ Navigate · ← Back · enter Select · esc Skip',
].join('\n')

// The Write-in row pressed: its text box opens under the list.
const Q2_WRITE_IN = Q2.replace('> 1. Plan first', '  1. Plan first').replace('  3. Write-in...', '> 3. Write-in...')
  .replace('  ↑/↓ Navigate · ← Back · enter Select · esc Skip', '  Your answer:\n  enter Submit · esc Back')

function resolve(answer: PaneAnswer, screen: string, expectedFrom?: string) {
  return resolveAnswerKeys({
    agentKey: 'antigravity', displayStatus: 'awaiting', awaitingKind: 'question', screen, answer,
    ...(expectedFrom ? { expected: expectedOf(expectedFrom) } : {}),
  })
}

function expectedOf(screen: string) {
  // What the card was built from: the same reading cli_get_status gives.
  return { prompt: awaitingPromptText(screen), options: parseMenuOptions(screen) }
}

describe('antigravity: a questionnaire answered one question at a time', () => {
  it('answers each question with its own keys, in order', () => {
    expect(resolve({ kind: 'question', option: 2 }, Q1, Q1)).toEqual({ ok: true, keys: `${DOWN}\r`, steps: [DOWN, '\r'] })
    expect(resolve({ kind: 'question', option: 1 }, Q2, Q2)).toEqual({ ok: true, keys: '\r', steps: ['\r'] })
  })

  it('does not answer a question that has been replaced by the next one', () => {
    const result = resolve({ kind: 'question', option: 2 }, Q2, Q1)
    expect(result).toMatchObject({ ok: false, errorCode: 'prompt-changed' })
  })

  it('answers the Write-in row with the reply text: the row, Enter, the text, Enter', () => {
    expect(resolve({ kind: 'question', option: 3, text: 'Split by owner' }, Q2, Q2)).toEqual({
      ok: true, keys: `${DOWN}${DOWN}\rSplit by owner\r`, steps: [DOWN, DOWN, '\r', 'Split by owner', '\r'],
    })
  })

  it('refuses text for a row that is not Write-in, and Write-in without text', () => {
    expect(resolve({ kind: 'question', option: 1, text: 'x' }, Q2).ok).toBe(false)
    expect(resolve({ kind: 'question', option: 3 }, Q2).ok).toBe(false)
  })

  it('holds between the steps while the Write-in box is open on the same question', () => {
    expect(stillOnMenu(Q2, 'awaiting', Q2_WRITE_IN)).toBe(true)
  })

  it('types nothing more once the screen moved to another question', async () => {
    const written: string[] = []
    const result = await writeAnswerSteps({
      steps: [DOWN, DOWN, '\r', 'Split by owner', '\r'],
      menu: Q2,
      read: () => ({ displayStatus: 'awaiting', screen: written.length < 2 ? Q2 : Q1 }),
      write: async (data) => {
        written.push(data)
        return { ok: true }
      },
      gapMs: 0,
    })
    expect(result).toBe('prompt-changed')
    expect(written).toEqual([DOWN, DOWN])
  })
})
