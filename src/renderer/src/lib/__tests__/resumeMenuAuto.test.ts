import { describe, expect, it } from 'vitest'
import { parseMenuOptions } from '../paneAnswerKeys'
import { normalizeResumeMenuAuto, resumeMenuAutoOption, resumeMenuModeFor, RESTART_RESUME_MENU_ON_ASK } from '../resumeMenuAuto'

// The rows as Claude Code 2.1.339 draws them (claudeResumeSummaryMenu.test.ts).
const MENU = [
  ' This session is 12h 3m old and 354.4k tokens.',
  '',
  ' ❯ 1. Resume from summary (instant, recommended)',
  '   2. Resume full session as-is',
  '',
  ' Enter to confirm · Esc to cancel',
].join('\n')

describe('normalizeResumeMenuAuto', () => {
  it('defaults to asking', () => {
    expect(normalizeResumeMenuAuto(undefined)).toBe('ask')
    expect(normalizeResumeMenuAuto('anything')).toBe('ask')
    expect(normalizeResumeMenuAuto('summary')).toBe('summary')
    expect(normalizeResumeMenuAuto('full')).toBe('full')
  })
})

describe('resumeMenuAutoOption', () => {
  const options = parseMenuOptions(MENU)

  it('leaves the menu to the user when asking', () => {
    expect(resumeMenuAutoOption('ask', options)).toBeNull()
  })

  it('picks the summary or the full conversation by its words, not its place', () => {
    expect(resumeMenuAutoOption('summary', options)).toBe(1)
    expect(resumeMenuAutoOption('full', options)).toBe(2)
    expect(resumeMenuAutoOption('summary', [...options].reverse())).toBe(2)
  })

  it('resumes on "Resume this conversation?" either way', () => {
    const rows = ['Resume', 'Start a new conversation']
    expect(resumeMenuAutoOption('summary', rows)).toBe(1)
    expect(resumeMenuAutoOption('full', rows)).toBe(1)
  })

  it('leaves a menu it does not know to the user', () => {
    expect(resumeMenuAutoOption('full', ['Yes', 'No'])).toBeNull()
    expect(resumeMenuAutoOption('full', ['Resume from summary (instant, recommended)'])).toBeNull()
  })
})

// 12-22 09:20: panes Navide moved to another account stopped on this menu.
// A menu Navide's own restart put up takes the summary when the user left the
// setting on asking (their decision, 12-22 09:31); a wake is asked as before.
describe('resumeMenuModeFor', () => {
  const options = parseMenuOptions(MENU)
  const answer = (cause: 'wake' | 'restart', setting: 'ask' | 'summary' | 'full', rows = options) =>
    resumeMenuAutoOption(resumeMenuModeFor(cause, setting), rows)

  it('answers a restart\'s menu with the summary when the setting asks', () => {
    expect(RESTART_RESUME_MENU_ON_ASK).toBe('summary')
    expect(resumeMenuModeFor('restart', 'ask')).toBe('summary')
    expect(answer('restart', 'ask')).toBe(1)
  })

  it('leaves a wake\'s menu to the user when the setting asks', () => {
    expect(resumeMenuModeFor('wake', 'ask')).toBe('ask')
    expect(answer('wake', 'ask')).toBeNull()
  })

  it('follows summary and full as set, whatever opened the pane', () => {
    for (const cause of ['wake', 'restart'] as const) {
      expect(answer(cause, 'summary')).toBe(1)
      expect(answer(cause, 'full')).toBe(2)
    }
  })

  it('presses nothing on a menu it does not know, even for a restart', () => {
    expect(answer('restart', 'ask', ['Yes', 'No'])).toBeNull()
    expect(answer('restart', 'full', ['Continue', 'Start over'])).toBeNull()
  })
})
