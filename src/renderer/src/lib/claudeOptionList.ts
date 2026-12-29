/**
 * Claude Code's list of options for one question, and an answer put into it.
 * Pasted text goes into the row for one's own words, "N. Type something", and
 * takes the cursor there; the next Enter submits that row (2.1.329 and 2.1.352,
 * seen live). A list this does not know for certain is none: its Enter is the user's.
 */
import { namesPaying } from './paneAnswerKeys'
import { speaksOfMoney } from './terminalPaidMenu'

const RULE = /^─{10,}$/
const CURSOR = /^❯ /
const OWN_ROW = /^\d+\. Type something(?: else)?\.?$/
/** The keys under a list, and under one with words in that row: 2.1.352 names another for those. */
const KEYS = /^(?:enter to (?:select|submit) ·|↑\/↓ to navigate · enter to select ·).* esc to cancel$/i
/** The header of one question. Several have a tab each, or are counted. */
const HEADER = /^(?:☐ [^☐☒✔→]+|Ask · [^·☐☒✔→]+)$/

/** The screen's lines down to the keys of the list it ends on; null when it ends on none. */
function aboveKeys(screen: string): string[] | null {
  const lines = screen.trimEnd().split('\n').map((line) => line.trim())
  // A narrow pane folds the keys.
  const keys = [1, 2, 3].find((n) => KEYS.test(lines.slice(-n).join(' ')))
  return keys ? lines.slice(0, -keys) : null
}

/** The list around the row `at`, header first, where it is one question with no
 *  row to tick and no talk of money; and where in it that row is. */
function listAround(lines: string[], at: number): { list: string[]; row: number } | null {
  const top = at < 0 ? -1 : lines.slice(0, at).findLastIndex((line) => RULE.test(line))
  if (top < 0) return null
  const list = lines.slice(top + 1)
  if (!HEADER.test(list[0]) || /\d ?(?:\/|of) ?\d/.test(list[0]) || list.some((line) => /^(?:❯ )?(?:\d+\. ?)?(?:\[.?\]|[☐☒✔])/.test(line) && line !== list[0])) return null
  return namesPaying(list.join('\n')) || speaksOfMoney(list) ? null : { list, row: at - top - 1 }
}

function openList(screen: string): { list: string[]; row: number } | null {
  const lines = aboveKeys(screen)
  return lines && listAround(lines, lines.findLastIndex((line) => OWN_ROW.test(line.replace(CURSOR, ''))))
}

/** The screen ends on a list of options, whichever it is. */
export const endsOnList = (screen: string): boolean => !!aboveKeys(screen)

/** It ends on a list known to take an answer, with nothing in the row for one's own words. */
export const listTakesAnswer = (screen: string): boolean => !!openList(screen)

/** `answer` is all there is in that row, the cursor is on it, and the rest of the
 *  list is as it was `before`. The keys under it are not compared: they change. */
export function listTookAnswer(before: string, screen: string, answer: string): boolean {
  const was = openList(before)
  const lines = aboveKeys(screen)
  const now = lines && listAround(lines, lines.findLastIndex((line) => /^❯ \d+\. /.test(line)))
  if (!was || !now || was.row !== now.row) return false
  const rest = ({ list, row }: { list: string[]; row: number }): string => list.filter((_, at) => at !== row).map((line) => line.replace(CURSOR, '')).join('\n').trimEnd()
  return now.list[now.row] === `❯ ${/\d+\. /.exec(was.list[was.row])![0]}${answer.trim()}` && rest(was) === rest(now)
}

/** Such a list asks something other than `questions`, as far as can be told. */
export function listAsksOther(screen: string, questions: readonly { options: readonly string[] }[]): boolean {
  const open = openList(screen)
  if (!open) return false
  const bare = (text: string): string => text.replace(/\s+/g, '')
  const options = questions.flatMap((question) => question.options).map(bare).filter(Boolean)
  return questions.length !== 1 || (options.length > 0 && !options.some((option) => bare(open.list.join('')).includes(option)))
}
