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

const MENU = new RegExp(
  `${loose('This session belongs to another account')} ${loose('Started as')} (.{1,120}?) `
    + `${loose('Logged in as')} (.{1,200}?) ?`
    + `${CURSOR}${loose(MISMATCH_OPTIONS[0])} ?${CURSOR}${loose(MISMATCH_OPTIONS[1])} ?`
    + `${CURSOR}${loose('Copy to')} (.{1,200}?) ${loose('and continue')} ?`
    + `${loose('Enter to confirm · Esc to exit')} ?${TAIL}`,
)

const CONFIRM = new RegExp(
  `${loose('Copy this session to')} (.{1,200}?) ?\\? ${loose('Continuing this conversation in a new account')}.{0,400}? `
    + `${CURSOR}${loose(CONFIRM_OPTIONS[0])} ?${CURSOR}${loose(CONFIRM_OPTIONS[1])} ?`
    + `${loose('Enter to confirm · Esc to cancel')} ?${TAIL}`,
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
}

/** Move the cursor of the dialog on screen to `choose` and press Enter,
 *  re-reading the screen before every key. The new screen, or false when the
 *  dialog changed under it or a key could not be written. */
async function pick(
  stage: AccountMismatchScreen['stage'],
  choose: string,
  deps: CopySessionDeps,
): Promise<boolean> {
  let now = readAccountMismatch('claude', deps.readScreen())
  for (let moves = 0; now?.stage === stage && now.cursorOn !== choose; moves++) {
    const from = now.options.indexOf(now.cursorOn)
    const to = now.options.indexOf(choose)
    if (moves >= now.options.length || from < 0 || to < 0) return false
    if (!(await deps.send(to > from ? DOWN : UP))) return false
    await deps.sleep(deps.settleMs)
    now = readAccountMismatch('claude', deps.readScreen())
  }
  if (now?.stage !== stage) return false
  if (!(await deps.send('\r'))) return false
  return true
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
