/**
 * accountMismatch.ts
 *
 * Claude Code's "This session belongs to another account" dialog. It comes up
 * when a session is resumed (or keeps running) under a login other than the
 * one that started it — which is exactly what an account switch does to a
 * pane. Until it is answered the CLI takes no turn, and Enter alone picks its
 * default, "Exit Claude Code".
 *
 * Measured on Claude Code 2.1.339 (12-08, pane logs and a live PTY):
 *
 *   This session belongs to another account
 *   Started as    another account
 *   Logged in as  user@example.com
 *   ❯ Exit Claude Code
 *     Change login
 *     Copy to user@example.com and continue
 *   Enter to confirm · Esc to exit
 *
 * "Copy to … and continue" asks once more, its cursor on "Go Back":
 *
 *   Copy this session to user@example.com?
 *   Continuing this conversation in a new account shares its history,
 *   including the files that Claude read, with that account.
 *     Continue
 *   ❯ Go Back
 *   Enter to confirm · Esc to cancel
 *
 * Continue carries the conversation on in the same CLI under a NEW session id
 * (its transcript records `forkedFrom` the old one). `--resume <id>
 * --fork-session` does not get past the dialog.
 *
 * Read off the rendered, whitespace-collapsed screen and anchored on the live
 * footer at its end, so a transcript that quotes the dialog is not taken for it.
 */

export const MISMATCH_OPTIONS = ['Exit Claude Code', 'Change login'] as const
export const CONFIRM_OPTIONS = ['Continue', 'Go Back'] as const

export interface AccountMismatchScreen {
  /** Which of the two dialogs is up. */
  stage: 'menu' | 'confirm'
  /** The login the CLI runs on now (the account a copy goes to). */
  loggedInAs: string
  /** "Started as" as drawn: Claude Code names no account ("another account"). */
  startedAs: string
  options: string[]
  /** The option the cursor is on, or '' when none is marked. */
  cursorOn: string
}

const UP = '\x1b[A'
const DOWN = '\x1b[B'
const BOX = /[─-╿▔]/g
const collapse = (screen: string): string => screen.replace(BOX, ' ').replace(/\s+/g, ' ').trim()
const escapeRe = (text: string): string => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
// A narrow pane wraps the dialog's own text mid-word, and collapse() turns
// each break into a space: a fixed phrase may have one between any two letters.
const loose = (phrase: string): string => [...phrase.replace(/ /g, '')].map(escapeRe).join(' ?')
const squash = (text: string): string => text.replace(/\s+/g, '')
const CURSOR = '(❯ ?)?'
/** What may follow a live footer: the CLI's status line at most, never the
 *  input prompt a dialog that is gone leaves below it. */
const TAIL = '([^❯]{0,200})$'

// Case-insensitive, with every gap between words optional: Windows draws the
// footers lower-case ("enter to confirm · esc to exit") and its first paint
// can leave the spaces out ("Copytox@yandcontinue"; Twin Spark Lab, 12-10).
const MENU = new RegExp(
  `${loose('This session belongs to another account')} ?${loose('Started as')} ?(.{1,120}?) ?`
    + `${loose('Logged in as')} ?(.{1,200}?) ?`
    + `${CURSOR}${loose(MISMATCH_OPTIONS[0])} ?${CURSOR}${loose(MISMATCH_OPTIONS[1])} ?`
    + `${CURSOR}${loose('Copy to')} ?(.{1,200}?) ?${loose('and continue')} ?`
    + `${loose('Enter to confirm · Esc to exit')} ?${TAIL}`,
  'i',
)

const CONFIRM = new RegExp(
  `${loose('Copy this session to')} ?(.{1,200}?) ?\\? ?${loose('Continuing this conversation in a new account')}.{0,400}? ?`
    + `${CURSOR}${loose(CONFIRM_OPTIONS[0])} ?${CURSOR}${loose(CONFIRM_OPTIONS[1])} ?`
    + `${loose('Enter to confirm · Esc to cancel')} ?${TAIL}`,
  'i',
)

const copyOption = (account: string): string => `Copy to ${account} and continue`

/** The dialog live on this pane's screen, or null. Claude Code only. */
export function readAccountMismatch(agentKey: string, screen: string): AccountMismatchScreen | null {
  if (agentKey !== 'claude') return null
  const text = collapse(screen)
  const menu = MENU.exec(text)
  if (menu) {
    const loggedInAs = squash(menu[2])
    const options = [...MISMATCH_OPTIONS, copyOption(loggedInAs)]
    const cursorOn = menu[3] ? options[0] : menu[4] ? options[1] : menu[5] ? options[2] : ''
    return { stage: 'menu', startedAs: menu[1].trim(), loggedInAs, options, cursorOn }
  }
  const confirm = CONFIRM.exec(text)
  if (confirm) {
    const options = [...CONFIRM_OPTIONS]
    const cursorOn = confirm[2] ? options[0] : confirm[3] ? options[1] : ''
    return { stage: 'confirm', startedAs: '', loggedInAs: squash(confirm[1]), options, cursorOn }
  }
  return null
}

export interface CopySessionDeps {
  readScreen: () => string
  /** False when the keys could not be written. */
  send: (keys: string) => Promise<boolean>
  sleep: (ms: number) => Promise<void>
  /** Claude's dialogs ignore keys for a moment after they appear and after
   *  the last key, so each key waits this long. */
  settleMs: number
  /** The arrow keys already sent into the dialog on this pane, kept across
   *  answers (an answer given up on can leave keys still on their way). */
  keys?: { current: DialogKeys | null }
}

/** Where the cursor of a dialog goes, counted from the keys Navide sent:
 *  `from` the row it was read on before the first key, `moved` the net
 *  arrow keys since (down +1, up -1). Its menus wrap at both ends. */
export interface DialogKeys {
  stage: AccountMismatchScreen['stage']
  from: number
  moved: number
}

/** How long the screen may take to show a key Navide sent. A busy window
 *  takes the CLI's output late (12-11 01:09: "pty output drain stalled
 *  waited=10s"), and a key pressed on a screen that has not caught up lands
 *  somewhere else: three Downs went in for two, wrapped to "Exit Claude
 *  Code", and the Enter after them ended two CLIs. */
export const KEY_ECHO_WAIT_MS = 15_000
const KEY_ECHO_POLL_MS = 250

/** Move the cursor of the dialog on screen to `choose` and press Enter.
 *  One key at a time, and the next one only once the screen shows the row
 *  every key sent so far leads to: a screen that lags its CLI is waited for,
 *  never answered. Enter goes in only on that row and only when it is
 *  `choose`. False when the dialog changed under it, the screen never caught
 *  up, or a key could not be written. */
async function pick(
  stage: AccountMismatchScreen['stage'],
  choose: string,
  deps: CopySessionDeps,
): Promise<boolean> {
  const keys = deps.keys ?? { current: null }
  const first = readAccountMismatch('claude', deps.readScreen())
  if (first?.stage !== stage) return false
  if (keys.current?.stage !== stage) {
    const from = first.options.indexOf(first.cursorOn)
    if (from < 0) return false
    keys.current = { stage, from, moved: 0 }
  }
  const ledger = keys.current
  const rows = first.options.length
  const to = first.options.indexOf(choose)
  if (to < 0) return false
  for (let moves = 0; ; moves++) {
    const at = (((ledger.from + ledger.moved) % rows) + rows) % rows
    if (!(await screenShows(stage, first.options[at], deps))) return false
    if (at === to) break
    if (moves >= rows) return false
    const step = to > at ? 1 : -1
    // Counted before it goes: a write that times out may still arrive.
    ledger.moved += step
    if (!(await deps.send(step > 0 ? DOWN : UP))) {
      ledger.moved -= step
      return false
    }
    await deps.sleep(deps.settleMs)
  }
  if (!(await deps.send('\r'))) return false
  keys.current = null
  return true
}

/** Whether the dialog on screen comes to show its cursor on `row` within
 *  KEY_ECHO_WAIT_MS; false at once when another dialog, or none, is up. */
async function screenShows(stage: AccountMismatchScreen['stage'], row: string, deps: CopySessionDeps): Promise<boolean> {
  for (let waited = 0; ; waited += KEY_ECHO_POLL_MS) {
    const now = readAccountMismatch('claude', deps.readScreen())
    if (now?.stage !== stage) return false
    if (now.cursorOn === row) return true
    if (waited >= KEY_ECHO_WAIT_MS) return false
    await deps.sleep(KEY_ECHO_POLL_MS)
  }
}

/** Answer the dialog for cli_answer_prompt: `option` is 1-based on the
 *  options readAccountMismatch lists. "Exit Claude Code" ends the CLI and the
 *  conversation with it, and "Change login" starts a sign-in only a person can
 *  finish, so neither is answered from here. Copy and Continue go through
 *  copySessionToCurrentLogin, only while `copyAllowed` (copyOnAccountMismatch:
 *  a copy shares the history with that login, and a user who turned it off
 *  keeps that choice); Go Back is pressed as asked. */
export async function answerAccountMismatch(
  option: number,
  deps: CopySessionDeps,
  copyAllowed: boolean,
): Promise<{ ok: true; copied: boolean } | { ok: false; error: string; errorCode: string }> {
  const now = readAccountMismatch('claude', deps.readScreen())
  if (!now) return { ok: false, error: 'the account dialog is no longer on screen', errorCode: 'prompt-changed' }
  const chosen = now.options[option - 1]
  if (!Number.isInteger(option) || !chosen) {
    return { ok: false, error: `option ${option} is not on the menu (1-${now.options.length})`, errorCode: 'invalid-answer' }
  }
  if (chosen === MISMATCH_OPTIONS[0]) {
    return { ok: false, error: 'Exit Claude Code ends this CLI; pick the copy option or leave it for the user', errorCode: 'exit-refused' }
  }
  if (chosen === MISMATCH_OPTIONS[1]) {
    return { ok: false, error: 'Change login needs the user at the computer', errorCode: 'computer-only' }
  }
  if (chosen !== CONFIRM_OPTIONS[1] && !copyAllowed) {
    return { ok: false, error: 'copying a session to another login is turned off; the user decides', errorCode: 'copy-disabled' }
  }
  if (chosen === CONFIRM_OPTIONS[1]) {
    return (await pick('confirm', chosen, deps))
      ? { ok: true, copied: false }
      : { ok: false, error: 'the dialog changed while the answer was going in', errorCode: 'prompt-changed' }
  }
  return (await copySessionToCurrentLogin(deps))
    ? { ok: true, copied: true }
    : { ok: false, error: 'the dialog did not take the answer', errorCode: 'not-sent' }
}

/** How long Claude Code's input prompt has to stay on a resumed pane's screen,
 *  with no account dialog over it, before anything is typed into it. A resume
 *  repaints the conversation and its input box first and raises "This session
 *  belongs to another account" after, where the newline of a message picks
 *  "Exit Claude Code". */
export const RESUME_PROMPT_SETTLE_MS = 3_000

export interface ResumeTypingInput {
  /** The CLI drawing the screen (paneScreenAgentKey). */
  agentKey: string
  screen: string
  /** When the pane's CLI was spawned with --resume, 0 when it was not. */
  resumeSpawnedAt: number
  /** How long after that spawn this hold applies (RESUME_BOOT_MAX_MS). */
  windowMs: number
  /** The PTY holds written bytes its CLI has not read. */
  inputBlocked: boolean
  /** When the input prompt was first seen in an unbroken run, 0 for none. */
  promptSince: number
  now: number
}

// Claude Code's input box: a "❯" row under a full-width rule, closed by
// another within a few rows, so a box holding a multi-row draft counts too
// (claudeComposer.claudeComposerText's frame; not imported, since that module
// reaches this one through startupPrompts). Whose draft it is, is the
// messaging gate's `typing` hold, not this one's.
const PROMPT_RULE = /^\s*[╭╰]?─{8,}/
const PROMPT_ROW = /^\s*(?:│\s*)?[❯>](?:\s|$)/
const MAX_BOX_ROWS = 60
function atInputPrompt(screen: string): boolean {
  const lines = screen.split('\n')
  return lines.some((line, at) => PROMPT_ROW.test(line) && PROMPT_RULE.test(lines[at - 1] ?? '')
    && lines.slice(at + 1, at + 1 + MAX_BOX_ROWS).some((row) => PROMPT_RULE.test(row)))
}

/** Whether nothing may be typed into a resumed Claude Code pane yet, within
 *  `windowMs` of its spawn: its PTY is not reading, the account dialog is up,
 *  or its input prompt has not stayed on screen for RESUME_PROMPT_SETTLE_MS.
 *  Past the window the dialog is held by pane.accountMismatch instead. `promptSince` is the value to carry to the next
 *  call. A push signal or a hook firing says nothing here: both come before
 *  the dialog (IDA 12-09: a message typed 3 s into the boot was read by the
 *  dialog 10 s later, and its newline exited the CLI). */
export function resumeTypingHold(input: ResumeTypingInput): { hold: boolean; promptSince: number } {
  if (input.agentKey !== 'claude') return { hold: false, promptSince: 0 }
  if (input.resumeSpawnedAt <= 0 || input.now - input.resumeSpawnedAt >= input.windowMs) {
    return { hold: false, promptSince: 0 }
  }
  if (input.inputBlocked || readAccountMismatch('claude', input.screen) || !atInputPrompt(input.screen)) {
    return { hold: true, promptSince: 0 }
  }
  // A run seen before this spawn belongs to the CLI it replaced.
  const since = input.promptSince > input.resumeSpawnedAt ? input.promptSince : input.now
  return { hold: input.now - since < RESUME_PROMPT_SETTLE_MS, promptSince: since }
}

/** Answer the dialog with "Copy to <login> and continue", then Continue.
 *  True once neither dialog is left on screen: the conversation goes on in
 *  the same CLI, on the login it runs on now. */
export async function copySessionToCurrentLogin(deps: CopySessionDeps): Promise<boolean> {
  await deps.sleep(deps.settleMs)
  const first = readAccountMismatch('claude', deps.readScreen())
  if (!first) return false
  if (first.stage === 'menu') {
    if (!(await pick('menu', first.options[2], deps))) return false
    let confirm: AccountMismatchScreen | null = null
    for (let waited = 0; waited < 10 && confirm?.stage !== 'confirm'; waited++) {
      await deps.sleep(deps.settleMs)
      confirm = readAccountMismatch('claude', deps.readScreen())
    }
    if (confirm?.stage !== 'confirm') return false
  }
  if (!(await pick('confirm', CONFIRM_OPTIONS[0], deps))) return false
  for (let waited = 0; waited < 10; waited++) {
    await deps.sleep(deps.settleMs)
    if (readAccountMismatch('claude', deps.readScreen()) === null) return true
  }
  return false
}

/** How long Navide keeps answering one dialog itself, however many of its
 *  answers never reached the CLI (keys that timed out are not counted). */
export const ACCOUNT_MISMATCH_SELF_ANSWER_MS = 3 * 60_000

/** Whether a pane reads as awaiting, given Claude's own awaiting anchors
 *  (which match this dialog too) and the dialog Navide may be answering:
 *  while Navide answers it, the pane is not waiting for anyone (12-11). */
export function accountDialogAwaiting(input: { boxMatched: boolean; dialogUp: boolean; selfAnswering: boolean }): boolean {
  return input.dialogUp ? !input.selfAnswering : input.boxMatched
}

/** Whether the dialog on a pane is still Navide's to answer: copying is on,
 *  answers are left, and it has not been up past the ceiling. Until then it
 *  is not a wait for the user, and nobody is told it is one. */
export function answeringAccountMismatchItself(input: {
  copyAllowed: boolean
  /** Answers that reached the CLI and did not take. */
  tries: number
  maxTries: number
  /** When the dialog was first seen. */
  since: number
  now: number
}): boolean {
  return input.copyAllowed && input.tries < input.maxTries
    && input.now - input.since < ACCOUNT_MISMATCH_SELF_ANSWER_MS
}

/** Whether Navide answers the dialog itself with "Copy to … and continue".
 *  The copy shares the conversation, files Claude read included, with the
 *  login the pane runs on now; the user chose that it does (12-08 18:06), and
 *  the pane is badged afterwards. On unless the
 *  `agentTeam.accountMismatch.autoCopy` key holds 'false'. */
export const COPY_ON_ACCOUNT_MISMATCH_KEY = 'agentTeam.accountMismatch.autoCopy'
export const COPY_ON_ACCOUNT_MISMATCH_DEFAULT = true

export function copyOnAccountMismatch(): boolean {
  try {
    const stored = globalThis.localStorage?.getItem(COPY_ON_ACCOUNT_MISMATCH_KEY)
    return stored == null ? COPY_ON_ACCOUNT_MISMATCH_DEFAULT : stored === 'true'
  } catch {
    return COPY_ON_ACCOUNT_MISMATCH_DEFAULT
  }
}
