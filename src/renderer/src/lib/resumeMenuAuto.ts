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
 *
 * An account switch of many panes answers it too, by the user's choice of
 * 12-26: with "ask" it takes the summary, as one pane left on the menu would
 * keep the switch from finishing. A menu that can only resume in full is then
 * left to them, unless they set "full". A pane moved on its own, or onto an API
 * key (where resuming is paid for), still asks.
 */
import { claudeComposerText } from './claudeComposer'

export type ResumeMenuAuto = 'ask' | 'summary' | 'full'

export const RESUME_MENU_AUTO_SETTING_KEY = 'agentTeam.resumeMenuAuto'

/** How long after an automatic open the menu is still that open's menu. */
export const RESUME_MENU_AUTO_WINDOW_MS = 90_000

/** How long after an open a menu nobody answers counts as left there. */
export const RESUME_MENU_ANSWER_MS = 10_000

/** Claude's dialogs ignore keys for 500 ms after they appear (App.vue
 *  STARTUP_PROMPT_KEY_SETTLE_MS), so the menu is looked at again before it is
 *  answered; longer between two tries, as a busy window draws late. */
export const RESUME_MENU_SETTLE_MS = 700
export const RESUME_MENU_RETRY_MS = 3_000
export const RESUME_MENU_MAX_PRESSES = 3

/** Which account switch of many panes reopened a pane. */
export type SwitchCause =
  | 'switch' // the account changed, by the user, an agent or a spent quota
  | 'together' // panes the user moves along with it ("switch these too")
  | 'follow-all' // "Make all follow"
  | 'fix-children' // a pane's sub-panes fixed to its account
  | 'spent-pin' // a fixed pane's account ran out, and Navide moves it off

/** Why Navide opened a pane: a wake (a message, a schedule, a chat) or a switch. */
export type AutoOpenCause = 'wake' | SwitchCause

/** Whether the menu is answered after each; false leaves it to the user. */
export const SWITCH_ANSWERS_MENU: Readonly<Record<SwitchCause, boolean>> = {
  switch: true,
  together: true,
  'follow-all': true,
  'fix-children': true,
  'spent-pin': true,
}

/** How to answer the menu of a pane opened for `cause`, given the setting. */
export function resumeMenuModeFor(cause: AutoOpenCause, setting: ResumeMenuAuto, answers = SWITCH_ANSWERS_MENU): ResumeMenuAuto {
  if (cause === 'wake') return setting
  if (!answers[cause]) return 'ask'
  return setting === 'ask' ? 'summary' : setting
}

export function normalizeResumeMenuAuto(value: unknown): ResumeMenuAuto {
  return value === 'summary' || value === 'full' ? value : 'ask'
}

/** Text that can only be one of the known sentences or rows. */
const oneOf = (...known: string[]): string => `(?:${known.join('|')})`
const AGE = String.raw`\d+[dhms](?: \d+[dhms]){0,2}`
const TOKENS = String.raw`[\d.,]+[kKmM]? tokens`

/** The two menus as Claude Code 2.1.304 and 2.1.339 word them, title to last
 *  row. `rows` must each be there once, `extra` may be, and is never pressed. */
const MENUS = [
  {
    title: 'This session is ',
    head: `${AGE} old and ${TOKENS}\\.` + oneOf(
      ' Resuming the full session will consume a substantial portion of your usage limits\\. We recommend resuming from a summary\\.',
      ' Resuming the full session uses a lot of your usage limits\\. Resuming from a summary uses less\\.',
    ) + '?',
    rows: { summary: 'Resume from summary(?: \\((?:instant, )?recommended\\))?', full: 'Resume full session as-is' },
    extra: "Don['’]t ask me again",
    press: { summary: 'summary', full: 'full' },
  },
  {
    title: 'Resume this conversation?',
    head: `(?: This conversation has been inactive for ${AGE} and is ${TOKENS} long\\.)?`
      + '(?: Resuming it will use (?:about \\d+%|all) of your 5-hour usage limit\\.)?',
    rows: { resume: 'Resume', fresh: 'Start a new conversation(?: Claude can look this one up if you refer to it later)?' },
    extra: null,
    press: { summary: 'resume', full: 'resume' }, // it resumes one way only
  },
] as const

/** A pattern read without its spaces, as the screen is: a narrow pane breaks
 *  words, and Windows' first paint can leave the spaces out (lib/accountMismatch). */
const squash = (text: string): string => text.replace(/\s+/g, '')
const CURSOR = '[❯›>]?'
/** Windows draws footers lower-case. */
const FOOTER = squash('Enter to confirm · Esc to ').replace(/[a-z]/gi, (c) => `[${c.toLowerCase()}${c.toUpperCase()}]`) + '(?:cancel|resume)'
/** Below the footer: at most a status line, nothing to answer or to pay for. */
const STATUS_LINE = /^(?!.*(?:\d\. |[❯›>?]|\b(?:enter|esc) ?to\b)).{0,200}$/i
const PAYING = /credits|extrausage|upgrade|buy|purchase/i

/** The end of `text` that holds its last `count` letters, spaces and all. */
function lastDrawn(text: string, count: number): string {
  let from = text.length
  for (let left = count; left > 0; ) if (text[--from] !== ' ') left--
  return text.slice(from)
}

/** The option number to press for `mode` on `screen`, or null to leave it to
 *  the user. Nobody is watching, and on another screen the same key may buy
 *  something, so only a menu known in full is answered: from its title to the
 *  end of the screen there is nothing but its own sentences and rows. Without
 *  `orInFull`, "summary" leaves a menu that has no summary to take. */
export function resumeMenuAutoOption(mode: ResumeMenuAuto, screen: string, orInFull = true): number | null {
  if (mode === 'ask') return null
  const drawnText = screen.replace(/[─-╿▔]/g, ' ').replace(/\s+/g, ' ').trimEnd()
  const text = squash(drawnText)
  for (const { title, head, rows, extra, press } of MENUS) {
    const at = text.lastIndexOf(squash(title))
    if (at < 0) continue
    const known = Object.entries<string>(rows)
    const row = squash(oneOf(...known.map(([, words]) => words), ...(extra ? [extra] : [])))
    const menu = new RegExp(`^${squash(head)}((?:${CURSOR}\\d\\.${row})+)(?:${FOOTER}(.*))?$`).exec(text.slice(at + squash(title).length))
    if (!menu) continue
    const below = menu[2] ?? ''
    if (PAYING.test(below) || !STATUS_LINE.test(lastDrawn(drawnText, below.length))) continue
    const drawn = [...menu[1].matchAll(new RegExp(`${CURSOR}(\\d)\\.(${row})(?=${CURSOR}\\d\\.|$)`, 'g'))]
    if (drawn.some((d, i) => Number(d[1]) !== i + 1)) continue
    const places = (words: string): number[] => drawn.flatMap((d, i) => (new RegExp(`^${squash(words)}$`).test(d[2]) ? [i + 1] : []))
    if (known.some(([, words]) => places(words).length !== 1) || (extra && places(extra).length > 1)) continue
    if (mode === 'summary' && !orInFull && !('summary' in rows)) return null
    return places((rows as Record<string, string>)[press[mode]])[0]
  }
  return null
}

/** A menu of numbered rows, one of them marked, is the last thing on screen,
 *  whatever its words. Not one further up a conversation: there the input box
 *  is below it. */
export function numberedMenuUp(screen: string): boolean {
  const lines = screen.split('\n')
  const rows = lines.flatMap((line, at) => {
    const row = /^\s*(?:│\s*)?([❯›>]?)\s*(\d+)[.)]\s*\S/.exec(line)
    return row ? [{ at, marked: row[1] !== '', n: Number(row[2]) }] : []
  })
  const first = rows.map((row) => row.n).lastIndexOf(1)
  if (first < 0) return false
  const menu = rows.slice(first).filter((row, i) => row.n === i + 1)
  if (menu.length < 2 || menu.filter((row) => row.marked).length !== 1) return false
  if (claudeComposerText(lines.slice(menu[0].at).join('\n')) !== null) return false
  const below = lines.slice(menu[menu.length - 1].at + 1).filter((line) => line.trim())
  return below.length <= 8 && !below.some((line) => /^\s*(?:│\s*)?[❯>]/.test(line))
}
