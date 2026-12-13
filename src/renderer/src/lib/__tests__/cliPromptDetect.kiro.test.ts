import { describe, expect, it } from 'vitest'

import { matchAwaitingInput } from '../cliAwaitingInput'
import { reclaimBlockedBy } from '../idleReclaim'
import { fixture, NOW, quietPane, THRESHOLD } from './cliPromptDetect.helpers'

// Kiro CLI's tool approval, composed from its docs (kiro.dev/docs/permissions,
// "Interactive approval flow": Allow, Always allow, Deny, Always deny; the
// always rows are hidden when no saved rule can be derived) and its signed-out
// screen (3.10.2: an unnumbered "❯ Yes / No" select). Not a signed-in capture;
// the header line is a placeholder that nothing is matched on.
describe('kiro — tool approval (from docs)', () => {
  const box = fixture('kiro-tool-approval.composed.txt')

  it('detects the approval select, with and without the always rows', () => {
    expect(matchAwaitingInput('kiro', box)).toBe(true)
    expect(matchAwaitingInput('kiro', ' rm -r ../work\n ❯ Allow\n   Deny')).toBe(true)
    expect(matchAwaitingInput('kiro', ' rm -r ../work\n   Allow\n ❯ Deny')).toBe(true)
  })

  it('does not take its sign-in select or prose for a prompt', () => {
    expect(matchAwaitingInput('kiro', '  You are not logged in. Login now?\n❯ Yes\n  No')).toBe(false)
    expect(matchAwaitingInput('kiro', 'Allow the change, or Deny it if unsure.')).toBe(false)
  })

  it('keeps a pane waiting on it from being reclaimed', () => {
    expect(reclaimBlockedBy(quietPane('kiro', box), THRESHOLD, NOW)).toBe('not-idle')
  })
})
