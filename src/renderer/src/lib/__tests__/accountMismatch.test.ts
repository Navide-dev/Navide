// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'

import { matchAwaitingInput } from '../cliAwaitingInput'
import { COPY_ON_ACCOUNT_MISMATCH_KEY, copyOnAccountMismatch, copySessionToCurrentLogin, readAccountMismatch } from '../accountMismatch'
import { decideStartupPrompt, readStartupPrompt } from '../startupPrompts'

// Claude Code 2.1.339's dialogs as they rendered in a 100-column pane (live
// PTY, 12-08, a session resumed under another login). Only the email differs.
const HISTORY = [
  '  ⎿  You\'ve hit your weekly limit · resets Dec 11 at 12pm (Asia/Taipei)',
  '     /usage-credits to finish what you’re working on.',
  '▔'.repeat(100),
]
const menuScreen = (cursor: 0 | 1 | 2 = 0): string => [
  ...HISTORY,
  '  This session belongs to another account',
  '',
  '  Started as    another account',
  '  Logged in as  someone@example.com',
  '',
  `  ${cursor === 0 ? '❯' : ' '} Exit Claude Code`,
  `  ${cursor === 1 ? '❯' : ' '} Change login`,
  `  ${cursor === 2 ? '❯' : ' '} Copy to someone@example.com and continue`,
  '',
  '  Enter to confirm · Esc to exit',
].join('\n')
const confirmScreen = (cursor: 0 | 1 = 1): string => [
  ...HISTORY,
  '  Copy this session to someone@example.com?',
  '',
  '  Continuing this conversation in a new account shares its history, including the files that',
  '  Claude read, with that account.',
  '',
  `  ${cursor === 0 ? '❯' : ' '} Continue`,
  `  ${cursor === 1 ? '❯' : ' '} Go Back`,
  '',
  '  Enter to confirm · Esc to cancel',
].join('\n')
const PROMPT = [...HISTORY, '⏺ OK', '─'.repeat(100), '❯ ', '─'.repeat(100), '  ⏵⏵ auto mode on'].join('\n')

describe('readAccountMismatch', () => {
  it('reads the menu, the login it would copy to and the cursor', () => {
    expect(readAccountMismatch('claude', menuScreen())).toEqual({
      stage: 'menu',
      startedAs: 'another account',
      loggedInAs: 'someone@example.com',
      options: ['Exit Claude Code', 'Change login', 'Copy to someone@example.com and continue'],
      cursorOn: 'Exit Claude Code',
    })
    expect(readAccountMismatch('claude', menuScreen(2))?.cursorOn).toBe('Copy to someone@example.com and continue')
  })

  it('reads the confirmation, whose cursor starts on Go Back', () => {
    expect(readAccountMismatch('claude', confirmScreen())).toMatchObject({
      stage: 'confirm', loggedInAs: 'someone@example.com', options: ['Continue', 'Go Back'], cursorOn: 'Go Back',
    })
  })

  it('does not take a quoted dialog, a prompt or another vendor for it', () => {
    expect(readAccountMismatch('claude', `${menuScreen()}\n${PROMPT}`)).toBeNull()
    expect(readAccountMismatch('claude', PROMPT)).toBeNull()
    expect(readAccountMismatch('codex', menuScreen())).toBeNull()
  })

  it('reads a menu wrapped by a narrow pane', () => {
    const narrow = menuScreen().replace('Copy to someone@example.com and continue', 'Copy to someone@example.com and con\ntinue')
    expect(readAccountMismatch('claude', narrow)?.stage).toBe('menu')
  })

  it('makes both dialogs read as awaiting, so nothing is typed into them', () => {
    expect(matchAwaitingInput('claude', menuScreen())).toBe(true)
    expect(matchAwaitingInput('claude', confirmScreen())).toBe(true)
  })
})

/** A fake CLI: the menu, then the confirmation, then the prompt. */
function fakeCli(opts: { start?: 'menu' | 'confirm'; deadAfter?: number } = {}) {
  let stage: 'menu' | 'confirm' | 'prompt' | 'exited' = opts.start ?? 'menu'
  let cursor = stage === 'menu' ? 0 : 1
  const sent: string[] = []
  const deps = {
    readScreen: () => (stage === 'menu' ? menuScreen(cursor as 0 | 1 | 2) : stage === 'confirm' ? confirmScreen(cursor as 0 | 1) : PROMPT),
    send: async (keys: string) => {
      if (opts.deadAfter !== undefined && sent.length >= opts.deadAfter) return false
      sent.push(keys)
      const last = stage === 'menu' ? 2 : 1
      if (keys === '\x1b[B') cursor = Math.min(last, cursor + 1)
      else if (keys === '\x1b[A') cursor = Math.max(0, cursor - 1)
      else if (keys === '\r') {
        if (stage === 'menu') {
          if (cursor === 2) { stage = 'confirm'; cursor = 1 } else stage = 'exited'
        } else if (stage === 'confirm') {
          if (cursor === 0) stage = 'prompt'; else { stage = 'menu'; cursor = 0 }
        }
      }
      return true
    },
    sleep: async () => {},
    settleMs: 0,
  }
  return { deps, sent, stage: () => stage }
}

describe('copySessionToCurrentLogin', () => {
  it('picks Copy, then Continue, and ends at the prompt', async () => {
    const cli = fakeCli()
    expect(await copySessionToCurrentLogin(cli.deps)).toBe(true)
    expect(cli.sent).toEqual(['\x1b[B', '\x1b[B', '\r', '\x1b[A', '\r'])
    expect(cli.stage()).toBe('prompt')
  })

  it('finishes a confirmation already on screen', async () => {
    const cli = fakeCli({ start: 'confirm' })
    expect(await copySessionToCurrentLogin(cli.deps)).toBe(true)
    expect(cli.sent).toEqual(['\x1b[A', '\r'])
  })

  it('never presses Enter on Exit when a key cannot be written', async () => {
    const cli = fakeCli({ deadAfter: 1 })
    expect(await copySessionToCurrentLogin(cli.deps)).toBe(false)
    expect(cli.sent).toEqual(['\x1b[B'])
    expect(cli.stage()).toBe('menu')
  })

  it('is false with no dialog on screen', async () => {
    const cli = fakeCli()
    const deps = { ...cli.deps, readScreen: () => PROMPT }
    expect(await copySessionToCurrentLogin(deps)).toBe(false)
    expect(cli.sent).toEqual([])
  })
})

describe('the dialog as a startup prompt', () => {
  it('is known as claude.session-other-account and never answered on its own', () => {
    const prompt = readStartupPrompt('claude', menuScreen())
    expect(prompt).toMatchObject({ kind: 'claude.session-other-account', cursorOn: 'Exit Claude Code' })
    expect(decideStartupPrompt(prompt!, { navideDirs: [], workspace: '/w' })).toEqual({
      action: 'block', why: 'the session belongs to another account',
    })
    expect(readStartupPrompt('claude', confirmScreen())?.kind).toBe('claude.session-other-account')
  })
})

describe('copyOnAccountMismatch', () => {
  afterEach(() => localStorage.removeItem(COPY_ON_ACCOUNT_MISMATCH_KEY))

  it('is on unless the user turns it off', () => {
    expect(copyOnAccountMismatch()).toBe(true)
    localStorage.setItem(COPY_ON_ACCOUNT_MISMATCH_KEY, 'false')
    expect(copyOnAccountMismatch()).toBe(false)
  })
})
