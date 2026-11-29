/**
 * The Formatted view's input box, keystroke by keystroke.
 *
 * The CLI's own input line is the only real one. The box is a local echo of
 * it: every key is sent to the CLI as the bytes the terminal sends for that
 * key (packages/plugin-ui/src/terminalInput.ts and xterm's own encoding), and
 * the box applies the same edit to its copy so the person sees what they
 * typed. Keys whose effect only the CLI knows — history, Tab completion, Esc,
 * Ctrl chords — are sent and the box is read back from the screen afterwards.
 */
import { claudeComposerText, boxHoldsUserDraft, unwrapComposer } from './claudeComposer'

export interface KeyLike {
  key: string
  code?: string
  shiftKey: boolean
  ctrlKey: boolean
  altKey: boolean
  metaKey: boolean
  isComposing?: boolean
  keyCode?: number
}

/** What a keydown in the box does.
 *  - submit: Enter, sent as typed;
 *  - newline: the terminal's newline chord, a line break in the box too;
 *  - delete: an edit at the caret the box mirrors natively (`keys` sent first);
 *  - forward: sent as is; the CLI decides what the line becomes, so the box
 *    is read back from the screen (`resync`);
 *  - native: the box's own caret movement or the browser's / App's handling,
 *    nothing sent now (the CLI's cursor follows before the next edit). */
export type ComposerKeyAction =
  | { kind: 'submit' }
  | { kind: 'newline' }
  | { kind: 'delete'; keys: string }
  | { kind: 'forward'; keys: string }
  | { kind: 'native' }

const PLAIN_KEYS: Record<string, string> = {
  Tab: '\t',
  Escape: '\x1b',
  PageUp: '\x1b[5~',
  PageDown: '\x1b[6~',
}

const ARROW_UP = '\x1b[A'
const ARROW_DOWN = '\x1b[B'
const ARROW_RIGHT = '\x1b[C'
const ARROW_LEFT = '\x1b[D'

/** The action for a keydown; `caretLine` says whether the caret is on the
 *  box's first and/or last line, where ↑/↓ belong to the CLI's history. */
export function composerKeyAction(
  e: KeyLike,
  opts: { isAgentPane: boolean; onFirstLine: boolean; onLastLine: boolean; ctrlVPastes?: boolean }
): ComposerKeyAction {
  // An IME is composing (or the browser reports its placeholder key): the
  // composition is the IME's until it commits, exactly as in the terminal.
  if (e.isComposing || e.keyCode === 229) return { kind: 'native' }
  const { shiftKey: shift, ctrlKey: ctrl, altKey: alt, metaKey: meta } = e
  const none = !shift && !ctrl && !alt && !meta

  if (e.key === 'Enter') {
    // The terminal's newline chords (terminalInput.ts keyHandler).
    const newline =
      (shift && !meta && !alt && !ctrl) ||
      (opts.isAgentPane && ctrl && !meta && !alt && !shift) ||
      (meta && !ctrl && !alt && !shift)
    if (newline) return { kind: 'newline' }
    if (none) return { kind: 'submit' }
    return { kind: 'native' }
  }

  // macOS line-edit chords, as the terminal maps them.
  if (e.key === 'Backspace') {
    if (meta && !shift) return { kind: 'delete', keys: '\x15' }
    if (alt && !shift) return { kind: 'delete', keys: '\x17' }
    if (!meta && !alt && !ctrl) return { kind: 'delete', keys: '\x7f' }
    return { kind: 'native' }
  }
  if (e.key === 'Delete' && !meta && !alt && !ctrl) return { kind: 'delete', keys: '\x1b[3~' }

  if (e.key === 'ArrowUp' && none && opts.onFirstLine) return { kind: 'forward', keys: ARROW_UP }
  if (e.key === 'ArrowDown' && none && opts.onLastLine) return { kind: 'forward', keys: ARROW_DOWN }
  if (e.key === 'Tab' && shift && !ctrl && !alt && !meta) return { kind: 'forward', keys: '\x1b[Z' }
  if (none && PLAIN_KEYS[e.key]) return { kind: 'forward', keys: PLAIN_KEYS[e.key] }

  // Ctrl+letter: the control byte, as xterm encodes it. Ctrl+1–9 belong to the
  // App (pane quick-select) and never reach a CLI. Ctrl+V pastes on Windows,
  // as in the terminal: the browser's paste event takes it.
  if (ctrl && e.key.toLowerCase() === 'v' && opts.ctrlVPastes) return { kind: 'native' }
  if (ctrl && !meta && !alt && !shift && /^[a-z]$/i.test(e.key)) {
    return { kind: 'forward', keys: String.fromCharCode(e.key.toLowerCase().charCodeAt(0) - 96) }
  }
  return { kind: 'native' }
}

/** Code points before a UTF-16 offset: the unit the CLI's cursor moves in. */
export function codePointIndex(text: string, utf16: number): number {
  return Array.from(text.slice(0, utf16)).length
}

/** The arrow keys that move the CLI's cursor from one code-point offset to another. */
export function caretMoveKeys(from: number, to: number): string {
  if (to === from) return ''
  return (to > from ? ARROW_RIGHT : ARROW_LEFT).repeat(Math.abs(to - from))
}

/** Widest row of a screen: the terminal's columns as far as the box is concerned. */
function screenCols(screen: string): number {
  let cols = 0
  for (const row of screen.split('\n')) cols = Math.max(cols, Array.from(row).length)
  return cols
}

/** The CLI's input line as the screen shows it, when this CLI's box can be
 *  read (Claude Code today); null when it cannot. */
export function readComposerBox(agentKey: string, screen: string): string | null {
  if (agentKey !== 'claude') return null
  const box = claudeComposerText(screen)
  return box === null ? null : unwrapComposer(box, screenCols(screen))
}

/** What the box starts with when the view opens: the half-written line the
 *  terminal tracked the person typing. Claude Code's box holds the whole of it
 *  (the tracker keeps only the last 100 chars of the current line), so it is
 *  taken from the screen when the screen shows that same draft — never an
 *  empty box's suggested prompt, which reads like text on a plain read. */
export function seedDraft(agentKey: string, screen: string, draft: string): string {
  if (!draft) return ''
  if (agentKey === 'claude') {
    const box = claudeComposerText(screen)
    if (box && boxHoldsUserDraft(box, draft)) return unwrapComposer(box, screenCols(screen))
  }
  return draft
}
