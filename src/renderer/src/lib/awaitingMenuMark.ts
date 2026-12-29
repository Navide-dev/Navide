import { parseMenuOptions } from './paneAnswerKeys'

/** The cursor a menu draws before the row it is on. */
const CURSOR = /^(\s*(?:│\s*)?)[❯›>▶⟩→]\s?/

/** A numbered row of a menu, by its number. */
const ROW = /^\s*(?:│\s*)?(?:[❯›>▶⟩→↑↓]\s*)?(\d+)\.\s+\S/
/** Where a permission box starts, as awaitingCommandText finds it: a rule
 *  drawn from the first column, or Codex's question above the command. */
const BOX_START = /^[╭┌]?[─━═]{15,}[╮┐]?$|^\s*Would you like to (?:run|make|grant)\b/

const squash = (line: string): string => line.replace(CURSOR, '$1').replace(/\s+/g, ' ').trim()

/** The screen lines a menu takes, first to last: from its box's start (the
 *  top of `lines` when no start shows) to its last row. Rows are found by
 *  their numbers, 1 up, so a short row ("Yes") that other lines also say is
 *  not mistaken; a menu with no numbers, by its first and last rows' words.
 *  Undefined when the rows are not found. */
function menuSpan(lines: string[], options: string[]): { from: number; to: number } | undefined {
  let first = lines.findLastIndex((line) => ROW.exec(line)?.[1] === '1')
  let last = first
  if (first >= 0) {
    for (let i = first + 1, n = 1; i < lines.length; i++) {
      if (Number(ROW.exec(lines[i])?.[1]) !== n + 1) continue
      n += 1
      last = i
    }
  } else {
    first = lines.findLastIndex((line) => squash(line).includes(options[0]))
    last = lines.findLastIndex((line) => squash(line).includes(options[options.length - 1]))
    if (first < 0 || last < first) return undefined
  }
  let from = 0
  for (let i = first - 1; i >= 0; i--) {
    if (!BOX_START.test(lines[i])) continue
    from = i
    break
  }
  return { from, to: last }
}

/** A short mark of the menu an awaiting pane shows: its box down to its last
 *  option, squashed, without the cursor (which moves). Nothing under the
 *  options is in it: a key hint, a countdown, a status line with a clock
 *  repaint while the menu stays the same. Two screens with the same mark ask
 *  the same thing, as far as `screen` shows the box. '' for a screen with no
 *  options to read. Only the mark leaves the window, never the text. */
export function awaitingMenuMark(screen: string): string {
  const options = parseMenuOptions(screen).map((o) => o.replace(/\s+/g, ' ').trim())
  if (!options.length) return ''
  const lines = screen.split('\n').map((line) => line.trimEnd())
  const span = menuSpan(lines, options)
  const box = span ? lines.slice(span.from, span.to + 1).map(squash).filter(Boolean) : []
  const text = `${box.join('\n')}\u0001${options.join('\u0001')}`
  // FNV-1a, 32 bits: telling two menus apart is all it is for.
  let hash = 0x811c9dc5
  for (let i = 0; i < text.length; i++) {
    hash ^= text.charCodeAt(i)
    hash = Math.imul(hash, 0x01000193)
  }
  return (hash >>> 0).toString(16)
}

/** A pane's window tells the backend of another menu at most this often. */
export const PANE_MENU_REPORT_GAP_MS = 2000

/** Whether `menu`, the mark of what an awaiting pane shows at `now`, is
 *  another menu than the one last reported (`seen`), and due to be told. A
 *  pane reported before its menu could be read (`seen.mark` '') is told of
 *  the first one read: it may already be the second the pane has shown. */
export function menuChangeToReport(seen: { mark: string; at: number } | undefined, menu: string, now: number): boolean {
  return !!menu && !!seen && seen.mark !== menu && now - seen.at >= PANE_MENU_REPORT_GAP_MS
}

/** Whether keys reached an awaiting pane after its last report (`seen`) and
 *  it is still awaiting two seconds on: the box they answered gave way to
 *  another, which may read the same as far as the mark can see. `keyAt` is
 *  when a key last reached the pane. Told whatever the screen shows: the
 *  backend sends nothing for a menu that did not change. */
export function answeredWhileAwaiting(seen: { mark: string; at: number } | undefined, keyAt: number, now: number): boolean {
  return !!seen && keyAt > seen.at && now - keyAt >= PANE_MENU_REPORT_GAP_MS
}
