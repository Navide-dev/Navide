// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'

import { matchAwaitingInput } from '../cliAwaitingInput'
import {
  ACCOUNT_MISMATCH_SELF_ANSWER_MS,
  answerAccountMismatch,
  accountDialogAwaiting,
  answeringAccountMismatchItself,
  COPY_ON_ACCOUNT_MISMATCH_KEY,
  copyOnAccountMismatch,
  copySessionToCurrentLogin,
  type DialogKeys,
  KEY_ECHO_WAIT_MS,
  readAccountMismatch,
  RESUME_PROMPT_SETTLE_MS,
  resumeTypingHold,
} from '../accountMismatch'
import { RESUME_BOOT_MAX_MS, resumeBootHold } from '../resumeBoot'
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

// Windows (Twin Spark Lab admin, Navide 0.2.55, 12-10 22:50): every resumed
// Claude pane stopped here, read as idle, was never copied, and took the
// messages typed into it. Its footers are lower-case (Claude Code 2.1.341
// draws only this dialog's footer lower-case; the permission prompts there
// still read "Enter to confirm · Esc to cancel"), and the PTY log of the
// first paint has the spaces between words left out (the CLI moves the cursor
// over them). Emails stand in for the real login.
const WINDOWS_MENU = [
  '  This session belongs to another account',
  '',
  '  Started as    another account',
  '  Logged in as  x@y',
  '',
  '  ❯ Exit Claude Code',
  '    Change login',
  '    Copy to x@y and continue',
  '',
  '  enter to confirm · esc to exit',
].join('\n')
const WINDOWS_MENU_SQUEEZED = [
  'This session belongs to another account',
  'Started as    anotheraccount',
  'Logged in as  x@y',
  '❯Exit Claude Code',
  'Changelogin',
  'Copytox@yandcontinue',
  'enter to confirm · esc to exit',
].join('\n')
const WINDOWS_CONFIRM = [
  '  Copy this session to x@y?',
  '',
  '  Continuing this conversation in a new account shares its history, including the files that',
  '  Claude read, with that account.',
  '',
  '    Continue',
  '  ❯ Go Back',
  '',
  '  enter to confirm · esc to cancel',
].join('\n')

describe('the dialog as Windows drew it', () => {
  it('reads the menu with lower-case footers', () => {
    expect(readAccountMismatch('claude', WINDOWS_MENU)).toEqual({
      stage: 'menu',
      startedAs: 'another account',
      loggedInAs: 'x@y',
      options: ['Exit Claude Code', 'Change login', 'Copy to x@y and continue'],
      cursorOn: 'Exit Claude Code',
    })
  })

  it('reads it with the spaces between words left out', () => {
    expect(readAccountMismatch('claude', WINDOWS_MENU_SQUEEZED)).toMatchObject({
      stage: 'menu', loggedInAs: 'x@y', cursorOn: 'Exit Claude Code',
    })
  })

  it('reads the confirmation with a lower-case footer', () => {
    expect(readAccountMismatch('claude', WINDOWS_CONFIRM)).toMatchObject({
      stage: 'confirm', loggedInAs: 'x@y', cursorOn: 'Go Back',
    })
  })

  it('makes both read as awaiting', () => {
    expect(matchAwaitingInput('claude', WINDOWS_MENU)).toBe(true)
    expect(matchAwaitingInput('claude', WINDOWS_CONFIRM)).toBe(true)
  })

  it('still does not take a quoted one for it', () => {
    expect(readAccountMismatch('claude', `${WINDOWS_MENU}\n${PROMPT}`)).toBeNull()
  })
})

/** A fake CLI: the menu, then the confirmation, then the prompt. */
function fakeCli(opts: { start?: 'menu' | 'confirm'; deadAfter?: number; cursor?: number } = {}) {
  let stage: 'menu' | 'confirm' | 'prompt' | 'exited' = opts.start ?? 'menu'
  let cursor = opts.cursor ?? (stage === 'menu' ? 0 : 1)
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

/** A CLI whose screen shows each key `lagMs` after it went in (a window
 *  taking its output late, 12-11 01:09), and whose menus wrap at both ends
 *  as Claude Code's do: Down on the copy row lands on "Exit Claude Code". */
function laggingCli(lagMs: number) {
  type State = { stage: 'menu' | 'confirm' | 'prompt' | 'exited'; cursor: number }
  let clock = 0
  let live: State = { stage: 'menu', cursor: 0 }
  const shown: { at: number; state: State }[] = [{ at: -Infinity, state: live }]
  const sent: string[] = []
  const deps = {
    readScreen: () => {
      const { state } = shown.filter((s) => s.at + lagMs <= clock).at(-1)!
      return state.stage === 'menu' ? menuScreen(state.cursor as 0 | 1 | 2)
        : state.stage === 'confirm' ? confirmScreen(state.cursor as 0 | 1) : PROMPT
    },
    send: async (keys: string) => {
      sent.push(keys)
      const rows = live.stage === 'menu' ? 3 : 2
      let next: State = { ...live }
      if (keys === '\x1b[B') next.cursor = (live.cursor + 1) % rows
      else if (keys === '\x1b[A') next.cursor = (live.cursor + rows - 1) % rows
      else if (keys === '\r') {
        if (live.stage === 'menu') next = live.cursor === 2 ? { stage: 'confirm', cursor: 1 } : { stage: 'exited', cursor: 0 }
        else if (live.stage === 'confirm') next = live.cursor === 0 ? { stage: 'prompt', cursor: 0 } : { stage: 'menu', cursor: 0 }
      }
      live = next
      shown.push({ at: clock, state: live })
      return true
    },
    sleep: async (ms: number) => { clock += ms },
    settleMs: 700,
  }
  return { deps, sent, stage: () => live.stage, wait: (ms: number) => { clock += ms } }
}

describe('a screen that shows the keys late (12-11 01:09)', () => {
  it('waits for each key to show before the next, and never presses Enter on Exit', async () => {
    const cli = laggingCli(1_000)
    expect(await copySessionToCurrentLogin(cli.deps)).toBe(true)
    expect(cli.sent).toEqual(['\x1b[B', '\x1b[B', '\r', '\x1b[A', '\r'])
    expect(cli.stage()).toBe('prompt')
  })

  it('presses nothing more when the screen never catches up', async () => {
    const cli = laggingCli(KEY_ECHO_WAIT_MS * 4)
    expect(await copySessionToCurrentLogin(cli.deps)).toBe(false)
    expect(cli.sent).toEqual(['\x1b[B'])
    expect(cli.stage()).toBe('menu')
  })

  it('counts the keys an answer given up on left behind when the next one starts', async () => {
    const cli = laggingCli(KEY_ECHO_WAIT_MS + 5_000)
    const keys: { current: DialogKeys | null } = { current: null }
    expect(await copySessionToCurrentLogin({ ...cli.deps, keys })).toBe(false)
    cli.wait(1_000)
    // The screen still shows Exit; the Down that is on its way is counted.
    await copySessionToCurrentLogin({ ...cli.deps, keys })
    expect(cli.stage()).not.toBe('exited')
    expect(cli.sent.filter((k) => k === '\x1b[B')).toHaveLength(2)
  })

  it('counts a key whose write timed out, since it may still arrive', async () => {
    const cli = laggingCli(1_000)
    const keys: { current: DialogKeys | null } = { current: null }
    let timeouts = 1
    const send = async (k: string) => {
      const ok = await cli.deps.send(k)
      if (timeouts-- > 0) throw new Error('request timed out')
      return ok
    }
    await expect(copySessionToCurrentLogin({ ...cli.deps, send, keys })).rejects.toThrow()
    expect(await copySessionToCurrentLogin({ ...cli.deps, keys })).toBe(true)
    expect(cli.sent).toEqual(['\x1b[B', '\x1b[B', '\r', '\x1b[A', '\r'])
    expect(cli.stage()).toBe('prompt')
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

// 12-11: every pane a switch restarted pinged the chat "needs a confirmation"
// while Navide was still copying its session, seconds before it went on.
describe('accountDialogAwaiting', () => {
  // 12-11 screenshot run: Claude's own awaiting anchors match this dialog, so
  // the header still read "awaiting" while Navide was copying it.
  it('hides the dialog Navide is answering, though the anchors match it', () => {
    const boxMatched = matchAwaitingInput('claude', menuScreen())
    expect(boxMatched).toBe(true)
    expect(accountDialogAwaiting({ boxMatched, dialogUp: true, selfAnswering: true })).toBe(false)
  })

  it('shows it once Navide gives up, and leaves every other box as matched', () => {
    expect(accountDialogAwaiting({ boxMatched: true, dialogUp: true, selfAnswering: false })).toBe(true)
    expect(accountDialogAwaiting({ boxMatched: false, dialogUp: true, selfAnswering: false })).toBe(true)
    expect(accountDialogAwaiting({ boxMatched: true, dialogUp: false, selfAnswering: false })).toBe(true)
    expect(accountDialogAwaiting({ boxMatched: false, dialogUp: false, selfAnswering: false })).toBe(false)
  })
})

describe('answeringAccountMismatchItself', () => {
  const base = { copyAllowed: true, tries: 0, maxTries: 5, since: 1_000, now: 1_000 }

  it('holds while copying is allowed and answers are left', () => {
    expect(answeringAccountMismatchItself(base)).toBe(true)
    expect(answeringAccountMismatchItself({ ...base, tries: 4 })).toBe(true)
  })

  it('lets go once every answer has been tried, or copying is off', () => {
    expect(answeringAccountMismatchItself({ ...base, tries: 5 })).toBe(false)
    expect(answeringAccountMismatchItself({ ...base, copyAllowed: false })).toBe(false)
  })

  it('lets go after the ceiling even when no answer counted (the keys kept timing out)', () => {
    const late = base.since + ACCOUNT_MISMATCH_SELF_ANSWER_MS
    expect(answeringAccountMismatchItself({ ...base, now: late - 1 })).toBe(true)
    expect(answeringAccountMismatchItself({ ...base, now: late })).toBe(false)
  })
})

describe('answerAccountMismatch (cli_answer_prompt)', () => {
  it('refuses Exit Claude Code, the row the cursor starts on, and writes nothing', async () => {
    const cli = fakeCli()
    expect(await answerAccountMismatch(1, cli.deps, true)).toMatchObject({ ok: false, errorCode: 'exit-refused' })
    expect(cli.sent).toEqual([])
    expect(cli.stage()).toBe('menu')
  })

  it('leaves Change login to the user', async () => {
    const cli = fakeCli()
    expect(await answerAccountMismatch(2, cli.deps, true)).toMatchObject({ ok: false, errorCode: 'computer-only' })
    expect(cli.sent).toEqual([])
  })

  it('copies on option 3 and on Continue', async () => {
    const menu = fakeCli()
    expect(await answerAccountMismatch(3, menu.deps, true)).toEqual({ ok: true, copied: true })
    expect(menu.stage()).toBe('prompt')
    const confirm = fakeCli({ start: 'confirm' })
    expect(await answerAccountMismatch(1, confirm.deps, true)).toEqual({ ok: true, copied: true })
    expect(confirm.stage()).toBe('prompt')
  })

  it('leaves the copy to the user when copying is turned off', async () => {
    const menu = fakeCli()
    expect(await answerAccountMismatch(3, menu.deps, false)).toMatchObject({ ok: false, errorCode: 'copy-disabled' })
    const confirm = fakeCli({ start: 'confirm' })
    expect(await answerAccountMismatch(1, confirm.deps, false)).toMatchObject({ ok: false, errorCode: 'copy-disabled' })
    expect(menu.sent).toEqual([])
    expect(confirm.sent).toEqual([])
    // Go Back shares nothing.
    expect(await answerAccountMismatch(2, confirm.deps, false)).toEqual({ ok: true, copied: false })
  })

  it('moves to the copy row from wherever the cursor is, and never presses Enter on Exit', async () => {
    const fromLogin = fakeCli({ cursor: 1 })
    expect(await answerAccountMismatch(3, fromLogin.deps, true)).toEqual({ ok: true, copied: true })
    expect(fromLogin.sent).toEqual(['\x1b[B', '\r', '\x1b[A', '\r'])
    expect(fromLogin.stage()).toBe('prompt')
    const onCopy = fakeCli({ cursor: 2 })
    expect(await answerAccountMismatch(3, onCopy.deps, true)).toEqual({ ok: true, copied: true })
    expect(onCopy.sent).toEqual(['\r', '\x1b[A', '\r'])
    expect(onCopy.stage()).toBe('prompt')
  })

  it('presses Go Back as asked', async () => {
    const cli = fakeCli({ start: 'confirm' })
    expect(await answerAccountMismatch(2, cli.deps, true)).toEqual({ ok: true, copied: false })
    expect(cli.sent).toEqual(['\r'])
    expect(cli.stage()).toBe('menu')
  })

  it('refuses a row that is not there, or a dialog that is gone', async () => {
    const cli = fakeCli()
    expect(await answerAccountMismatch(4, cli.deps, true)).toMatchObject({ ok: false, errorCode: 'invalid-answer' })
    const gone = { ...cli.deps, readScreen: () => PROMPT }
    expect(await answerAccountMismatch(3, gone, true)).toMatchObject({ ok: false, errorCode: 'prompt-changed' })
    expect(cli.sent).toEqual([])
  })
})

// IDA指揮, 12-09 09:31 (App 0.2.54, Claude Code 2.1.339): woken with 15
// messages queued, it was spawned with --resume at 09:31:35.5; one message was
// written 3 s later while the CLI was not yet reading (pty input blocked
// 6.5 s), the dialog read it, and the CLI exited with code 0 at 09:31:48.6 —
// four wakes in a row, one message lost each time.
describe('waking a pane with messages queued', () => {
  const BOOTING = '/Users/me/.zshrc:source:28: no such file or directory'
  const SPAWN = 1_000_000

  it('lets the message through the old boot hold, and the dialog takes its Enter as Exit', async () => {
    // A push channel announced before the dialog is drawn opens resumeBootHold.
    expect(resumeBootHold({ hasPty: true, resumeSpawnedAt: SPAWN, pushReady: true, lastSignalAt: 0, now: SPAWN + 3_000 })).toBe(false)
    const cli = fakeCli()
    await cli.deps.send('[Navide MSG] from: IDA統籌')
    await cli.deps.send('\r')
    expect(cli.stage()).toBe('exited')
  })

  it('holds every message until the dialog is answered and the prompt stays up', () => {
    // [second after spawn, screen, PTY not reading]
    const timeline: Array<[number, string, boolean]> = [
      [1, BOOTING, false],
      [3, BOOTING, true],
      [5, PROMPT, false], // the conversation and its input box repaint first
      [6, menuScreen(0), false], // then the dialog, its cursor on Exit
      [7, menuScreen(0), false],
      [8, confirmScreen(1), false],
      [9, PROMPT, false], // copied: the prompt is back
      [10, PROMPT, false],
      [11, PROMPT, false],
      [12, PROMPT, false],
    ]
    let promptSince = 0
    const opened: number[] = []
    for (const [second, screen, inputBlocked] of timeline) {
      const verdict = resumeTypingHold({
        agentKey: 'claude', screen, resumeSpawnedAt: SPAWN, windowMs: RESUME_BOOT_MAX_MS,
        inputBlocked, promptSince, now: SPAWN + second * 1_000,
      })
      promptSince = verdict.promptSince
      if (!verdict.hold) opened.push(second)
    }
    expect(RESUME_PROMPT_SETTLE_MS).toBe(3_000)
    expect(opened).toEqual([12])
  })

  it('holds while the dialog is up, whatever the menu cursor is on', () => {
    for (const cursor of [0, 1, 2] as const) {
      expect(resumeTypingHold({
        agentKey: 'claude', screen: menuScreen(cursor), resumeSpawnedAt: SPAWN, windowMs: RESUME_BOOT_MAX_MS,
        inputBlocked: false, promptSince: SPAWN + 1, now: SPAWN + 10_000,
      })).toEqual({ hold: true, promptSince: 0 })
    }
  })

  it('does not count a prompt seen before this spawn', () => {
    expect(resumeTypingHold({
      agentKey: 'claude', screen: PROMPT, resumeSpawnedAt: SPAWN, windowMs: RESUME_BOOT_MAX_MS,
      inputBlocked: false, promptSince: SPAWN - 60_000, now: SPAWN + 5_000,
    })).toEqual({ hold: true, promptSince: SPAWN + 5_000 })
  })

  it('applies only to a resumed Claude Code pane inside the boot window', () => {
    const base = { screen: BOOTING, windowMs: RESUME_BOOT_MAX_MS, inputBlocked: false, promptSince: 0 }
    expect(resumeTypingHold({ ...base, agentKey: 'codex', resumeSpawnedAt: SPAWN, now: SPAWN + 1_000 }).hold).toBe(false)
    expect(resumeTypingHold({ ...base, agentKey: 'claude', resumeSpawnedAt: 0, now: SPAWN }).hold).toBe(false)
    expect(resumeTypingHold({ ...base, agentKey: 'claude', resumeSpawnedAt: SPAWN, now: SPAWN + RESUME_BOOT_MAX_MS }).hold).toBe(false)
  })
})

describe('a resumed pane whose box holds a multi-row draft', () => {
  const SPAWN = 1_000_000
  const draftBox = (rows: number) => [
    ...HISTORY, '─'.repeat(100), '❯ first line of a draft',
    ...Array.from({ length: rows - 1 }, (_, i) => `  draft line ${i + 2}`), '─'.repeat(100), '  ⏵⏵ auto mode on',
  ].join('\n')

  it('counts as the prompt, so the hold lets go after the settle time, not the whole boot window', () => {
    let promptSince = 0
    const opened: number[] = []
    for (const second of [4, 5, 6, 7, 8]) {
      const verdict = resumeTypingHold({
        agentKey: 'claude', screen: draftBox(5), resumeSpawnedAt: SPAWN, windowMs: RESUME_BOOT_MAX_MS,
        inputBlocked: false, promptSince, now: SPAWN + second * 1_000,
      })
      promptSince = verdict.promptSince
      if (!verdict.hold) opened.push(second)
    }
    // Whose draft it is stays the messaging gate's `typing` hold.
    expect(opened).toEqual([7, 8])
  })

  it('waits at most the boot window when no box can be read at all', () => {
    const open = (at: number) => !resumeTypingHold({
      agentKey: 'claude', screen: BOOTING_NO_BOX, resumeSpawnedAt: SPAWN, windowMs: RESUME_BOOT_MAX_MS,
      inputBlocked: false, promptSince: 0, now: SPAWN + at,
    }).hold
    expect(open(RESUME_BOOT_MAX_MS - 1)).toBe(false)
    expect(open(RESUME_BOOT_MAX_MS)).toBe(true)
  })
})
const BOOTING_NO_BOX = [...HISTORY, '⏺ still repainting'].join('\n')
