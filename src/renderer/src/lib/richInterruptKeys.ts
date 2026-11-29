/** The interrupt keys a person presses on the Formatted view, as the bytes the
 *  terminal sends for them: Esc is '\x1b' and Ctrl+C '\x03' there too (xterm
 *  passes both straight through; Cmd+C, not Ctrl+C, is copy). Null for every
 *  other key, and for one a control inside the view already handled or that
 *  is part of an IME composition (Esc there cancels the composition). */
export function interruptKeyBytes(e: KeyboardEvent): string | null {
  if (e.defaultPrevented || e.isComposing) return null
  if (e.metaKey || e.altKey || e.shiftKey) return null
  if (e.key === 'Escape' && !e.ctrlKey) return '\x1b'
  if (e.ctrlKey && e.key.toLowerCase() === 'c') return '\x03'
  return null
}
