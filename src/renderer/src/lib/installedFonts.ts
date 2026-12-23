// Which of a list of font families this machine has. A font is there when
// text drawn in it measures differently from every generic fallback alone.

/** Proportional fonts offered for conversation text. */
export const CHAT_FONT_CANDIDATES: readonly string[] = [
  'PingFang TC', 'PingFang SC', 'Hiragino Sans', 'Helvetica Neue', 'Helvetica', 'Arial',
  'Avenir Next', 'Verdana', 'Georgia', 'Times New Roman', 'Noto Sans TC', 'Noto Sans CJK TC',
  'Microsoft JhengHei', 'Segoe UI', 'Ubuntu',
]

/** Monospace fonts offered for code and the terminal. */
export const CODE_FONT_CANDIDATES: readonly string[] = [
  'Menlo', 'Monaco', 'SF Mono', 'JetBrains Mono', 'Fira Code', 'Cascadia Code', 'Source Code Pro',
  'IBM Plex Mono', 'Andale Mono', 'Courier New', 'Consolas', 'DejaVu Sans Mono', 'Ubuntu Mono',
]

const GENERICS = ['monospace', 'sans-serif', 'serif']
const SAMPLE = 'mmmmmmmmmmlli10OO@#字型'

/** The installed subset of `candidates`, in their order; empty when text
 *  cannot be measured. */
export function installedFonts(candidates: readonly string[]): string[] {
  let ctx: CanvasRenderingContext2D | null = null
  try {
    ctx = document.createElement('canvas').getContext('2d')
  } catch {
    ctx = null
  }
  if (!ctx) return []
  const c = ctx
  const width = (font: string): number => {
    c.font = `72px ${font}`
    return c.measureText(SAMPLE).width
  }
  const bases = GENERICS.map((generic) => [generic, width(generic)] as const)
  return candidates.filter((name) => bases.some(([generic, base]) => width(`"${name}", ${generic}`) !== base))
}
