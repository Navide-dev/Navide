import { describe, expect, it } from 'vitest'

import { matchAwaitingInput } from '../cliAwaitingInput'
import { reclaimBlockedBy } from '../idleReclaim'
import { fixture, NOW, quietPane, THRESHOLD } from './cliPromptDetect.helpers'

// Hermes Agent's dangerous-command approval, composed from its source
// (NousResearch/hermes-agent 8dda6c9f, 2026-12-13; not a signed-in capture):
// the classic interface's panel (hermes_cli/cli_tui_mixin.py, titled
// "⚠️  Dangerous Command", rows "❯ 1. Allow once" … "4. Deny") and the TUI's
// (ui-tui/src/components/prompts.tsx, "▸ 1. Allow once" … "4. Deny").
describe('hermes — dangerous-command approval (from source)', () => {
  const classic = fixture('hermes-classic-approval.composed.txt')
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
