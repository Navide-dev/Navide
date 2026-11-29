/**
 * Terminal ↔ Formatted scroll correspondence: which turn a terminal row
 * belongs to, and which row a turn starts on. The terminal's rows and the
 * log's turns have no one-to-one link, so a turn is found by its prompt as the
 * CLI echoed it into the scrollback — the same turn, not the same line.
 */

/** A buffer line as the terminal holds it, wrapped rows joined. */
export interface BufferLine {
  /** Buffer row the line starts on. */
  row: number
  text: string
}

/** Characters of a prompt's first line that identify it in the scrollback:
 *  short enough to sit on one row of a narrow pane. */
const PROMPT_KEY_CHARS = 24

const collapse = (s: string): string => s.replace(/\s+/g, ' ').trim()

function promptKey(prompt: string): string {
  const first = prompt.split('\n').find((l) => l.trim()) ?? ''
  return Array.from(collapse(first)).slice(0, PROMPT_KEY_CHARS).join('')
}

const escapeRe = (s: string): string => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/**
 * The buffer row each turn starts on, in turn order; null where its prompt is
 * not in the scrollback (a turn from before it, or one without a prompt).
 * A prompt counts only at the start of a line, after at most the CLI's prompt
 * marker, so a reply quoting it does not; and turns are matched in order, so
 * a repeated prompt maps to its own occurrence.
 */
export function locateTurnRows(lines: readonly BufferLine[], prompts: readonly string[]): (number | null)[] {
  let from = 0
  return prompts.map((prompt) => {
    const key = promptKey(prompt)
    if (!key) return null
    const re = new RegExp(`^[^\\p{L}\\p{N}]{0,4}${escapeRe(key)}`, 'u')
    for (let i = from; i < lines.length; i++) {
      if (re.test(collapse(lines[i].text))) {
        from = i + 1
        return lines[i].row
      }
    }
    return null
  })
}

/** Index of the turn showing at `row`: the last located turn starting at or
 *  above it; -1 when none does. */
export function turnIndexAtRow(rows: readonly (number | null)[], row: number): number {
  let at = -1
  rows.forEach((r, i) => {
    if (r !== null && r <= row) at = i
  })
  return at
}

/** The row to scroll the terminal to for turn `index`: its own row, else the
 *  nearest located turn before it; null when there is none. */
export function rowForTurnIndex(rows: readonly (number | null)[], index: number): number | null {
  for (let i = Math.min(index, rows.length - 1); i >= 0; i--) {
    if (rows[i] !== null) return rows[i]
  }
  return null
}
