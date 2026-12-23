import { describe, expect, it } from 'vitest'

import { matchAwaitingInput } from '../cliAwaitingInput'
import { reclaimBlockedBy } from '../idleReclaim'
import { fixture, NOW, quietPane, THRESHOLD } from './cliPromptDetect.helpers'

// OpenClaw's TUI plugin approval, composed from its npm build (openclaw
// 2026.12.10, dist/tui-*.mjs: TuiChoicePrompt over pi-tui's SelectList, whose
// cursor row starts "→ "; not a signed-in capture). Once answered, the overlay
// closes and the chat log keeps only "plugin approval: allowed once".
describe('openclaw — plugin approval (from its build)', () => {
  const box = fixture('openclaw-plugin-approval.composed.txt')
  const answered = fixture('openclaw-plugin-approval-answered.composed.txt')

  it('detects the approval list', () => {
    expect(matchAwaitingInput('openclaw', box)).toBe(true)
    expect(matchAwaitingInput('openclaw', box.replace('→ Allow once', '  Allow once').replace('  Deny', '→ Deny'))).toBe(true)
  })

  it('lets go once the approval is answered', () => {
    expect(matchAwaitingInput('openclaw', answered)).toBe(false)
    expect(matchAwaitingInput('openclaw', 'You can allow once or deny it.')).toBe(false)
  })

  it('keeps a pane waiting on it from being reclaimed', () => {
    expect(reclaimBlockedBy(quietPane('openclaw', box), THRESHOLD, NOW)).toBe('not-idle')
    expect(reclaimBlockedBy(quietPane('openclaw', answered), THRESHOLD, NOW)).not.toBe('not-idle')
  })
})

// Only a select row under the cursor is the overlay. A reply naming the
// choices, even right after an answered approval's log line, is not.
describe('openclaw — menu text in an ordinary reply', () => {
  it('does not let an answered approval\'s log line vouch for a later arrow', () => {
    const answered = fixture('openclaw-plugin-approval-answered.composed.txt')
    expect(matchAwaitingInput('openclaw', `${answered}\n assistant\n   If it looks risky → Deny it.`)).toBe(false)
    expect(matchAwaitingInput('openclaw', ' system\n   plugin approval: denied\n assistant\n   → Deny it.')).toBe(false)
  })

  it('does not take an arrow in prose for the cursor', () => {
    expect(matchAwaitingInput('openclaw', ' assistant\n   If the command looks risky → Deny it.')).toBe(false)
    expect(matchAwaitingInput('openclaw', ' assistant\n   request → Allow once → done')).toBe(false)
  })

  it('still sees the overlay when a narrow pane cuts the descriptions', () => {
    expect(matchAwaitingInput('openclaw', 'plugin approval: Rewrite branch history\n→ Allow once\n  Always allow\n  Deny')).toBe(true)
  })

  it('is not an approval, and the answered log line does not revive it', () => {
    const reply = `${fixture('openclaw-plugin-approval-answered.composed.txt')}\n assistant\n`
      + '   Next time you can pick Allow once, Always allow or Deny.\n'
    expect(matchAwaitingInput('openclaw', reply)).toBe(false)
  })
})
