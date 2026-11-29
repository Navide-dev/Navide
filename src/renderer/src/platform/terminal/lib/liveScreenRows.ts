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
  getCode(): number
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
  options: { theme?: ScreenTheme; minimumContrastRatio?: number }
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

// ── Minimum contrast, as xterm draws it (common/Color.ts rgba.ensureContrastRatio,
// DomRendererRowFactory._applyMinimumContrast): a foreground too close to its
// background is darkened or lightened 10% a step until the ratio is met.

type Rgb = [number, number, number]

function parseHex(css: string | undefined): Rgb | null {
  const m = /^#([0-9a-f]{3}|[0-9a-f]{6})(?:[0-9a-f]{2})?$/i.exec(css ?? '')
  if (!m) return null
  const h = m[1].length === 3 ? [...m[1]].map((c) => c + c).join('') : m[1]
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)]
}

function luminance([r, g, b]: Rgb): number {
  const lin = (v: number): number => {
    const s = v / 255
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4)
  }
  return lin(r) * 0.2126 + lin(g) * 0.7152 + lin(b) * 0.0722
}

function contrast(a: number, b: number): number {
  return a < b ? (b + 0.05) / (a + 0.05) : (a + 0.05) / (b + 0.05)
}

function reduce(bg: Rgb, fg: Rgb, ratio: number): Rgb {
  let [r, g, b] = fg
  const bgL = luminance(bg)
  while (contrast(luminance([r, g, b]), bgL) < ratio && (r > 0 || g > 0 || b > 0)) {
    r -= Math.max(0, Math.ceil(r * 0.1))
    g -= Math.max(0, Math.ceil(g * 0.1))
    b -= Math.max(0, Math.ceil(b * 0.1))
  }
  return [r, g, b]
}

function increase(bg: Rgb, fg: Rgb, ratio: number): Rgb {
  let [r, g, b] = fg
  const bgL = luminance(bg)
  while (contrast(luminance([r, g, b]), bgL) < ratio && (r < 255 || g < 255 || b < 255)) {
    r = Math.min(255, r + Math.ceil((255 - r) * 0.1))
    g = Math.min(255, g + Math.ceil((255 - g) * 0.1))
    b = Math.min(255, b + Math.ceil((255 - b) * 0.1))
  }
  return [r, g, b]
}

/** The foreground xterm draws for this pair, or null when it already meets `ratio`. */
export function ensureContrast(bgCss: string, fgCss: string, ratio: number): string | null {
  const bg = parseHex(bgCss)
  const fg = parseHex(fgCss)
  if (!bg || !fg) return null
  const bgL = luminance(bg)
  const fgL = luminance(fg)
  if (contrast(bgL, fgL) >= ratio) return null
  const [first, second] = fgL < bgL ? [reduce, increase] : [increase, reduce]
  let out = first(bg, fg, ratio)
  const outRatio = contrast(bgL, luminance(out))
  if (outRatio < ratio) {
    const other = second(bg, fg, ratio)
    if (contrast(bgL, luminance(other)) >= outRatio) out = other
  }
  return `#${out.map(hex2).join('')}`
}

/** Box-drawing, block and Powerline glyphs are drawn as shapes, not held to the ratio. */
function exemptFromContrast(code: number): boolean {
  return (code >= 0x2500 && code <= 0x259f) || (code >= 0xe0a4 && code <= 0xe0d6)
}

const contrastCache = new Map<string, string | null>()

function styleOf(cell: CellLike, theme: ScreenTheme, minContrast: number): string {
  let fg = fgOf(cell, theme)
  let bg = bgOf(cell, theme)
  if (cell.isInverse()) {
    const f = fg ?? theme.foreground ?? 'inherit'
    fg = bg ?? theme.background ?? 'transparent'
    bg = f
  }
  if (minContrast > 1 && !exemptFromContrast(cell.getCode())) {
    const ratio = minContrast / (cell.isDim() ? 2 : 1)
    const fgCss = fg ?? theme.foreground ?? ''
    const bgCss = bg ?? theme.background ?? ''
    const key = `${bgCss}|${fgCss}|${ratio}`
    let adjusted = contrastCache.get(key)
    if (adjusted === undefined) {
      adjusted = ensureContrast(bgCss, fgCss, ratio)
      if (contrastCache.size > 512) contrastCache.clear()
      contrastCache.set(key, adjusted)
    }
    if (adjusted) fg = adjusted
  }
  const parts: string[] = []
  if (cell.isInvisible()) parts.push('visibility:hidden')
  if (fg) parts.push(`color:${fg}`)
  if (bg) parts.push(`background:${bg}`)
  if (cell.isBold()) parts.push('font-weight:bold')
  if (cell.isItalic()) parts.push('font-style:italic')
  if (cell.isDim()) parts.push('opacity:0.5')
  const lines = [cell.isUnderline() ? 'underline' : '', cell.isStrikethrough() ? 'line-through' : ''].filter(Boolean)
  if (lines.length) parts.push(`text-decoration:${lines.join(' ')}`)
  return parts.join(';')
}

/** One buffer line as styled runs, trailing default-styled blanks dropped. */
export function styledRow(line: LineLike | undefined, cols: number, theme: ScreenTheme, minContrast = 1): ScreenRow {
  const runs: ScreenRun[] = []
  if (line) {
    let cell: CellLike | undefined
    for (let x = 0; x < cols; x++) {
      cell = line.getCell(x, cell)
      if (!cell) break
      // A wide character's second cell has width 0 and no text of its own.
      if (cell.getWidth() === 0) continue
      const text = cell.getChars() || ' '
      const style = styleOf(cell, theme, minContrast)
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
  const minContrast = term.options.minimumContrastRatio ?? 1
  const rows: ScreenRow[] = []
  for (let r = 0; r < term.rows; r++) rows.push(styledRow(buffer.getLine(buffer.baseY + r), term.cols, theme, minContrast))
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
