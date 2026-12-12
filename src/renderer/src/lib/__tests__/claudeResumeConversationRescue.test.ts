import { describe, it, expect } from 'vitest'
import { diagnosePane, screenShowsResumeMenu, type RescueInput } from '../paneRescue'

// "Resume this conversation?" (the cold-cache resume dialog) already reads as
// awaiting, but cli_rescue_pane said healthy for a pane parked on it, the same
// bug as the resume-from-summary menu (12-12). Screen as in
// claudeResumeQuotaDialog.test.ts.
const COLD_RESUME = [
  ' Resume this conversation?',
  '',
  ' This conversation has been inactive for 3d 4h and is 412.3k tokens long.',
  ' Resuming it will use about 38% of your 5-hour usage limit.',
  '',
  ' ❯ 1. Resume',
  '   2. Start a new conversation',
  '      Claude can look this one up if you refer to it later',
  '',
  ' Enter to confirm · Esc to resume',
].join('\n')

const RULE = '────────────────────────────────────────'

describe('cli_rescue_pane on the "Resume this conversation?" dialog', () => {
  it('reads the dialog off the screen, not prose or a quote of it', () => {
    expect(screenShowsResumeMenu(COLD_RESUME)).toBe(true)
    expect(screenShowsResumeMenu(COLD_RESUME.replace('❯', '>'))).toBe(true)
    expect(screenShowsResumeMenu('Resume this conversation? Start a new conversation if it is too long.')).toBe(false)
    expect(screenShowsResumeMenu([COLD_RESUME, '', RULE, '❯ ', RULE].join('\n'))).toBe(false)
  })

  it('says the pane waits on a menu answer, for the user, and does nothing to it', () => {
    const input: RescueInput = {
      status: 'awaiting', hasPty: true, deadBefore: false, accountDialog: false, staleLimitMenu: false,
      loginExpired: false, wrongAccount: false, queued: 1, deliveryOpen: false, realized: true,
      updatePrompt: 'none', trustPrompt: 'none', quotaOut: false, hungSince: null, liveWork: false,
      taskDone: false, queuedWaitMs: 10 * 60_000, ptyQuietMs: null,
      resumeMenu: screenShowsResumeMenu(COLD_RESUME),
    }
    const d = diagnosePane(input)
    expect(d.needsUser).toEqual(['resume-menu'])
    expect(d.remedies).toEqual([])
  })
})
