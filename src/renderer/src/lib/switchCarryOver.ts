import { shallowReactive } from 'vue'
import { FOLLOW_SWITCH_AGENT } from './accountFollowSwitch'
import { boxHoldsSubmitted, composerOwner, isDraftLength } from './claudeComposer'

/**
 * What an account switch takes along when it restarts a pane that still holds
 * something: the text typed and not sent, the question it was asked, the
 * background work and the turn that end with the old process. The conversation
 * itself comes back by the CLI's own resume; this is the rest.
 *
 * Renderer memory only: the text may be anything the person typed, so it is
 * never written to a file, a log or a server.
 */
export interface SwitchCarry {
  draft: CarriedDraft | null
  /** Parked on a question or a permission prompt, which ends unanswered. */
  question: boolean
  /** Ids of the background tasks that end with the process. */
  background: string[]
  inTurn: boolean
}

export interface CarriedDraft {
  text: string
  /** Known to be what the box held: it goes back into the box. Otherwise it is
   *  only kept for the person to look at. */
  exact: boolean
}

/** A box's stand-in for what it does not show: a collapsed paste, an image. */
const PLACEHOLDER = /\[(?:pasted?\s*text|image)\b[^\]]*\]/gi
const squash = (text: string): string => text.replace(/\s+/g, '')
const IMAGE_TYPES = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'heic', 'tif', 'tiff']

/** What the tracked text must have where the box shows `placeholder`: a paste
 *  the line breaks it says, an image the path of an image file. Null when the
 *  placeholder says too little to tell. */
function standsFor(placeholder: string): string | null {
  const breaks = /\+(\d+) lines?\b/i.exec(placeholder)?.[1]
  if (breaks) return `[^\\r\\n]*(?:(?:\\r\\n|\\r|\\n)[^\\r\\n]*){${breaks}}`
  if (!/^\[image/i.test(placeholder)) return null
  const types = [...IMAGE_TYPES, ...IMAGE_TYPES.map((type) => type.toUpperCase())].join('|')
  return `['"]?(?:file://|~?/|[A-Za-z]:\\\\)[^\\r\\n]*\\.(?:${types})['"]?`
}

/** Whether the box holds something of the user's that no longer reads as the
 *  line they typed: words around a collapsed paste, an image, a line edited in
 *  the middle, or their last prompt (`lastSubmitted`) put back by an interrupt.
 *  `draft` is what the terminal tracked, '' when nothing. */
export function boxHoldsUnsent(box: string | null, draft: string, navideTypedLast: boolean, lastSubmitted = ''): boolean {
  if (!box?.trim() || composerOwner(box, { draft, navideTypedLast }) === 'navide') return false
  return isDraftLength(draft) || box.split(PLACEHOLDER).length > 1 || boxHoldsSubmitted(box, lastSubmitted)
}

/** The unsent text to take along. `box` is the CLI's input line as its screen
 *  shows it (null: no reader), `typed` what the terminal tracked. A box cannot
 *  tell a typed line break from a wrap, and the tracker does not see the CLI
 *  editing its own line: only where the two agree is the tracked text what is
 *  in the box, or `lastSubmitted`, which an interrupt puts back.
 *  'unreadable' = part of it is nowhere to be had. */
export function readCarriedDraft(agentKey: string, box: string | null, typed: string, lastSubmitted = ''): CarriedDraft | 'none' | 'unreadable' {
  if (box === null) return typed.trim() ? { text: typed, exact: false } : 'unreadable'
  if (!box.trim()) return 'none'
  const [shown, tracked] = [squash(box), squash(typed)]
  if (shown === tracked) return { text: typed, exact: true }
  if (!tracked && boxHoldsSubmitted(box, lastSubmitted)) return { text: lastSubmitted, exact: true }
  const parts = box.split(PLACEHOLDER)
  if (parts.length > 1) {
    const stands = (box.match(PLACEHOLDER) ?? []).map(standsFor)
    if (stands.includes(null)) return 'unreadable'
    // Around them the words as shown, whatever the line breaks and wraps.
    const words = parts.map((part) => [...squash(part)].map((ch) => ch.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s*'))
    const pattern = words.map((word, i) => `\\s*${word}\\s*${stands[i] ?? ''}`).join('')
    return new RegExp(`^${pattern}$`).test(typed) ? { text: typed, exact: true } : 'unreadable'
  }
  // A box cut off at the screen's edge, or a line the person shortened.
  if (tracked.includes(shown)) return { text: typed, exact: false }
  // With nothing tracked, what the box shows may be the CLI's own suggestion.
  return { text: box, exact: agentKey === FOLLOW_SWITCH_AGENT && !!tracked }
}

/** The unsent text of a CLI that several panes show: what each reads of its box
 *  (readCarriedDraft), and what was typed in each. A pane knows only what was
 *  typed in it. Where neither one of them nor the box has it all, everything
 *  is kept to look at. */
export function draftOfPanes(reads: ReadonlyArray<CarriedDraft | 'none' | 'unreadable'>, typed: readonly string[]): CarriedDraft | 'none' | 'unreadable' {
  const drafts = reads.filter((read): read is CarriedDraft => typeof read === 'object')
  const parts = typed.filter((text) => text.trim())
  const exact = drafts.filter((draft) => draft.exact && (parts.length < 2 || parts.includes(draft.text)))
  // The stand-in of a paste says only how many lines it has: one sent long ago can fit it too.
  if (new Set(exact.map((draft) => draft.text)).size > 1) {
    return { text: [...new Set([...parts, ...exact.map((draft) => draft.text)])].join('\n'), exact: false }
  }
  const whole = exact[0] ?? drafts.find((draft) => parts.every((part) => squash(draft.text).includes(squash(part))))
  if (whole) return whole
  if (!drafts.length) return reads.find((read) => read === 'unreadable') ?? 'none'
  if (parts.length < 2) return drafts[0]
  return { text: [...new Set([...parts, drafts[0].text])].join('\n'), exact: false }
}

/** `carry` with what the pane was still to be told of an earlier restart. */
export function withOwedCarry(carry: SwitchCarry, owed: SwitchCarry | undefined): SwitchCarry {
  if (!owed) return carry
  return {
    ...carry,
    question: carry.question || owed.question,
    background: [...new Set([...owed.background, ...carry.background])],
    inTurn: carry.inTurn || owed.inTurn,
  }
}

/** What the restarted CLI is told, or null when nothing was cut off. `limit`
 *  is the text of a pane the usage limit had stopped, which says so itself; a
 *  null `account` is a pane reopened on the one it had. */
export function switchCarryText(
  account: string | null,
  carry: SwitchCarry,
  t: (key: string, params?: Record<string, unknown>) => string,
  limit?: string,
): string | null {
  const lines = [
    carry.question && t('cli-account.carry-question'),
    carry.background.length > 0 && t('cli-account.carry-background', { tasks: carry.background.join(', ') }),
    carry.inTurn && !limit && t('cli-account.carry-turn'),
  ].filter(Boolean)
  if (!lines.length) return limit ?? null
  return [limit ?? `[Navide] ${account === null ? t('cli-account.carry-rebuilt') : t('cli-account.carry-switched', { account })}`, ...lines].join('\n')
}

/** What the CLI of a pane rebuilt on request is told of the background work
 *  that ended with the old one. */
export function rebuiltPaneText(background: string[], t: (key: string, params?: Record<string, unknown>) => string): string {
  return `[Navide] ${t('cli-account.carry-rebuilt')}\n${t('cli-account.carry-background', { tasks: background.join(', ') })}`
}

/** How long a draft waits for its pane to take it back. */
export const CARRIED_DRAFT_TIMEOUT_MS = 3 * 60_000

/** Drafts on their way back into an input box, by the pane's current id. */
export function createCarriedDrafts() {
  const pending = shallowReactive(new Map<string, { text: string; since: number }>())
  const taken = shallowReactive(new Set<string>())
  return {
    arm: (paneId: string, text: string, now: number): void => { pending.set(paneId, { text, since: now }) },
    /** Restarted again before it was back: the next process gets it. */
    rekey(oldId: string, newId: string, now: number): void {
      const entry = pending.get(oldId)
      if (!entry || oldId === newId) return
      pending.delete(oldId)
      pending.set(newId, { ...entry, since: now })
    },
    /** The same text goes back into another pane instead of these. */
    handOver(text: string, from: (paneId: string) => boolean): void {
      for (const [paneId, entry] of [...pending]) if (entry.text === text && from(paneId)) pending.delete(paneId)
    },
    size: () => pending.size,
    /** Taken out of the box of a pane about to be restarted, and not armed yet. */
    take: (paneId: string): void => { taken.add(paneId) },
    letGo: (paneId: string): void => { taken.delete(paneId) },
    /** Whether text of the pane is on its way back into the box. */
    has: (paneId: string) => pending.has(paneId) || taken.has(paneId),
    tick(now: number, deps: {
      /** The person has typed in the pane since: theirs is not added to. */
      typedIn: (paneId: string) => boolean
      ready: (paneId: string) => boolean
      put: (paneId: string, text: string) => boolean
      /** It could not go back into the box: keep it where they can get it. */
      keep: (paneId: string, text: string) => void
    }): void {
      for (const [paneId, { text, since }] of [...pending]) {
        const typed = deps.typedIn(paneId)
        if (!typed && deps.ready(paneId) && deps.put(paneId, text)) pending.delete(paneId)
        else if (typed || now - since >= CARRIED_DRAFT_TIMEOUT_MS) {
          pending.delete(paneId)
          deps.keep(paneId, text)
        }
      }
    },
  }
}
