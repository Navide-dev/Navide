/**
 * Answering Claude Code's resume menu for a pane Navide opened on its own.
 *
 * Resuming an old, large conversation stops Claude Code on a menu ("Resume
 * from summary" / "Resume full session as-is") before it takes any input. A
 * pane woken by a message, a schedule or a chat sat there until someone
 * answered it, and each wake landed on it again (12-17). The user picks what
 * Navide does then: ask them (the default, as before), or answer it with the
 * summary or the full conversation. A pane the user opens themselves is
 * always asked.
 */

export type ResumeMenuAuto = 'ask' | 'summary' | 'full'

export const RESUME_MENU_AUTO_SETTING_KEY = 'agentTeam.resumeMenuAuto'

/** How long after an automatic open the menu is still that open's menu. */
export const RESUME_MENU_AUTO_WINDOW_MS = 90_000

export function normalizeResumeMenuAuto(value: unknown): ResumeMenuAuto {
  return value === 'summary' || value === 'full' ? value : 'ask'
}

const SUMMARY_ROW = /^resume from summary\b/i
const FULL_ROW = /^resume full session\b/i
/** "Resume this conversation?": its Resume row, whichever way it resumes. */
const RESUME_ROW = /^resume$/i

/** The option number to press for `mode` on a menu with `options`, or null
 *  to leave it to the user (ask, or a menu this does not recognise). */
export function resumeMenuAutoOption(mode: ResumeMenuAuto, options: readonly string[]): number | null {
  if (mode === 'ask') return null
  const rows = options.map((o) => o.trim())
  const want = mode === 'summary' ? SUMMARY_ROW : FULL_ROW
  let at = rows.findIndex((r) => want.test(r))
  if (at < 0 && !rows.some((r) => SUMMARY_ROW.test(r) || FULL_ROW.test(r))) at = rows.findIndex((r) => RESUME_ROW.test(r))
  return at < 0 ? null : at + 1
}
