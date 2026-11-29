/**
 * Keys typed into the Formatted view's live screen strip, as the bytes the
 * terminal sends for them: Navide's own chords first
 * (packages/plugin-ui/src/terminalInput.ts keyHandler), then xterm's encoding.
 * null leaves the key to the page — ⌘C copies, Ctrl+1–9 reach the App's pane
 * quick-select, ⌘V and (off macOS) Ctrl+V fire the paste event — exactly the
 * keys the terminal does not send either.
 */

export interface StripKey {
  key: string
  code?: string
  shiftKey: boolean
  ctrlKey: boolean
  altKey: boolean
  metaKey: boolean
  isComposing?: boolean
  keyCode?: number
}

export type StripKeyAction =
  | { kind: 'send'; data: string }
  /** The CLI's newline chord (⇧↩, ⌘↩, and ⌃↩ in an agent pane). */
  | { kind: 'newline' }
  | null

const CSI = '\x1b['
const SS3 = '\x1bO'

const ARROWS: Record<string, string> = { ArrowUp: 'A', ArrowDown: 'B', ArrowRight: 'C', ArrowLeft: 'D' }
const HOME_END: Record<string, string> = { Home: 'H', End: 'F' }
const TILDE: Record<string, string> = { Insert: '2', Delete: '3', PageUp: '5', PageDown: '6' }
const FN: Record<string, string> = {
  F1: 'P', F2: 'Q', F3: 'R', F4: 'S',
}
const FN_TILDE: Record<string, string> = {
  F5: '15', F6: '17', F7: '18', F8: '19', F9: '20', F10: '21', F11: '23', F12: '24',
}

// Ctrl with a punctuation key, as xterm encodes it.
// (Ctrl with a digit is the App's: see below.)
const CTRL_PUNCT: Record<string, string> = {
  '@': '\x00', ' ': '\x00', '[': '\x1b', '\\': '\x1c', ']': '\x1d',
  '^': '\x1e', '_': '\x1f', '-': '\x1f', '?': '\x7f',
}

/** xterm's modifier parameter: 1 + shift(1) + alt(2) + ctrl(4). */
function modParam(e: StripKey): number {
  return 1 + (e.shiftKey ? 1 : 0) + (e.altKey ? 2 : 0) + (e.ctrlKey ? 4 : 0)
}

export function stripKeyAction(
  e: StripKey,
  opts: { isMac: boolean; isAgentPane: boolean; appCursorKeys: boolean }
): StripKeyAction {
  if (e.isComposing || e.keyCode === 229) return null
  const { shiftKey: shift, ctrlKey: ctrl, altKey: alt, metaKey: meta } = e
  const send = (data: string): StripKeyAction => ({ kind: 'send', data })

  if (e.key === 'Enter') {
    const newline =
      (shift && !meta && !alt && !ctrl) ||
      (opts.isAgentPane && ctrl && !meta && !alt && !shift) ||
      (meta && !ctrl && !alt && !shift)
    if (newline) return { kind: 'newline' }
    if (alt && !ctrl && !meta) return send('\x1b\r')
    return meta || ctrl ? null : send('\r')
  }

  // Paste chords: the browser's paste event takes them, as in the terminal.
  if (meta && !ctrl && !alt && e.key.toLowerCase() === 'v') return null
  if (!opts.isMac && ctrl && !meta && !alt && e.key.toLowerCase() === 'v') return null

  // Navide's macOS line-edit chords.
  if (meta && !shift && e.key === 'Backspace') return send('\x15')
  if (meta && !shift && e.key === 'ArrowLeft') return send('\x01')
  if (meta && !shift && e.key === 'ArrowRight') return send('\x05')
  if (alt && !shift && !ctrl && !meta && e.key === 'Backspace') return send('\x17')
  // Every other ⌘ chord is the App's or the browser's (⌘C copy, ⌘W, ⌘R…).
  if (meta) return null

  // Ctrl+1–9: the App's pane quick-select, never the CLI's.
  if (ctrl && !alt && /^(Digit|Numpad)[1-9]$/.test(e.code ?? '')) return null

  const mods = shift || alt || ctrl
  const arrow = ARROWS[e.key]
  if (arrow) {
    // Shift+←/→ in the terminal extends its selection and sends the plain arrow.
    if (!mods || (shift && !alt && !ctrl && (arrow === 'C' || arrow === 'D'))) {
      return send((opts.appCursorKeys ? SS3 : CSI) + arrow)
    }
    return send(`${CSI}1;${modParam(e)}${arrow}`)
  }
  const he = HOME_END[e.key]
  if (he) return send(mods ? `${CSI}1;${modParam(e)}${he}` : (opts.appCursorKeys ? SS3 : CSI) + he)
  const tilde = TILDE[e.key]
  if (tilde) return send(mods ? `${CSI}${tilde};${modParam(e)}~` : `${CSI}${tilde}~`)
  const fn = FN[e.key]
  if (fn) return send(mods ? `${CSI}1;${modParam(e)}${fn}` : SS3 + fn)
  const fnTilde = FN_TILDE[e.key]
  if (fnTilde) return send(mods ? `${CSI}${fnTilde};${modParam(e)}~` : `${CSI}${fnTilde}~`)

  switch (e.key) {
    case 'Escape': return send(alt ? '\x1b\x1b' : '\x1b')
    case 'Tab': return send(shift ? '\x1b[Z' : alt ? '\x1b\t' : '\t')
    case 'Backspace': return send(ctrl ? '\x08' : alt ? '\x1b\x7f' : '\x7f')
  }

  if (ctrl && !alt) {
    const k = e.key
    if (/^[a-z]$/i.test(k)) return send(String.fromCharCode(k.toLowerCase().charCodeAt(0) - 96))
    const punct = CTRL_PUNCT[k]
    return punct === undefined ? null : send(punct)
  }

  // On macOS Option composes a character (å, ∑…), which the key already is.
  if (Array.from(e.key).length === 1) {
    if (alt && !opts.isMac) return send('\x1b' + e.key)
    return send(e.key)
  }
  return null
}
