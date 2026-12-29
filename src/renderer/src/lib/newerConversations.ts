/** One conversation, as the backend lists it (backend newer_sessions.py). */
export interface ConversationRow {
  session_id: string
  /** When its last message was said (ISO), '' when it has none. */
  last_at: string
}

export interface NewerRow extends ConversationRow {
  /** The pane's own conversation went on as well: neither has everything. */
  current_went_on?: boolean
}

/** What a pane's conversation went on in elsewhere. `newer` is latest first. */
export interface NewerSessions {
  pane_id: string
  current: ConversationRow
  newer: NewerRow[]
  /** A change of account takes the pane on to it by itself, once its CLI is stopped. */
  follows?: boolean
}

/**
 * How the card opens: `offer` one newer conversation, `several` to choose from,
 * `pick` straight away, or `none` when there is nothing to switch to.
 */
export type NewerCardMode = 'offer' | 'several' | 'pick' | 'none'

export interface NewerCardState {
  entry: NewerSessions
  mode: NewerCardMode
  /** The conversation the pane was on; the card goes once it is on another. */
  askedOn: string
  /** Last sentence by session id, read when the card opens; shown, never logged. */
  texts: Record<string, string>
  busy: boolean
  error: 'held' | 'held-by' | 'failed' | ''
  /** The pane that has the refused conversation open, for 'held-by'. */
  heldBy: string
}

export type ConversationBadge = 'chosen' | 'newer'

/** What a pane shows about its other conversations, and what its buttons do. */
export interface PaneConversation {
  badge: ConversationBadge | null
  card: NewerCardState | null
  /** The pane's CLI is running: a choice takes effect when it restarts. */
  running: boolean
  /** The "⋯" menu's way in: every conversation the pane can switch to. */
  switchTo: () => void
  choose: (sessionId: string) => void
  keep: () => void
  more: () => void
  close: () => void
}

/** Rows listed before "Load More". */
export const PICK_ROWS = 5

/** Every conversation of the card, latest first. */
export function conversationRows(entry: NewerSessions): ConversationRow[] {
  return [entry.current, ...entry.newer].sort((a, b) => (a.last_at < b.last_at ? 1 : a.last_at > b.last_at ? -1 : 0))
}

/** Those listed at first: the latest, the pane's own always among them. */
export function firstRows(entry: NewerSessions): ConversationRow[] {
  const first = conversationRows(entry).slice(0, PICK_ROWS)
  const own = entry.current.session_id
  return first.some((row) => row.session_id === own) ? first : [...first.slice(0, -1), entry.current]
}

/** Where both conversations went on, guessing which one to offer would hide the
 *  other's messages, so the user picks from the start. */
export function newerCardMode(newer: readonly NewerRow[]): NewerCardMode {
  if (newer.length === 0) return 'none'
  if (newer.some((row) => row.current_went_on)) return 'pick'
  return newer.length === 1 ? 'offer' : 'several'
}

/** "Today 12:33", "Yesterday 18:20", else the date and time; '' without one. */
export function conversationTime(iso: string, locale: string, now: Date = new Date()): string {
  const at = new Date(iso)
  if (!iso || Number.isNaN(at.getTime())) return ''
  const time = new Intl.DateTimeFormat(locale, { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(at)
  const midnight = (d: Date): number => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const daysAgo = Math.round((midnight(now) - midnight(at)) / 86_400_000)
  if (daysAgo === 0 || daysAgo === 1) {
    const day = new Intl.RelativeTimeFormat(locale, { numeric: 'auto' }).format(-daysAgo, 'day')
    return `${day.charAt(0).toLocaleUpperCase(locale)}${day.slice(1)} ${time}`
  }
  const date = new Intl.DateTimeFormat(locale, {
    month: 'numeric',
    day: 'numeric',
    ...(at.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
  }).format(at)
  return `${date} ${time}`
}
