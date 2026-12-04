// A third-party Navide plugin's ui.writeKeybindings is a proposal (API 1.5.0,
// Navide 0.2.53): the Host reads the content the package sent, keeps only the
// rules it adds, and refuses the whole proposal when one of them would take a
// key the Host or the user already uses, binds a command the package did not
// declare, or when the proposal drops or changes a rule already in the file.
// What passes is shown to the user, who applies it; the Host then writes the
// file itself, from the user's current file plus those additions.
//
// The Host's keys are the defaults of both platforms: main has no navigator,
// so `defaults` alone would hold one platform's set. Refusing a key that is
// only bound on the other platform costs a package one suggestion; letting it
// through would shadow a core shortcut for someone (docs/en-US/keybindings.md).
import type { KeybindingRule, ParsedKey } from '../../../packages/plugin-ui/src/shared/keybindings/types'
import { defaults, settingsKeySpec, sidebarTabKeySpec } from '../../../packages/plugin-ui/src/shared/keybindings/defaults'
import { canonicalizeKeySpec, formatParsedKey, isFnKey, isLoneModifierKey, parseKey, validateKeySpec } from '../../../packages/plugin-ui/src/shared/keybindings/parseKey'

/** Bound off macOS only (defaults.ts), so absent from a macOS `defaults`. */
const OFF_MAC_DEFAULT_KEYS: readonly string[] = [
  ...[1, 2, 3, 4, 5, 6].map((n) => sidebarTabKeySpec(n, false)),
  settingsKeySpec(false),
  'ctrl+shift+d',
  'ctrl+shift+g',
  'ctrl+shift+m',
  'ctrl+shift+x',
]

export type KeybindingProposalRefusal =
  | 'invalid-content'
  | 'unreadable-current'
  | 'removes-rules'
  | 'removal-rule'
  | 'invalid-key'
  | 'not-own-command'
  | 'key-in-use'
  | 'nothing-to-add'

export type KeybindingProposalReview =
  | { ok: true; additions: KeybindingRule[]; content: string }
  | { ok: false; reason: KeybindingProposalRefusal; detail?: string }

// The base key a shifted symbol is typed with (US layout): `cmd+shift+)` is
// the keystroke `cmd+shift+0`, so the two must compare equal. The symbol
// implies Shift.
const SHIFTED_SYMBOLS: Readonly<Record<string, string>> = {
  ')': '0', '!': '1', '@': '2', '#': '3', '$': '4', '%': '5', '^': '6', '&': '7', '*': '8', '(': '9',
  '_': '-', '+': '=', '{': '[', '}': ']', '|': '\\', ':': ';', '"': "'", '<': ',', '>': '.', '?': '/', '~': '`',
}

// Keys that type or edit, the hold-to-talk rule (renderer voice/holdToTalkKey.ts):
// with no ⌃, ⌥ or ⌘ they would swallow the user's typing, ⇧ or not.
const TYPING_NAMED = new Set(['space', 'enter', 'tab', 'backspace', 'delete', 'escape'])
// Keys that move the caret or scroll: bare, they belong to the terminal and
// the editor just as much.
const NAVIGATION_NAMED = new Set(['arrowup', 'arrowdown', 'arrowleft', 'arrowright', 'home', 'end', 'pageup', 'pagedown'])

/** One stroke as the physical key it is pressed with, or null when the base
 *  key is a character only a layout or Option produces (`alt+ω` is ⌥Z on a
 *  US Mac): the matcher's physical fallback (parseKey's eventKeyMatches)
 *  could then fire it on a key no spelling here names. */
function physicalStroke(key: ParsedKey): ParsedKey | null {
  const base = SHIFTED_SYMBOLS[key.key]
  if (base) return { ...key, key: base, shift: true }
  // Printable ASCII and the named keys parseKey already folded.
  if (key.key.length !== 1 || /^[\x20-\x7e]$/.test(key.key)) return key
  return null
}

/** Every platform reading of one stroke, in the canonical form of the
 *  resolver's own parser (aliases such as `esc` and modifier order folded,
 *  shifted symbols as their physical key): `mod` is ⌘ on macOS and Ctrl
 *  elsewhere, so it stands for both. Null when a reading has no physical key. */
function strokeForms(stroke: string): string[] | null {
  const parts = stroke.toLowerCase().split('+')
  const readings = parts.includes('mod')
    ? ['cmd', 'ctrl'].map((primary) => parts.map((part) => (part === 'mod' ? primary : part)).join('+'))
    : [parts.join('+')]
  const forms: string[] = []
  for (const reading of readings) {
    const physical = physicalStroke(parseKey(reading))
    if (!physical) return null
    forms.push(formatParsedKey(physical))
  }
  return [...new Set(forms)]
}

/** A stroke with no ⌃, ⌥ or ⌘ on a key that types or edits. */
function isTypingStroke(stroke: string): boolean {
  const key = parseKey(stroke)
  if (key.ctrl || key.alt || key.meta) return false
  const bare = formatParsedKey({ ...key, shift: false })
  return key.key.length === 1 || TYPING_NAMED.has(bare) || NAVIGATION_NAMED.has(bare)
}

/** A modifier pressed by itself, or fn: the hold-to-talk key's kind. It is
 *  the user's to choose; a package may not take one. */
function isLoneKeyStroke(stroke: string): boolean {
  const key = parseKey(stroke).key
  return isLoneModifierKey(key) || isFnKey(key)
}

/** The same spec with one ASCII symbol stroke's key replaced by each digit.
 *  On AZERTY and other layouts `cmd+&` is pressed on the 1 key, where the
 *  resolver's physical digit fallback also fires `cmd+1`: a symbol is taken
 *  when the same modifiers with any digit are. */
function digitStandIns(spec: string): string[] {
  const strokes = spec.trim().split(/\s+/)
  const out: string[] = []
  strokes.forEach((stroke, index) => {
    const parsed = parseKey(stroke)
    if (parsed.key.length !== 1 || !/^[!-/:-@[-`{-~]$/.test(parsed.key)) return
    for (let digit = 0; digit <= 9; digit += 1) {
      const swapped = formatParsedKey({ ...parsed, key: String(digit) })
      out.push(strokes.map((other, at) => (at === index ? swapped : other)).join(' '))
    }
  })
  return out
}

/** The first stroke and the whole spec, in every platform reading; null when
 *  a stroke has no physical key. */
function keyForms(spec: string): { first: string[]; whole: string[]; chord: boolean } | null {
  const strokes = spec.trim().split(/\s+/)
  const first = strokeForms(strokes[0])
  if (!first) return null
  if (strokes.length === 1) return { first, whole: first, chord: false }
  const second = strokeForms(strokes[1])
  if (!second) return null
  return { first, whole: first.flatMap((a) => second.map((b) => `${a} ${b}`)), chord: true }
}

class TakenKeys {
  private readonly whole = new Set<string>()
  private readonly singles = new Set<string>()
  private readonly chordHeads = new Set<string>()

  add(spec: string): void {
    const forms = keyForms(spec)
    // A rule of the user's on a layout character keeps its own spelling: a
    // proposal can never name such a key (takes() refuses it).
    if (!forms) {
      const raw = canonicalizeKeySpec(spec)
      this.whole.add(raw)
      return
    }
    for (const form of forms.whole) this.whole.add(form)
    for (const form of forms.first) (forms.chord ? this.chordHeads : this.singles).add(form)
  }

  /** Same key, or a single key that is the first stroke of a taken chord (it
   *  would fire before the chord could), or a chord whose first stroke is a
   *  taken single key (that key would fire before the chord began). */
  takes(spec: string): boolean {
    const forms = keyForms(spec)
    // No physical key to compare: it may well be a taken one.
    if (!forms) return true
    if (forms.whole.some((form) => this.whole.has(form))) return true
    if (!forms.chord) return forms.first.some((form) => this.chordHeads.has(form))
    return forms.first.some((form) => this.singles.has(form))
  }
}

function hostKeys(): TakenKeys {
  const taken = new TakenKeys()
  for (const rule of defaults) taken.add(rule.key)
  for (const key of OFF_MAC_DEFAULT_KEYS) taken.add(key)
  return taken
}

function sameRule(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}

export function reviewKeybindingProposal(input: {
  /** keybindings.json as it is now ('[]' when there is none). */
  current: string
  /** What the package sent to ui.writeKeybindings. */
  proposed: string
  /** The command ids the package's manifest declares. */
  ownCommands: readonly string[]
}): KeybindingProposalReview {
  let current: unknown
  try {
    current = JSON.parse(input.current)
  } catch {
    return { ok: false, reason: 'unreadable-current' }
  }
  // A file the user broke by hand is theirs to fix; writing it would lose it.
  if (!Array.isArray(current)) return { ok: false, reason: 'unreadable-current' }
  let proposed: unknown
  try {
    proposed = JSON.parse(input.proposed)
  } catch {
    return { ok: false, reason: 'invalid-content' }
  }
  if (!Array.isArray(proposed)) return { ok: false, reason: 'invalid-content' }

  // Every rule in the file must still be there, unchanged: the package may
  // only add. Matched one for one, so a duplicate cannot stand in for another.
  const unmatched = [...proposed]
  for (const rule of current) {
    const at = unmatched.findIndex((candidate) => sameRule(candidate, rule))
    if (at < 0) return { ok: false, reason: 'removes-rules' }
    unmatched.splice(at, 1)
  }
  if (unmatched.length === 0) return { ok: false, reason: 'nothing-to-add' }

  const own = new Set(input.ownCommands)
  const taken = hostKeys()
  for (const rule of current) {
    if (rule && typeof rule === 'object' && typeof (rule as { key?: unknown }).key === 'string') {
      const key = (rule as { key: string }).key
      if (validateKeySpec(key).ok) taken.add(key)
    }
  }
  const additions: KeybindingRule[] = []
  for (const item of unmatched) {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return { ok: false, reason: 'invalid-content' }
    const { key, command, when, ...rest } = item as Record<string, unknown>
    if (Object.keys(rest).length > 0) return { ok: false, reason: 'invalid-content' }
    if (typeof key !== 'string' || !validateKeySpec(key).ok) {
      return { ok: false, reason: 'invalid-key', detail: typeof key === 'string' ? key : undefined }
    }
    if (typeof command !== 'string' || !command) return { ok: false, reason: 'invalid-content' }
    if (command.startsWith('-')) return { ok: false, reason: 'removal-rule', detail: command }
    if (!own.has(command)) return { ok: false, reason: 'not-own-command', detail: command }
    if (when !== undefined && typeof when !== 'string') return { ok: false, reason: 'invalid-content' }
    // A typing key would swallow the user's input wherever the resolver
    // listens (capture phase, default prevented): never a package's to take.
    // Only the first stroke: a chord's second one (cmd+k x) is read only after
    // its prefix, so plain typing never reaches it.
    if (isTypingStroke(key.trim().split(/\s+/)[0])) return { ok: false, reason: 'key-in-use', detail: key }
    if (key.trim().split(/\s+/).some(isLoneKeyStroke)) return { ok: false, reason: 'key-in-use', detail: key }
    if (taken.takes(key) || digitStandIns(key).some((standIn) => taken.takes(standIn))) {
      return { ok: false, reason: 'key-in-use', detail: key }
    }
    // Two additions on one key would shadow each other.
    taken.add(key)
    additions.push({ key, command, ...(typeof when === 'string' && when ? { when } : {}) })
  }
  return {
    ok: true,
    additions,
    content: `${JSON.stringify([...current, ...additions], null, 2)}\n`,
  }
}
