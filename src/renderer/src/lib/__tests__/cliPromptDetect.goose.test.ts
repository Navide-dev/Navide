import { describe, expect, it } from 'vitest'

import { matchAwaitingInput } from '../cliAwaitingInput'
import { reclaimBlockedBy } from '../idleReclaim'
import { fixture, NOW, quietPane, THRESHOLD } from './cliPromptDetect.helpers'

// goose's tool approval under GOOSE_MODE=approve, composed from the 1.63.0
// binary's strings (rows Allow / Always Allow / Deny / Cancel; cliclack shows
// the focused row's hint and turns ◆ into ◇ once answered). Not a capture: a
// real prompt needs a model provider.
describe('goose — tool approval (from its binary)', () => {
  const box = fixture('goose-tool-approval.composed.txt')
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
