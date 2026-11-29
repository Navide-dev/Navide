/**
 * Reading a CLI's input line back off its screen, for the Formatted input box
 * (lib/richComposerKeys.ts): after a key only the CLI knows the effect of —
 * history, Tab completion, Esc — the box takes the line from here.
 *
 * Each CLI draws its input line its own way, so each gets a reader,
 * registered by agent key. A reader returns the line as typed ('' for an
 * empty one — never the dimmed placeholder or suggestion an empty line shows),
 * or null when the screen shows no input line it recognizes. A CLI with no
 * reader, or a screen no reader claims, keeps the box's own echo.
 */
import { claudeComposerText, unwrapComposer } from './claudeComposer'

/** The input line on this screen, or null when it cannot be found. */
export type ComposerReader = (screen: string) => string | null

const readers = new Map<string, ComposerReader[]>()

/** Add a reader for one CLI, tried before those added earlier; returns its removal. */
export function registerComposerReader(agentKey: string, reader: ComposerReader): () => void {
  const list = readers.get(agentKey) ?? []
  list.unshift(reader)
  readers.set(agentKey, list)
  return () => {
    const at = list.indexOf(reader)
    if (at >= 0) list.splice(at, 1)
  }
}

/** True when some reader is registered for this CLI. */
export function hasComposerReader(agentKey: string): boolean {
  return (readers.get(agentKey)?.length ?? 0) > 0
}

/** The CLI's input line as its screen shows it, or null when no reader can tell. */
export function readComposerLine(agentKey: string, screen: string): string | null {
  for (const reader of readers.get(agentKey) ?? []) {
    try {
      const line = reader(screen)
      if (line !== null) return line
    } catch {
      /* a broken reader never takes the box over: try the next */
    }
  }
  return null
}

/** Widest row of a screen: the terminal's columns as far as a box is concerned. */
export function screenCols(screen: string): number {
  let cols = 0
  for (const row of screen.split('\n')) cols = Math.max(cols, Array.from(row).length)
  return cols
}

/** '' for a line that is only one of the CLI's placeholders. */
function withoutPlaceholder(line: string, placeholders: readonly string[]): string {
  return placeholders.includes(line.trim()) ? '' : line
}

// ── Claude Code ─────────────────────────────────────────────────────────────
// A "❯" row between two full-width rules.
registerComposerReader('claude', (screen) => {
  const box = claudeComposerText(screen)
  return box === null ? null : unwrapComposer(box, screenCols(screen))
})

// ── Gemini-family Ink box (Qwen Code) ───────────────────────────────────────
// "│ > text │" inside a rounded box; the same frame claudeComposerText reads.
// An empty box shows this placeholder in dim text.
const QWEN_PLACEHOLDERS = ['Type your message or @path/to/file']
registerComposerReader('qwen', (screen) => {
  const box = claudeComposerText(screen)
  return box === null ? null : withoutPlaceholder(unwrapComposer(box, screenCols(screen)), QWEN_PLACEHOLDERS)
})

// ── Codex ───────────────────────────────────────────────────────────────────
// The composer is the last "›" row at the left edge with its indented
// continuation rows, up to a blank row or the footer. A "› 1." row is a
// selection list, not the composer. An empty composer shows one of these
// example prompts, dimmed.
const CODEX_PLACEHOLDERS = [
  'Ask Codex to do anything',
  'Explain this codebase',
  'Summarize recent commits',
  'Implement {feature}',
  'Find and fix a bug in @filename',
  'Write tests for @filename',
  'Improve documentation in @filename',
  'Run /review on my current changes',
  'Use /skills to list available skills',
]
const CODEX_PROMPT = /^\s{0,2}›(?:\s|$)/
const CODEX_MENU_ROW = /^\s{0,2}›\s+\d+\.\s/
const CODEX_CONTINUATION = /^ {2}\S/
export function codexComposerText(screen: string): string | null {
  const rows = screen.split('\n')
  for (let at = rows.length - 1; at >= 0; at--) {
    if (!CODEX_PROMPT.test(rows[at]) || CODEX_MENU_ROW.test(rows[at])) continue
    const lines = [rows[at].replace(/^\s{0,2}›\s?/, '')]
    for (let j = at + 1; j < rows.length && CODEX_CONTINUATION.test(rows[j]); j++) lines.push(rows[j].slice(2))
    const box = lines.map((l) => l.replace(/\s+$/, '')).join('\n')
    return withoutPlaceholder(unwrapComposer(box, screenCols(screen)), CODEX_PLACEHOLDERS)
  }
  return null
}
registerComposerReader('codex', codexComposerText)

// ── Aider ───────────────────────────────────────────────────────────────────
// A line editor: the prompt ("> ", or "<mode>> ") is the last non-blank row.
const AIDER_PROMPT = /^(?:[\w-]+)?> ?(.*)$/
registerComposerReader('aider', (screen) => {
  const rows = screen.split('\n').map((r) => r.replace(/\s+$/, ''))
  let at = rows.length - 1
  while (at >= 0 && rows[at] === '') at--
  const m = at >= 0 ? AIDER_PROMPT.exec(rows[at]) : null
  return m ? m[1] : null
})
