import { describe, it, expect } from 'vitest'
import { matchAwaitingInput } from '../cliAwaitingInput'
import { awaitingPromptText, parseMenuOptions, resolveAnswerKeys, type PaneAnswer } from '../paneAnswerKeys'
import { diagnosePane, screenShowsResumeMenu, type RescueInput } from '../paneRescue'

// Claude Code 2.1.339 stops a resumed old, large session on this menu before
// it takes any input. It has two options and no "Don't ask me again", so the
// 2.1.304 anchor never matched: the pane read idle and busy, cli_get_status
// gave no awaitingPrompt/awaitingOptions/prompt_fingerprint, queued messages
// waited, and cli_rescue_pane said healthy (Windows, qa-bloomtap, 12-12 16:25).
// Header from that report; the option rows and the body line are the strings
// in the 2.1.339 binary.
const MENU = [
  ' This session is 12h 3m old and 354.4k tokens.',
  '',
  ' Resuming the full session uses a lot of your usage limits. Resuming from a summary uses less.',
  '',
  ' ❯ 1. Resume from summary (instant, recommended)',
  '   2. Resume full session as-is',
  '',
  ' Enter to confirm · Esc to cancel',
].join('\n')

const NO_FOOTER = MENU.split('\n').slice(0, -2).join('\n')
const WINDOWS = MENU.replace('❯', '>')

const RULE = '────────────────────────────────────────'
const STATUS_LINE = '  C:\\work\\bloomtap · main · Opus 5.5 · 12% context'

describe('claude resume-from-summary menu (2.1.339) reads as awaiting', () => {
  it.each([
    ['the menu', MENU],
    ['the menu with no footer', NO_FOOTER],
    ['the menu with the Windows cursor', WINDOWS],
  ])('matches %s', (_name, screen) => {
    expect(matchAwaitingInput('claude', screen)).toBe(true)
    expect(matchAwaitingInput('claude', `${screen}\n\n${STATUS_LINE}`)).toBe(true)
  })

  it('matches the menu drawn in a box', () => {
    const boxed = ['╭' + '─'.repeat(98) + '╮', ...MENU.split('\n').map((l) => `│${l}`), '╰' + '─'.repeat(98) + '╯'].join('\n')
    expect(matchAwaitingInput('claude', boxed)).toBe(true)
  })

  it('does not match the menu quoted above the idle input box', () => {
    expect(matchAwaitingInput('claude', [MENU, '', RULE, '❯ ', RULE, STATUS_LINE].join('\n'))).toBe(false)
  })

  it('does not match a draft that names the options', () => {
    const draft = ['', RULE, '❯ pick Resume from summary, not Resume full session as-is', RULE, STATUS_LINE].join('\n')
    expect(matchAwaitingInput('claude', draft)).toBe(false)
  })

  it('does not match prose about the options', () => {
    expect(matchAwaitingInput('claude', 'I would Resume from summary rather than Resume full session as-is.')).toBe(false)
  })

  it('gives cli_get_status a prompt and both options', () => {
    expect(awaitingPromptText(MENU)).toContain('This session is 12h 3m old and 354.4k tokens.')
    expect(parseMenuOptions(MENU)).toEqual(['Resume from summary (instant, recommended)', 'Resume full session as-is'])
  })
})

describe('claude resume-from-summary menu: what an answer may press', () => {
  const resolve = (answer: PaneAnswer) =>
    resolveAnswerKeys({ agentKey: 'claude', displayStatus: 'awaiting', awaitingKind: answer.kind, screen: MENU, answer })

  it('answers by option number', () => {
    expect(resolve({ kind: 'question', option: 1 }).ok).toBe(true)
    expect(resolve({ kind: 'question', option: 2 }).ok).toBe(true)
  })

  it('refuses allow/deny: there is no Yes or No to press', () => {
    expect(resolve({ kind: 'permission', choice: 'allow' }).ok).toBe(false)
  })
})

describe('cli_rescue_pane on the resume-from-summary menu', () => {
  const base: RescueInput = {
    status: 'awaiting', hasPty: true, deadBefore: false, accountDialog: false, staleLimitMenu: false,
    loginExpired: false, wrongAccount: false, queued: 1, deliveryOpen: false, realized: true,
    updatePrompt: 'none', trustPrompt: 'none', quotaOut: false, hungSince: null, liveWork: false,
    taskDone: false, queuedWaitMs: 10 * 60_000, ptyQuietMs: null,
  }

  it('reads the menu off the screen, not prose or a draft about it', () => {
    expect(screenShowsResumeMenu(MENU)).toBe(true)
    expect(screenShowsResumeMenu(`${MENU}\n\n${STATUS_LINE}`)).toBe(true)
    expect(screenShowsResumeMenu('I would Resume from summary rather than Resume full session as-is.')).toBe(false)
    expect(screenShowsResumeMenu([MENU, '', RULE, '❯ ', RULE].join('\n'))).toBe(false)
  })

  it('says the pane waits on a menu answer, for the user, and does nothing to it', () => {
    const d = diagnosePane({ ...base, resumeMenu: true })
    expect(d.problems).toEqual(['resume-menu'])
    expect(d.needsUser).toEqual(['resume-menu'])
    expect(d.remedies).toEqual([])
  })

  it('leaves other panes as they were', () => {
    expect(diagnosePane({ ...base, status: 'idle', queued: 0, queuedWaitMs: null, deliveryOpen: true }).problems).toEqual([])
  })
})
