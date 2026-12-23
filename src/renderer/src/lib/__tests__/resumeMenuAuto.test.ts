import { describe, expect, it } from 'vitest'
import { parseMenuOptions } from '../paneAnswerKeys'
import { normalizeResumeMenuAuto, resumeMenuAutoOption } from '../resumeMenuAuto'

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
