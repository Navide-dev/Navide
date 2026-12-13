import { describe, expect, it } from 'vitest'

import { matchAwaitingInput } from '../cliAwaitingInput'
import { reclaimBlockedBy } from '../idleReclaim'
import { fixture, NOW, quietPane, THRESHOLD } from './cliPromptDetect.helpers'

// Devin CLI's tool approval, composed from its docs and binary (3000.17.16;
// not a signed-in capture). The option labels are the binary's ("Yes, allow
// once", "Yes, always allow `<cmd>` commands in …", "No, deny"), the number
// keys answer in one press (docs: reference/permissions), and the row shape
// ("❭ 1 …", no dot) is its sign-in picker's, the one list it shows signed out.
// The header line is a placeholder: nothing is matched on it.
describe('devin — tool approval (from docs and binary)', () => {
  const box = fixture('devin-command-approval.composed.txt')

  it('detects the approval list', () => {
    expect(matchAwaitingInput('devin', box)).toBe(true)
  })

  it('does not take its sign-in picker or prose for a prompt', () => {
    const signIn = ' How would you like to log in?\n ❭ 1 Log in with browser\n   2 Paste a token manually\n ↑↓ select · ↵ confirm · esc cancel'
    expect(matchAwaitingInput('devin', signIn)).toBe(false)
    expect(matchAwaitingInput('devin', 'Answer 1 Yes or 2 No when it asks.')).toBe(false)
  })

  it('keeps a pane waiting on it from being reclaimed', () => {
    expect(reclaimBlockedBy(quietPane('devin', box), THRESHOLD, NOW)).toBe('not-idle')
  })
})

// A reply listing the options has no cursor row, so nothing is waiting.
describe('devin — menu text in an ordinary reply', () => {
  it('takes a cursor row written either way, "❯ 1. Yes" or "❭ 1 Yes,"', () => {
    expect(matchAwaitingInput('devin', ' Run command?\n ❯ 1. Yes, allow once\n   2. No, deny')).toBe(true)
    expect(matchAwaitingInput('devin', ' Run command?\n   1. Yes, allow once\n ❯ 2. No, deny')).toBe(true)
    expect(matchAwaitingInput('devin', ' Run command?\n ❭ 1 Yes, allow once\n   2 No, deny')).toBe(true)
  })

  it('needs the cursor for the dotted form too', () => {
    expect(matchAwaitingInput('devin', '⏺ It asks 1. Yes, allow once or 2. No, deny; I would pick 1. Yes.')).toBe(false)
  })

  it('is not an approval', () => {
    const reply = '⏺ Devin will ask: 1 Yes, allow once 2 Yes, allow `ls` commands (this session) 5 No, deny. Pick 1.'
    expect(matchAwaitingInput('devin', reply)).toBe(false)
  })
})
