/**
 * How the Formatted view's live screen strip presents the pane's screen —
 * the part a CLI's log never carries (spinners, slash-command output, TUI
 * menus such as /model, error screens).
 *
 * Today every screen is shown as its raw text. A presenter that recognizes a
 * screen (one vendor's model picker, an error box) can later turn it into a
 * structured view by registering here; the strip renders the kind it is given
 * and falls back to raw for any screen no presenter claims, so the raw text is
 * always the floor and nothing on screen is ever hidden.
 */

export interface RawScreenView {
  kind: 'raw'
  text: string
}

/** A recognized screen. `text` is still the raw screen, for copy and fallback. */
export interface StructuredScreenView {
  kind: string
  text: string
  data?: unknown
}

export type LiveScreenView = RawScreenView | StructuredScreenView

/** Returns a view for a screen it recognizes, null for any other. */
export type LiveScreenPresenter = (screen: string, agentKey: string) => LiveScreenView | null

const presenters: LiveScreenPresenter[] = []

/** Add a presenter, tried before those added earlier; returns its removal. */
export function registerLiveScreenPresenter(presenter: LiveScreenPresenter): () => void {
  presenters.unshift(presenter)
  return () => {
    const at = presenters.indexOf(presenter)
    if (at >= 0) presenters.splice(at, 1)
  }
}

/** The screen without trailing spaces on each row or blank rows at either end. */
export function trimScreen(screen: string): string {
  return screen
    .split('\n')
    .map((row) => row.replace(/\s+$/, ''))
    .join('\n')
    .replace(/^\n+|\n+$/g, '')
}

/** The view for this screen: the first presenter that claims it, else raw. */
export function presentLiveScreen(screen: string, agentKey: string): LiveScreenView {
  const text = trimScreen(screen)
  for (const presenter of presenters) {
    try {
      const view = presenter(text, agentKey)
      if (view) return view
    } catch {
      /* a broken presenter never hides the screen: try the next, then raw */
    }
  }
  return { kind: 'raw', text }
}

/** Box-drawing frame characters, as CLIs draw their input box and panels. */
const FRAME = /[\u2500-\u257f]/g
/** The CLI's own input line ("> ", "❯ "). */
const INPUT_ROW = /^[>❯›](\s|$)/
/** The CLI's own footer rows: key hints and tips. */
const HINT_ROW = /^(esc to (cancel|exit)\b|\? for shortcuts|(└\s*)?tip:)/i
/** The CLI's spinner line ("✻ Thinking… (3s · esc to interrupt)"): the card
 *  shows its own elapsed time. */
const SPINNER_ROW = /^\S\s+\S[^(]*…\s*\(\d+s\b/

/** The screen without the frames a CLI draws around its panels and prompts:
 *  each row's own edge marks stripped, frame-only rows left blank. Rows keep
 *  their place, so the menu readers see the prompt's own text. */
export function unframeScreen(screen: string): string {
  return screen
    .split('\n')
    .map((row) => row.replace(/^\s*[│┃║]\s?/, '').replace(/\s?[│┃║]\s*$/, '').replace(/\s+$/, ''))
    .map((row) => (row.replace(FRAME, '').trim() ? row : ''))
    .join('\n')
}

/** A row drawn only with frame characters: a box's edge or a rule. */
function frameOnly(row: string): boolean {
  return !!row.trim() && !row.replace(FRAME, '').trim()
}
/** A menu option on the CLI's cursor ("❯ 1. Yes"): never an input line. */
const MENU_ROW = /^[>❯›]\s*\d+[.)]/
/** A typed input that wraps continues on indented rows (or inside the box edge). */
const CONTINUATION_ROW = /^[\s│┃║]/
/** The most rows a typed input is taken to span before the box is given up on. */
const MAX_INPUT_ROWS = 8

/** The rows of the CLI's own input box at the bottom of its screen, for the
 *  live screen to leave out (the view has its own input box): the rule or
 *  frame above the input line, the line and its wrapped rows, the rule or
 *  frame under them, and the key-hint rows right below ("? for shortcuts").
 *  Only a box recognised for certain is left out; anything else — a menu, a
 *  permission question, an input line with no frame around it — returns an
 *  empty set and the screen shows whole. */
export function inputBoxRows(rows: readonly string[]): Set<number> {
  const hide = new Set<number>()
  const unframed = (i: number) => rows[i].replace(/^\s*[│┃║]\s?/, '').replace(/\s?[│┃║]\s*$/, '').trim()
  let input = -1
  for (let i = rows.length - 1; i >= 0; i--) {
    const text = unframed(i)
    if (INPUT_ROW.test(text)) {
      input = MENU_ROW.test(text) ? -1 : i
      break
    }
  }
  if (input < 1 || !frameOnly(rows[input - 1])) return hide
  let bottom = input + 1
  while (bottom < rows.length && bottom - input <= MAX_INPUT_ROWS && !frameOnly(rows[bottom])) {
    if (!CONTINUATION_ROW.test(rows[bottom]) && rows[bottom].trim()) return hide
    bottom++
  }
  if (bottom >= rows.length || !frameOnly(rows[bottom])) return hide
  for (let k = input - 1; k <= bottom; k++) hide.add(k)
  let last = bottom
  for (let k = bottom + 1; k < rows.length; k++) {
    const text = unframed(k)
    if (!text) continue
    if (!HINT_ROW.test(text)) break
    hide.add(k)
    last = k
  }
  // Blank rows the box sat between would leave a double gap: keep one.
  if (input < 2 || !rows[input - 2].trim()) {
    for (let k = last + 1; k < rows.length && !rows[k].trim(); k++) hide.add(k)
  }
  return hide
}

/** The CLI's own empty input line ("> " with nothing typed). */
export const EMPTY_INPUT_ROW = /^\s*[>❯›]\s*$/

/** The latest `max` lines of a working CLI's screen for the progress card:
 *  above the CLI's own input area (the view has its own input box), without
 *  frame-only, blank, empty-input, key-hint, tip or spinner rows, a row's own frame edges stripped, and
 *  a status line's padding cut to two spaces. */
export function progressLines(screen: string, max: number): string[] {
  const rows = unframeScreen(screen).split('\n')
  const content = (text: string) =>
    !!text.trim() && !HINT_ROW.test(text.trim()) && !SPINNER_ROW.test(text.trim()) && !EMPTY_INPUT_ROW.test(text)
  // An input line with only footer rows under it is the CLI's input area; one
  // with output under it is a turn's echoed prompt.
  let end = rows.length
  for (let i = rows.length - 1; i >= 0; i--) {
    if (!INPUT_ROW.test(rows[i].trim())) continue
    if (!rows.slice(i + 1).some(content)) end = i
    break
  }
  return rows
    .slice(0, end)
    .filter(content)
    .map((text) => text.replace(/(\S) {3,}(?=\S)/g, '$1  '))
    .slice(-max)
}

/** A screen row as the Formatted view's screen card draws it: the row's runs
 *  with the frame a CLI draws around a panel cut off its edges, and whether it
 *  holds columns or a drawing that only line up in a fixed-width font. */
export interface CardRow {
  runs: { text: string; style: string }[]
  /** Columns (two or more spaces inside the text) or box drawing: fixed width. */
  aligned: boolean
  /** The text of the row, for a click and for tests. */
  text: string
  /** The screen row it came from (0 = the top of the visible screen). */
  screenRow: number
  /** Screen cells cut off the row's left edge (a panel's frame). */
  cut: number
}

/** Cells a character takes on the terminal grid: two for wide (CJK,
 *  full-width, most emoji), one for the rest. */
function cells(ch: string): number {
  const c = ch.codePointAt(0) ?? 0
  return (c >= 0x1100 && c <= 0x115f) || (c >= 0x2e80 && c <= 0xa4cf) || (c >= 0xac00 && c <= 0xd7a3) ||
    (c >= 0xf900 && c <= 0xfaff) || (c >= 0xfe30 && c <= 0xfe4f) || (c >= 0xff00 && c <= 0xff60) ||
    (c >= 0xffe0 && c <= 0xffe6) || (c >= 0x1f300 && c <= 0x1faff) || (c >= 0x20000 && c <= 0x3fffd)
    ? 2
    : 1
}

/** The screen column of the character at `offset` in a card row's text. */
export function cardColumn(row: CardRow, offset: number): number {
  let col = row.cut
  for (const ch of Array.from(row.text.slice(0, Math.max(0, offset)))) col += cells(ch)
  return col
}

/** Box-drawing characters inside a row (not only at its edges). */
const INNER_FRAME = /[─-╿]/
/** Columns: two or more spaces between words. */
const COLUMNS = /\S {2,}\S/

/** The rows of the screen for the Formatted view's screen card: the CLI's own
 *  input box left out (the view has its own), rows drawn only with frame
 *  characters dropped, a panel's side edges cut off each row, and runs of
 *  blank rows kept to one. Blank rows at either end go too. */
export function screenCardRows(
  rows: readonly { runs: readonly { text: string; style: string }[] }[],
  opts: { keepInput?: boolean } = {}
): CardRow[] {
  const texts = rows.map((row) => row.runs.map((run) => run.text).join(''))
  const box = inputBoxRows(texts)
  const out: CardRow[] = []
  rows.forEach((row, i) => {
    // keepInput: the input box's own text rows stay (what is typed shows), its
    // frame and the key hints under it still go.
    if (box.has(i) && !(opts.keepInput && texts[i].trim() && !frameOnly(texts[i]) && !HINT_ROW.test(texts[i].trim()))) return
    const text = texts[i]
    // Only side edges (a blank row inside a panel): a blank row. Any other
    // row drawn only with frame characters is the frame itself.
    const edgesOnly = !!text.trim() && !text.replace(/[│┃║\s]/g, '')
    if (!edgesOnly && text.trim() && !text.replace(FRAME, '').trim()) return
    const runs = row.runs.map((run) => ({ ...run }))
    // The panel's left and right edges, with the one space beside each.
    const before = runs.length ? runs[0].text : ''
    if (runs.length) runs[0].text = runs[0].text.replace(/^\s*[│┃║]\s?/, '')
    const cut = Array.from(before.slice(0, before.length - (runs.length ? runs[0].text.length : 0))).reduce((n, ch) => n + cells(ch), 0)
    if (runs.length) runs[runs.length - 1].text = runs[runs.length - 1].text.replace(/\s?[│┃║]\s*$/, '').replace(/\s+$/, '')
    const kept = runs.filter((run) => run.text !== '')
    const plain = kept.map((run) => run.text).join('')
    if (!plain.trim() && (!out.length || !out[out.length - 1].text.trim())) return
    out.push({ runs: kept, aligned: INNER_FRAME.test(plain) || COLUMNS.test(plain.trim()), text: plain, screenRow: i, cut })
  })
  while (out.length && !out[out.length - 1].text.trim()) out.pop()
  return out
}

/** A row the CLI's cursor marks as the current option ("❯ Theme", "> 2. No"). */
export const CURSOR_ROW = /^\s*[❯›>▶➤→]\s*\S/
/** A row that reads as an option: the cursor's own, a numbered row, or one
 *  indented as the cursor's row is. */
const NUMBERED_ROW = /^\s*\d+[.)]\s+\S/

/** The arrow keys that move a CLI's menu cursor from its row to `to`, or null
 *  when the rows do not read as one list of options (the click then only
 *  focuses the card): the cursor row and the target must both be options, with
 *  only option rows between them. */
export function cursorMoveKeys(rows: readonly CardRow[], to: number): string | null {
  const at = rows.findIndex((row) => CURSOR_ROW.test(row.text))
  if (at < 0 || to < 0 || to >= rows.length || to === at) return null
  const indent = (text: string) => text.length - text.trimStart().length
  // The cursor row's text starts after its marker: the column options line up on.
  const column = rows[at].text.search(/[❯›>▶➤→]/) + 2
  const option = (text: string) =>
    !!text.trim() && (NUMBERED_ROW.test(text) || CURSOR_ROW.test(text) || Math.abs(indent(text) - column) <= 1)
  const [lo, hi] = at < to ? [at, to] : [to, at]
  for (let i = lo; i <= hi; i++) if (!option(rows[i].text)) return null
  return (to > at ? '\x1b[B' : '\x1b[A').repeat(hi - lo)
}

/** The command a running call was given, for a shell call: its `command`
 *  (or `cmd`) argument, as a string or an argv list. The input is the call's
 *  logged JSON text (RichStep tool_call input) or that object parsed. */
export function callCommand(input: unknown): string {
  if (typeof input === 'string') {
    try {
      input = JSON.parse(input)
    } catch {
      return ''
    }
  }
  if (!input || typeof input !== 'object') return ''
  const args = input as Record<string, unknown>
  const raw = args.command ?? args.cmd
  if (typeof raw === 'string') return raw
  if (Array.isArray(raw) && raw.every((part) => typeof part === 'string')) return raw.join(' ')
  return ''
}

/** A row that starts the CLI's next block: a step mark ("⏺", "•", "●"). */
const STEP_ROW = /^\s*[⏺•●◆▶]\s/
/** The CLI's own word that the command is still going ("Running…"). */
const RUNNING_ROW = /^\s*(running|executing|in progress)\b[\s.…]*(\(.*\))?\s*$/i
/** The marks a CLI puts in front of a command's output ("⎿", "└", "│"). */
const OUTPUT_MARK = /^\s*[⎿└│┃]\s?/

/** The latest lines a running shell command printed, read off the screen for
 *  the step that runs it: the rows under the row that shows the command, up
 *  to the CLI's next block, spinner or input area. Nothing (an empty list)
 *  when the command is not on the screen or nothing under it reads as its
 *  output: lines are never guessed. */
export function runningOutputLines(screen: string, command: string, max: number): string[] {
  const first = command.split('\n')[0].replace(/\s+/g, ' ').trim()
  if (first.length < 2) return []
  const needle = first.slice(0, 32)
  const rows = unframeScreen(screen).split('\n')
  const box = inputBoxRows(rows)
  let at = -1
  for (let i = rows.length - 1; i >= 0; i--) {
    if (!box.has(i) && rows[i].replace(/\s+/g, ' ').includes(needle)) {
      at = i
      break
    }
  }
  if (at < 0) return []
  const out: string[] = []
  for (let i = at + 1; i < rows.length; i++) {
    if (box.has(i)) break
    const text = rows[i]
    const trimmed = text.trim()
    if (STEP_ROW.test(text) || SPINNER_ROW.test(trimmed) || HINT_ROW.test(trimmed) || EMPTY_INPUT_ROW.test(text)) break
    if (INPUT_ROW.test(trimmed)) break
    const line = text.replace(OUTPUT_MARK, '').replace(/\s+$/, '')
    if (!line.trim() || RUNNING_ROW.test(line)) continue
    out.push(line)
  }
  return out.slice(-max)
}

/** A running command's part of the card's rows: from the last row that shows
 *  the command to the end. All the rows when the command is not on screen. */
export function commandCardRows(rows: CardRow[], command: string): CardRow[] {
  const needle = command.split('\n')[0].replace(/\s+/g, ' ').trim().slice(0, 32)
  if (needle.length >= 2) {
    for (let i = rows.length - 1; i >= 0; i--) {
      if (rows[i].text.replace(/\s+/g, ' ').includes(needle)) return rows.slice(i)
    }
  }
  return rows
}

export interface HintKey {
  key: 'esc' | 'ctrl-b' | 'ctrl-c'
  data: string
}

/** The keys a running command's rows say the CLI takes, as buttons: Esc and
 *  ⌃B when the CLI's hint names them, ⌃C always. */
export function commandHintKeys(rows: readonly CardRow[]): HintKey[] {
  const text = rows.map((row) => row.text).join('\n')
  const keys: HintKey[] = []
  if (/\besc to (interrupt|cancel|stop)\b/i.test(text)) keys.push({ key: 'esc', data: '\x1b' })
  if (/\bctrl\+b to (run in )?background\b/i.test(text)) keys.push({ key: 'ctrl-b', data: '\x02' })
  keys.push({ key: 'ctrl-c', data: '\x03' })
  return keys
}

export interface CursorRun {
  text: string
  style: string
  cursor?: true
}

/** A card row's runs with the cell at screen column `col` split out as the
 *  cursor (a space past the row's end). */
export function cursorRuns(row: CardRow, col: number): CursorRun[] {
  const at = col - row.cut
  const out: CursorRun[] = []
  let x = 0
  let placed = false
  for (const run of row.runs) {
    if (placed) {
      out.push(run)
      continue
    }
    let before = ''
    let i = 0
    const chars = Array.from(run.text)
    for (; i < chars.length && x + cells(chars[i]) <= at; i++) {
      before += chars[i]
      x += cells(chars[i])
    }
    if (i >= chars.length) {
      out.push(run)
      continue
    }
    if (before) out.push({ text: before, style: run.style })
    out.push({ text: chars[i], style: run.style, cursor: true })
    const rest = chars.slice(i + 1).join('')
    if (rest) out.push({ text: rest, style: run.style })
    placed = true
  }
  if (!placed && at >= 0) {
    if (at > x) out.push({ text: ' '.repeat(at - x), style: '' })
    out.push({ text: ' ', style: '', cursor: true })
  }
  return out
}
