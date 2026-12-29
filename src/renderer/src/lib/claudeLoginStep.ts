// Kept out of cliLoginExpired: the composer reader is renderer code, and the
// integration type check reads cliLoginExpired without the renderer's lib.

import { claudeComposerText } from './claudeComposer'

// Claude Code's sign-in steps. The method menu is a 2.1.327 capture; the others
// are quoted by https://code.claude.com/docs/en/authentication, not seen here.
const CLAUDE_LOGIN_SCREEN =
  /Select login method:.{0,200}?\d\. |Paste code here|Sign in with your Console account.{0,200}?Create an API key|Login successful.{0,80}?Enter to continue/i

/** True when `screen` is Claude Code signing in: a method menu, the code
 *  prompt, or the "Login successful" page. It stands where the input box was,
 *  so the same words quoted above an input box are not one. A message typed
 *  there is taken as the code, and its Enter picks a row. screenShowsUserDialog
 *  knows these by shape; this one also tells them from the other dialogs. */
export function screenShowsLoginStep(screen: string): boolean {
  return CLAUDE_LOGIN_SCREEN.test(screen.replace(/\s+/g, ' ')) && claudeComposerText(screen) === null
}
