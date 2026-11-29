/**
 * The terminal's visible screen as styled rows, for the Formatted view's live
 * screen strip: each row is runs of text with the colours and attributes the
 * terminal draws them with, read straight from xterm's buffer (nothing is
 * re-parsed from the PTY stream). READ-ONLY on the terminal.
 */

/** One run of cells that share a style. `style` is inline CSS ('' = default). */
export interface ScreenRun {
  text: string
  style: string
}

export interface ScreenRow {
  /** Text plus styles: equal signatures render identically (v-memo key). */
  sig: string
  runs: ScreenRun[]
}

/** The subset of xterm's ITheme the rows are coloured with. */
export interface ScreenTheme {
  foreground?: string
  background?: string
  black?: string
  red?: string
  green?: string
  yellow?: string
  blue?: string
  magenta?: string
  cyan?: string
  white?: string
  brightBlack?: string
  brightRed?: string
  brightGreen?: string
  brightYellow?: string
  brightBlue?: string
  brightMagenta?: string
  brightCyan?: string
  brightWhite?: string
}

/** The subset of xterm's IBufferCell read here. */
export interface CellLike {
  getChars(): string
  getWidth(): number
  isFgDefault(): boolean
  isFgPalette(): boolean
  isFgRGB(): boolean
  getFgColor(): number
  isBgDefault(): boolean
  isBgPalette(): boolean
  isBgRGB(): boolean
  getBgColor(): number
  isBold(): number
  isItalic(): number
  isDim(): number
  isUnderline(): number
  isInverse(): number
  isInvisible(): number
  isStrikethrough(): number
}

export interface LineLike {
  getCell(x: number, cell?: CellLike): CellLike | undefined
}

export interface ScreenSource {
  rows: number
  cols: number
  buffer: { active: { baseY: number; getLine(y: number): LineLike | undefined } }
  options: { theme?: ScreenTheme }
}

const ANSI_KEYS = [
  'black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white',
  'brightBlack', 'brightRed', 'brightGreen', 'brightYellow', 'brightBlue', 'brightMagenta', 'brightCyan', 'brightWhite',
] as const

// xterm's own defaults for the 16 ANSI colours, used when the theme omits one.
const ANSI_FALLBACK = [
  '#2e3436', '#cc0000', '#4e9a06', '#c4a000', '#3465a4', '#75507b', '#06989a', '#d3d7cf',
  '#555753', '#ef2929', '#8ae234', '#fce94f', '#729fcf', '#ad7fa8', '#34e2e2', '#eeeeec',
]

const hex2 = (n: number): string => n.toString(16).padStart(2, '0')

/** Colour of palette index 0–255 under this theme (16–255 are xterm's fixed cube and greys). */
export function paletteColor(index: number, theme: ScreenTheme): string {
  if (index < 16) return theme[ANSI_KEYS[index]] ?? ANSI_FALLBACK[index]
  if (index < 232) {
    const i = index - 16
    const level = (v: number): number => (v === 0 ? 0 : 55 + v * 40)
    return `#${hex2(level(Math.floor(i / 36)))}${hex2(level(Math.floor(i / 6) % 6))}${hex2(level(i % 6))}`
  }
  const grey = 8 + (index - 232) * 10
  return `#${hex2(grey)}${hex2(grey)}${hex2(grey)}`
}

function fgOf(cell: CellLike, theme: ScreenTheme): string | null {
  if (cell.isFgRGB()) return `#${cell.getFgColor().toString(16).padStart(6, '0')}`
  if (cell.isFgPalette()) {
    // Bold text in one of the 8 base colours is drawn bright, as xterm does.
    const c = cell.getFgColor()
    return paletteColor(cell.isBold() && c < 8 ? c + 8 : c, theme)
  }
  return null
}

function bgOf(cell: CellLike, theme: ScreenTheme): string | null {
  if (cell.isBgRGB()) return `#${cell.getBgColor().toString(16).padStart(6, '0')}`
  if (cell.isBgPalette()) return paletteColor(cell.getBgColor(), theme)
  return null
}

function styleOf(cell: CellLike, theme: ScreenTheme): string {
  let fg = fgOf(cell, theme)
  let bg = bgOf(cell, theme)
  if (cell.isInverse()) {
    const f = fg ?? theme.foreground ?? 'inherit'
    fg = bg ?? theme.background ?? 'transparent'
    bg = f
  }
  const parts: string[] = []
  if (cell.isInvisible()) parts.push('visibility:hidden')
  if (fg) parts.push(`color:${fg}`)
  if (bg) parts.push(`background:${bg}`)
  if (cell.isBold()) parts.push('font-weight:bold')
  if (cell.isItalic()) parts.push('font-style:italic')
  if (cell.isDim()) parts.push('opacity:0.6')
  const lines = [cell.isUnderline() ? 'underline' : '', cell.isStrikethrough() ? 'line-through' : ''].filter(Boolean)
  if (lines.length) parts.push(`text-decoration:${lines.join(' ')}`)
  return parts.join(';')
}

/** One buffer line as styled runs, trailing default-styled blanks dropped. */
export function styledRow(line: LineLike | undefined, cols: number, theme: ScreenTheme): ScreenRow {
  const runs: ScreenRun[] = []
  if (line) {
    let cell: CellLike | undefined
    for (let x = 0; x < cols; x++) {
      cell = line.getCell(x, cell)
      if (!cell) break
      // A wide character's second cell has width 0 and no text of its own.
      if (cell.getWidth() === 0) continue
      const text = cell.getChars() || ' '
      const style = styleOf(cell, theme)
      const last = runs[runs.length - 1]
      if (last && last.style === style) last.text += text
      else runs.push({ text, style })
    }
  }
  // Trailing blanks in the default style draw nothing; a styled blank (a
  // highlighted bar) does, so it stays.
  while (runs.length && !runs[runs.length - 1].style) {
    const last = runs[runs.length - 1]
    last.text = last.text.replace(/\s+$/, '')
    if (last.text) break
    runs.pop()
  }
  return { sig: runs.map((r) => `${r.style}\u0001${r.text}`).join('\u0002'), runs }
}

/** Every visible row of the screen, top to bottom. */
export function readStyledScreen(term: ScreenSource): ScreenRow[] {
  const buffer = term.buffer.active
  const theme = term.options.theme ?? {}
  const rows: ScreenRow[] = []
  for (let r = 0; r < term.rows; r++) rows.push(styledRow(buffer.getLine(buffer.baseY + r), term.cols, theme))
  return rows
}

/** The rows with blank rows dropped from both ends. */
export function trimScreenRows(rows: readonly ScreenRow[]): ScreenRow[] {
  let start = 0
  let end = rows.length
  while (start < end && rows[start].runs.length === 0) start++
  while (end > start && rows[end - 1].runs.length === 0) end--
  return rows.slice(start, end)
}
