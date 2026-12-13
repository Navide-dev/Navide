import { describe, expect, it } from 'vitest'

import { matchAwaitingInput } from '../cliAwaitingInput'
import { reclaimBlockedBy } from '../idleReclaim'
import { fixture, NOW, quietPane, THRESHOLD } from './cliPromptDetect.helpers'

// goose's tool approval under GOOSE_MODE=approve, rendered from a real 1.63.0
// pane against a loopback stand-in model (no account, no provider call): rows
// Allow / Always Allow / Deny / Cancel, the focused row with its hint. The
// answered screen is composed: cliclack turns ◆ into ◇ once answered.
describe('goose — tool approval (1.63.0, local stand-in model)', () => {
  const box = fixture('goose-1.63.0-tool-approval.txt')
  const answered = fixture('goose-tool-approval-answered.composed.txt')

  it('detects the approval select', () => {
    expect(matchAwaitingInput('goose', box)).toBe(true)
  })

  it('lets go once the select is answered', () => {
    expect(matchAwaitingInput('goose', answered)).toBe(false)
  })

  it('keeps a pane waiting on it from being reclaimed', () => {
    expect(reclaimBlockedBy(quietPane('goose', box), THRESHOLD, NOW)).toBe('not-idle')
    expect(reclaimBlockedBy(quietPane('goose', answered), THRESHOLD, NOW)).not.toBe('not-idle')
  })
})

// The rows alone, or the question without cliclack's live ◆ marker, are not
// the select.
describe('goose — menu text in an ordinary reply', () => {
  it('is not an approval', () => {
    const reply = 'goose: it will ask "Goose would like to call the above tool, do you allow?" '
      + 'with ● Allow ○ Always Allow ○ Deny ○ Cancel.'
    expect(matchAwaitingInput('goose', reply)).toBe(false)
  })
})
