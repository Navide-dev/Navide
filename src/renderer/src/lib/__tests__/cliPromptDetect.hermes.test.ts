import { describe, expect, it } from 'vitest'

import { matchAwaitingInput } from '../cliAwaitingInput'
import { reclaimBlockedBy } from '../idleReclaim'
import { fixture, NOW, quietPane, THRESHOLD } from './cliPromptDetect.helpers'

// Hermes Agent's dangerous-command approval. The classic panel is rendered
// from a real v1.0.3 `hermes chat` pane against a loopback stand-in model (no
// account, no provider call): "❯ 1. Allow once" … "4. Deny". The TUI box, the
// once/deny form and the answered screen are composed from its source
// (NousResearch/hermes-agent 8dda6c9f: ui-tui/src/components/prompts.tsx,
// hermes_cli/cli_tui_mixin.py), not captured.
describe('hermes — dangerous-command approval', () => {
  const classic = fixture('hermes-1.0.3-classic-approval.txt')
  const tui = fixture('hermes-tui-approval.composed.txt')
  const smartDeny = fixture('hermes-classic-smart-deny.composed.txt')
  const answered = fixture('hermes-classic-answered.composed.txt')

  it('detects the classic panel, its once/deny form and the TUI box', () => {
    expect(matchAwaitingInput('hermes', classic)).toBe(true)
    expect(matchAwaitingInput('hermes', smartDeny)).toBe(true)
    expect(matchAwaitingInput('hermes', tui)).toBe(true)
  })

  it('lets go once the panel is answered', () => {
    expect(matchAwaitingInput('hermes', answered)).toBe(false)
    expect(matchAwaitingInput('hermes', 'Choose 1. Allow once or deny it.')).toBe(false)
  })

  it('keeps a pane waiting on it from being reclaimed', () => {
    expect(reclaimBlockedBy(quietPane('hermes', classic), THRESHOLD, NOW)).toBe('not-idle')
    expect(reclaimBlockedBy(quietPane('hermes', tui), THRESHOLD, NOW)).toBe('not-idle')
    expect(reclaimBlockedBy(quietPane('hermes', answered), THRESHOLD, NOW)).not.toBe('not-idle')
  })
})

// A reply that talks about the panel is not the panel: without a cursor row
// and the panel's title or hint line, nothing is waiting.
describe('hermes — menu text in an ordinary reply', () => {
  it('is not an approval', () => {
    const reply = '☤ Hermes The approval panel offers 1. Allow once, 2. Allow for this session, '
      + '3. Add to permanent allowlist and 4. Deny. ❯ 1. Allow once is the default. ❯'
    expect(matchAwaitingInput('hermes', reply)).toBe(false)
  })
})
