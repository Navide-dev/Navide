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
import type { KeybindingRule } from '../../../packages/plugin-ui/src/shared/keybindings/types'
import { defaults, settingsKeySpec, sidebarTabKeySpec } from '../../../packages/plugin-ui/src/shared/keybindings/defaults'
import { formatParsedKey, parseKey, validateKeySpec } from '../../../packages/plugin-ui/src/shared/keybindings/parseKey'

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

/** Every platform reading of one stroke, in the canonical form of the
 *  resolver's own parser (aliases such as `esc` and modifier order folded):
 *  `mod` is ⌘ on macOS and Ctrl elsewhere, so it stands for both. */
function strokeForms(stroke: string): string[] {
  const parts = stroke.toLowerCase().split('+')
  const readings = parts.includes('mod')
    ? ['cmd', 'ctrl'].map((primary) => parts.map((part) => (part === 'mod' ? primary : part)).join('+'))
    : [parts.join('+')]
  return [...new Set(readings.map((reading) => formatParsedKey(parseKey(reading))))]
}

/** The first stroke and the whole spec, in every platform reading. */
function keyForms(spec: string): { first: string[]; whole: string[]; chord: boolean } {
  const strokes = spec.trim().split(/\s+/)
  const first = strokeForms(strokes[0])
  if (strokes.length === 1) return { first, whole: first, chord: false }
  const second = strokeForms(strokes[1])
  return { first, whole: first.flatMap((a) => second.map((b) => `${a} ${b}`)), chord: true }
}

class TakenKeys {
  private readonly whole = new Set<string>()
  private readonly singles = new Set<string>()
  private readonly chordHeads = new Set<string>()

  add(spec: string): void {
    const forms = keyForms(spec)
    for (const form of forms.whole) this.whole.add(form)
    for (const form of forms.first) (forms.chord ? this.chordHeads : this.singles).add(form)
  }

  /** Same key, or a single key that is the first stroke of a taken chord (it
   *  would fire before the chord could), or a chord whose first stroke is a
   *  taken single key (that key would fire before the chord began). */
  takes(spec: string): boolean {
    const forms = keyForms(spec)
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
    if (taken.takes(key)) return { ok: false, reason: 'key-in-use', detail: key }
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
