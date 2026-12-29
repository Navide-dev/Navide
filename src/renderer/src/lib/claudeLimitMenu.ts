/**
 * Claude Code's "You've hit your limit" menu, and leaving it after a hot
 * account switch so the pane carries on with its task.
 *
 * The menu (whitespace collapsed):
 *   What do you want to do? ❯ 1. Stop and wait for limit to reset
 *   2. Wait here, then continue automatically at … 3. Switch to usage credits
 *   Enter to confirm · Esc to cancel
 *
 * The window's awaiting detector does not match it (its footer says
 * "confirm", not "select"). The backend channel's "out of quota" notice asks
 * the window through ui.pane.getStatus (limitMenu: paneParkedOnLimitMenu).
 *
 * After the swap the pane's next request already uses the new account, so the
 * menu is only in the way. It is left with Esc, the menu's own cancel: Enter
 * could approve some other prompt if the screen were misread, and the cursor
 * is never moved, so the "usage credits" option can never be picked.
 *
 * Only the live menu counts: the footer must be the last non-empty line on
 * screen and the limit header and the "stop" option must sit in the block
 * right above it. The same words anywhere higher up (scrollback, an agent's
 * own output, a file it printed) are not the menu.
 */

import { claudeComposerText } from './claudeComposer'
import { screenShowsPaidMenu } from './paneAnswerKeys'
import { codexComposerText } from './richComposerReaders'

export const LIMIT_MENU_RE = /hit your .{0,40}limit.{0,200}?Stop and wait for limit to reset.{0,300}?[Ee]nter to confirm · [Ee]sc to cancel$/
const FOOTER_RE = /[Ee]nter to confirm · [Ee]sc to cancel\s*$/
/** The menu, header to footer, is about nine lines. */
const MENU_BLOCK_LINES = 14

function collapse(lines: string[]): string {
  return lines.join(' ').split(/\s+/).filter(Boolean).join(' ')
}

export function screenShowsLimitMenu(screen: string): boolean {
  const lines = screen.split('\n').filter((line) => line.trim() !== '')
  if (!lines.length || !FOOTER_RE.test(lines[lines.length - 1])) return false
  return LIMIT_MENU_RE.test(collapse(lines.slice(-MENU_BLOCK_LINES)))
}

const DIALOG_FOOTER_RE = /\b(?:enter|return) to (?:confirm|continue|select|submit|open)\b|\besc to (?:cancel|exit|close|go back)\b/i
const CODE_PROMPT_RE = /\bpaste\b.{0,30}\bcode\b/i
const PICKED_ROW_RE = /^\s*(?:│\s*)?[❯>]\s*\d+\.\s/

/** Some other dialog is the live thing on Claude's screen: it ends in a
 *  dialog's footer, or it has no input box and shows a menu's marked row or
 *  asks for a sign-in code. Told by shape, not by wording, so a dialog nobody
 *  listed counts too. The limit menu is not one; a question reads as one, and
 *  is told apart by the caller. */
export function screenShowsUserDialog(screen: string): boolean {
  if (screenShowsLimitMenu(screen)) return false
  const lines = screen.split('\n').filter((line) => line.trim() !== '').slice(-MENU_BLOCK_LINES)
  if (lines.slice(-2).some((line) => DIALOG_FOOTER_RE.test(line))) return true
  if (claudeComposerText(screen) !== null) return false
  return lines.some((line) => PICKED_ROW_RE.test(line)) || lines.slice(-4).some((line) => CODE_PROMPT_RE.test(line))
}

const SIGN_IN_WORDS = /\b(?:sign|log)[ -]?in(?:to)?\b|\bapi[ -]?key\b|\baccount with subscription\b/i
const CODEX_SIGN_IN_PAGE = /\bsign(?:ing)?[ -]?in(?:to)?\b|\blog(?:ging)?[ -]?in(?:to)?\b|\bapi[ -]?key\b|\b(?:device|one-time) code\b/i
const ENDS_ON_CODE_PROMPT_RE = /\bpaste\b.{0,30}\bcode\b.{0,60}[:>]\s*$/i
const LIST_ROW_RE = /^\s*(?:│\s*)?([❯›>❭]?)\s*\d+[.)]?\s+\S/

/** The live thing on screen asks how to sign in, or for a sign-in code: a list
 *  with a marked row that ends the screen and speaks of it, whatever the CLI.
 *  `permission`: a permission box is drawn, so only the rows count, and not the
 *  command that a row repeats. */
export function screenAsksSignIn(agentKey: string, screen: string, permission = false): boolean {
  if (agentKey === 'claude' && claudeComposerText(screen) !== null) return false
  const lines = screen.split('\n').filter((line) => line.trim() !== '').slice(-MENU_BLOCK_LINES)
  if (lines.slice(-4).some((line) => (agentKey === 'claude' ? CODE_PROMPT_RE : ENDS_ON_CODE_PROMPT_RE).test(line))) return true
  // Codex's pages for a key or a device code have no list, and no input box either; one can come up under a box answered before.
  const under = permission ? lines.findLastIndex((line) => /No, and tell Codex what to do differently/.test(line)) + 1 : 0
  if (agentKey === 'codex' && codexComposerText(screen) === null && CODEX_SIGN_IN_PAGE.test(lines.slice(under).join(' '))) return true
  const rows = lines.flatMap((line, at) => (LIST_ROW_RE.test(line) ? [at] : []))
  const marked = lines.findLastIndex((line) => LIST_ROW_RE.exec(line)?.[1])
  // An input box under the list, or more than a few lines, means it is over.
  return rows.length > 1 && marked >= 0 && lines.length - 1 - rows[rows.length - 1] <= 4
    && !lines.slice(marked + 1).some((line) => /^\s*(?:│\s*)?[❯›>❭]/.test(line)) && SIGN_IN_WORDS.test((permission
      ? rows.map((at) => lines[at].replace(/\bask again for .*/i, ''))
      : lines.slice(Math.max(0, rows[0] - 4))).join(' '))
}

/** Whether a queued message waits instead of being typed: Claude's limit
 *  menu, or any CLI's menu with a paid row (screenShowsPaidMenu; a plain shell
 *  only prints one), is the live thing on screen. Its rows are numbered, so a message
 *  starting with "3" would pick "Switch to usage credits". Only the menu on
 *  screen holds: the quota flag alone is a reading that can be wrong, and a
 *  hold on it would keep every message, a chat user's too, until the reset. */
export function quotaHoldsMessages(input: { agentKey: string; screen: string }): boolean {
  return (input.agentKey === 'claude' && screenShowsLimitMenu(input.screen))
    || (input.agentKey !== 'terminal' && screenShowsPaidMenu(input.screen))
}

/** The key that leaves the menu: its own cancel, never a choice. */
export const LIMIT_MENU_DISMISS_KEY = '\x1b'

export interface LimitMenuDeps {
  read(): string
  write(data: string): void
  sleep(ms: number): Promise<void>
  /** Types the continue text; false when it could not go in. Omitted: leave the menu only. */
  resume?: () => Promise<boolean>
  pollMs?: number
  timeoutMs?: number
  settleMs?: number
}

export type LimitMenuOutcome = 'not-on-menu' | 'menu-stuck' | 'dismissed' | 'resumed' | 'resume-failed'

export async function leaveLimitMenuAndResume(deps: LimitMenuDeps): Promise<LimitMenuOutcome> {
  const screen = deps.read()
  if (!screenShowsLimitMenu(screen)) return 'not-on-menu'
  deps.write(LIMIT_MENU_DISMISS_KEY)
  const pollMs = deps.pollMs ?? 150
  const deadline = (deps.timeoutMs ?? 3000) / pollMs
  let gone = false
  for (let i = 0; i < deadline; i++) {
    await deps.sleep(pollMs)
    if (!screenShowsLimitMenu(deps.read())) {
      gone = true
      break
    }
  }
  if (!gone) return 'menu-stuck'
  if (!deps.resume) return 'dismissed'
  // Let the prompt redraw before typing into it.
  await deps.sleep(deps.settleMs ?? 400)
  return (await deps.resume()) ? 'resumed' : 'resume-failed'
}

/** A pane is parked on the limit menu only when BOTH witnesses agree: the
 *  health watch flagged the limit (`usageLimitAt`) and the live menu is the
 *  last thing on screen. Either alone is not enough — a permission box under a
 *  lit badge, or the menu's words quoted while nothing was flagged, is not a
 *  pane the quota stopped. Such a pane may be restarted for an account switch:
 *  the menu goes with the old process, and no option on it is ever chosen. */
export function paneParkedOnLimitMenu(usageLimitAt: number | null | undefined, screen: string): boolean {
  return usageLimitAt != null && screenShowsLimitMenu(screen)
}

/** How long, and how often, a continue that did not go in is tried again. */
export const CONTINUE_RETRY_TIMEOUT_MS = 60_000
export const CONTINUE_RETRY_POLL_MS = 1_000

/** Type the continue text once the pane is ready, trying again while it is
 *  not (the prompt still redrawing, a message holding it) or the typing did
 *  not take — never past the bound. True only when it went in. */
export async function typeContinueWhenReady(deps: {
  ready(): boolean
  send(): Promise<boolean>
  sleep(ms: number): Promise<void>
  now(): number
}): Promise<boolean> {
  const start = deps.now()
  const attempts = Math.ceil(CONTINUE_RETRY_TIMEOUT_MS / CONTINUE_RETRY_POLL_MS) + 1
  for (let i = 0; i < attempts; i++) {
    if (deps.ready() && await deps.send()) return true
    if (deps.now() - start >= CONTINUE_RETRY_TIMEOUT_MS) break
    await deps.sleep(CONTINUE_RETRY_POLL_MS)
  }
  return false
}
