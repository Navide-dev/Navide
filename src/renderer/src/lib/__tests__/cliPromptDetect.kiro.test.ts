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

// A reply quoting the rows, cursor included, is not the select: the select is
// the last thing on screen.
describe('kiro — menu text in an ordinary reply', () => {
  it('still sees the select under a long status footer', () => {
    const footer = ' ↑↓ navigate · enter select · esc cancel · tab next field · '
      + 'ctrl+o show the full command · ctrl+t list the trusted tools for this agent · '
      + 'kiro-cli 3.10.2 · agent default · model auto · context 12% of 200k tokens · '
      + '/help for every command'
    expect(matchAwaitingInput('kiro', ` npm test\n ❯ Allow\n   Deny\n${footer}`)).toBe(true)
  })

  it('still sees the select with a key-hint footer under it', () => {
    expect(matchAwaitingInput('kiro', ' npm test\n ❯ Allow\n   Deny\n ↑↓ select · enter confirm · esc cancel')).toBe(true)
  })

  it('is not an approval', () => {
    const reply = ' > The menu shows ❯ Allow Deny when no rule can be saved; pick Deny there.\n'
    expect(matchAwaitingInput('kiro', reply)).toBe(false)
  })
})

// Kiro V3's first-launch "Trust this workspace?" question, composed from its
// docs and `kiro-cli chat --help` (3.10.2); not a capture. Where the cursor
// and the folder path sit on the real screen is unverified.
describe('kiro — workspace trust (from docs)', () => {
  const box = fixture('kiro-trust-workspace.composed.txt')

  it('detects the question with both of its choices', () => {
    expect(matchAwaitingInput('kiro', box)).toBe(true)
  })

  it('is not the question when a reply only mentions it', () => {
    expect(matchAwaitingInput('kiro', ' > Kiro asks "Trust this workspace?" the first time it opens a folder.')).toBe(false)
    expect(matchAwaitingInput('kiro', ' > Trust this workspace? Pick Trust, continue to go on.')).toBe(false)
  })

  it('keeps a pane waiting on it from being reclaimed', () => {
    expect(reclaimBlockedBy(quietPane('kiro', box), THRESHOLD, NOW)).toBe('not-idle')
  })
})
