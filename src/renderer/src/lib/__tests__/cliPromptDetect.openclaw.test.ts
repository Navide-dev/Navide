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
