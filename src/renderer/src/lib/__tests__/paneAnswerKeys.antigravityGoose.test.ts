import { describe, expect, it } from 'vitest'
import { matchAwaitingInput } from '../cliAwaitingInput'
import { resolveAnswerKeys, type PaneAnswer } from '../paneAnswerKeys'

const DOWN = '\x1b[B'
const UP = '\x1b[A'

function resolve(agentKey: string, answer: PaneAnswer, screen: string, awaitingKind: string | null = answer.kind) {
  return resolveAnswerKeys({ agentKey, displayStatus: 'awaiting', awaitingKind, screen, answer })
}

// The ask_question list as a capture shows it (agy 1.1.13; see cliAwaitingInput.test.ts).
const AGY_QUESTION = [
  'Question',
  '─────────────────────────────────────────────',
  'Question 1/1: Which branch should be pushed?',
  '> 1. (Recommended) Push the current test branch',
  '  2. Sync and push to main',
  '  3. Write-in...',
  '  ↑/↓ Navigate · enter Select · esc Skip',
].join('\n')

// cliclack's tool-approval select, composed from goose 1.63.0's strings (not a
// screen from a machine): cliclack shows the hint only on the cursor row.
const GOOSE_APPROVAL = [
  '◆  Goose would like to call the above tool, do you allow?',
  '│  ● Allow (Allow the tool call once)',
  '│  ○ Always Allow',
  '│  ○ Deny',
  '│  ○ Cancel',
  '└',
].join('\n')

describe('antigravity: answering the ask_question list', () => {
  it('is the screen the awaiting pattern matches', () => {
    expect(matchAwaitingInput('antigravity', AGY_QUESTION)).toBe(true)
  })

  it('moves the cursor to the option and presses Enter, one key per step', () => {
    expect(resolve('antigravity', { kind: 'question', option: 1 }, AGY_QUESTION)).toEqual({ ok: true, keys: '\r', steps: ['\r'] })
    expect(resolve('antigravity', { kind: 'question', option: 2 }, AGY_QUESTION)).toEqual({ ok: true, keys: `${DOWN}\r`, steps: [DOWN, '\r'] })
    const fromSecond = AGY_QUESTION.replace('> 1.', '  1.').replace('  2. Sync', '> 2. Sync')
    expect(resolve('antigravity', { kind: 'question', option: 1 }, fromSecond)).toEqual({ ok: true, keys: `${UP}\r`, steps: [UP, '\r'] })
  })

  it('leaves the write-in row, free text and multi-select to the computer', () => {
    expect(resolve('antigravity', { kind: 'question', option: 3 }, AGY_QUESTION).ok).toBe(false)
    expect(resolve('antigravity', { kind: 'question', option: 1, text: 'x' }, AGY_QUESTION).ok).toBe(false)
    expect(resolve('antigravity', { kind: 'multi', options: [1] }, AGY_QUESTION).ok).toBe(false)
  })

  it('has no yes/no to press, and refuses an option that is not on the list', () => {
    expect(resolve('antigravity', { kind: 'permission', choice: 'allow' }, AGY_QUESTION, 'permission').ok).toBe(false)
    expect(resolve('antigravity', { kind: 'question', option: 4 }, AGY_QUESTION).ok).toBe(false)
  })
})

describe('goose: answering the tool-approval select', () => {
  it('is the screen the awaiting pattern matches, under either heading', () => {
    expect(matchAwaitingInput('goose', GOOSE_APPROVAL)).toBe(true)
    const other = GOOSE_APPROVAL.replace('Goose would like to call the above tool, do you allow?', 'Do you allow this tool call?')
    expect(matchAwaitingInput('goose', other)).toBe(true)
    // Answered: cliclack rewrites ◆ to ◇.
    expect(matchAwaitingInput('goose', other.replace('◆', '◇'))).toBe(false)
  })

  it('allow presses Enter on "Allow" (once), wherever the cursor is', () => {
    expect(resolve('goose', { kind: 'permission', choice: 'allow' }, GOOSE_APPROVAL)).toEqual({ ok: true, keys: '\r', steps: ['\r'] })
    const onDeny = GOOSE_APPROVAL.replace('● Allow (', '○ Allow (').replace('○ Deny', '● Deny')
    expect(resolve('goose', { kind: 'permission', choice: 'allow' }, onDeny)).toEqual({ ok: true, keys: `${UP}${UP}\r`, steps: [UP, UP, '\r'] })
  })

  it('deny moves to "Deny" and presses Enter', () => {
    expect(resolve('goose', { kind: 'permission', choice: 'deny' }, GOOSE_APPROVAL)).toEqual({ ok: true, keys: `${DOWN}${DOWN}\r`, steps: [DOWN, DOWN, '\r'] })
    const onCancel = GOOSE_APPROVAL.replace('● Allow (', '○ Allow (').replace('○ Cancel', '● Cancel')
    expect(resolve('goose', { kind: 'permission', choice: 'deny' }, onCancel)).toEqual({ ok: true, keys: `${UP}\r`, steps: [UP, '\r'] })
  })

  it('never presses "Always Allow", and refuses without the select on screen', () => {
    const noOnce = GOOSE_APPROVAL.replace('│  ● Allow (Allow the tool call once)\n', '').replace('○ Always Allow', '● Always Allow')
    expect(resolve('goose', { kind: 'permission', choice: 'allow' }, noOnce).ok).toBe(false)
    expect(resolve('goose', { kind: 'permission', choice: 'allow' }, '> ').ok).toBe(false)
    expect(resolve('goose', { kind: 'question', option: 2 }, GOOSE_APPROVAL).ok).toBe(false)
  })
})

// A pane read as awaiting gets no messages and is never reclaimed: a reply
// quoting the prompt, or what is left once it was answered, must not match.
describe('antigravity', () => {
  it('does not read a reply that mentions a question number or the write-in row as awaiting', () => {
    expect(matchAwaitingInput('antigravity', '● Question 1/2: which branch should be pushed? I picked test.')).toBe(false)
    expect(matchAwaitingInput('antigravity', '● Pick 3. Write-in... to type your own answer.')).toBe(false)
  })
})

describe('goose', () => {
  it('does not read the heading without its select rows as awaiting', () => {
    expect(matchAwaitingInput('goose', 'The CLI then prints ◆  Goose would like to call the above tool, do you allow? and waits.')).toBe(false)
    expect(matchAwaitingInput('goose', 'The CLI then prints ◆  Do you allow this tool call? and waits.')).toBe(false)
  })

  it('does not read an answered approval as awaiting', () => {
    expect(matchAwaitingInput('goose', '◇  Goose would like to call the above tool, do you allow?\n│  Allow')).toBe(false)
  })
})

// Esc on agy's list is "Skip": it answers the question with nothing, so it is
// never what "deny" presses.
describe('antigravity: no Esc for a refusal', () => {
  it('refuses "deny" on a question with no "No" row, sending nothing', () => {
    const result = resolveAnswerKeys({
      agentKey: 'antigravity', displayStatus: 'awaiting', awaitingKind: 'question', screen: AGY_QUESTION,
      answer: { kind: 'permission', choice: 'deny' },
    })
    expect(result.ok).toBe(false)
    expect('keys' in result ? result.keys : '').not.toContain('\x1b')
  })
})
