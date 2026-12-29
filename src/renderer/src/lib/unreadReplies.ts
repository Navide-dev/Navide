import { parseMessages, parseSpawns, type TurnMsgItem, type TurnSegment } from './agentMessaging'

/** How long after a turn's end a restart waits for its words to be read from the transcript. */
export const UNREAD_REPLY_WAIT_MS = 5_000

/** `to`: '' for a text that holds no message to another pane. */
type Message = { to: string; words: string; text: string }
/** `pane`: who `to` was when the turn ended, null when this window cannot say.
 *  `early`: written before the turn's last words. */
type Addressed = Message & { pane: string | null; early: boolean }
/** What is left to send of a turn: its last words, and the messages before them. */
export interface UnreadTurn { text: string; items: TurnMsgItem[] }
/** A message a restart did not send. `not-sent`: it is not sure to be for the same
 *  pane any more. `unconfirmed`: the transcript went on without showing it, so it
 *  cannot be told whether it was sent. */
export type KeptReply = { to: string; paneId: string | null; text: string; state: 'not-sent' | 'unconfirmed' }
/** `unknownSince`: a turn whose words nobody told, until the transcript brings one from after that.
 *  `over`: of a restart that is done, so the next one starts anew. `session`: the
 *  conversation that turn was in; what a copy of it says later does not tell of it. */
type Unsent = { kept: KeptReply[]; unknownSince: number | null; over?: boolean; session?: string }
/** `text` null: the hook did not say what the turn's last words were. */
type Unread = { text: string | null; items: TurnMsgItem[]; left: Addressed[]; since: number; endedAt: number; passed?: boolean }

/** A turn's messages one by one: the hook and the transcript may not carry the
 *  text around them alike. */
function messagesOf(text: string): Message[] {
  const found = parseMessages(text).map((m) => ({
    to: m.target, text: m.content, words: `---MSG-START--- to: ${m.target}${m.replyTo ? ` re: ${m.replyTo}` : ''}\n${m.content}\n---MSG-END---`,
  }))
  return found.length || !text.trim() ? found : [{ to: '', words: text.trim(), text: text.trim() }]
}

/** The panes a turn's last words ask for next to messages, each as a message to
 *  nobody: one message held back must not take them with it. */
function spawnsOf(text: string): Message[] {
  const messages = messagesOf(text)
  if (!messages.some((m) => m.to)) return []
  const inside = messages.flatMap((m) => parseSpawns(m.words).map((s) => JSON.stringify(s)))
  return parseSpawns(text).filter((s) => !inside.includes(JSON.stringify(s)))
    .map((s) => `---SPAWN-START---\nagent: ${s.agent}\nname: ${s.name}\ntask: ${s.task}\n---SPAWN-END---`)
    .filter((words) => !parseMessages(words).length)
    .map((words) => ({ to: '', words, text: words }))
}

const lastWordsOf = (text: string): Message[] => [...messagesOf(text), ...spawnsOf(text)]

/** A turn's messages, oldest first; one repeated in a later part of it counts once. */
function turnMessages(text: string, items: { text: string }[]): Array<Message & { early: boolean }> {
  const out: Array<Message & { early: boolean }> = []
  for (const part of [...items.map((i) => ({ early: true, messages: messagesOf(i.text) })), { early: false, messages: lastWordsOf(text) }]) {
    const before = new Set(out.map((m) => m.words))
    out.push(...part.messages.filter((m) => !before.has(m.words)).map((m) => ({ ...m, early: part.early })))
  }
  return out
}

/** `text` with only the messages in `kept`; as it was when that is all of them. */
const only = (text: string, kept: Message[], all = lastWordsOf(text)): string =>
  kept.length === all.length ? text : kept.map((m) => m.words).join('\n')

/** The turn with only the messages whose words are in `sent`. */
function onlySent(text: string, items: TurnMsgItem[], sent: Set<string>): UnreadTurn {
  const cut = (t: string, all: Message[]): string => only(t, all.filter((m) => sent.has(m.words)), all)
  return {
    text: cut(text, lastWordsOf(text)),
    items: items.map((i) => ({ ...i, text: cut(i.text, messagesOf(i.text)) })).filter((i) => i.text),
  }
}

/**
 * Turns a Stop hook ended whose words the transcript reader has yet to deliver.
 * Messages to other panes are taken from the transcript; a pane restarted in
 * between could lose them. Keyed by the pane's current id.
 *
 * `recipient` says which pane a name is now, null when unknown; given the id it
 * had, that same id while it is still that pane; '' for what no pane gets. Words
 * sent ahead of the transcript that cannot be told to go to the pane they were
 * written for are not sent: `unsent` says so instead. What the transcript brings,
 * however late, goes by name unless that is known to be another pane's by now.
 */
export function createUnreadReplies(recipient: (to: string, was?: string) => string | null = (to) => to) {
  const unread = new Map<string, Unread[]>()
  /** Messages given out or held back before the transcript brought them. `kept`:
   *  held back, so the transcript's still goes unless its name is another pane's now. */
  const settled = new Map<string, Array<{ words: string; at: number; early: boolean; kept?: KeptReply }>>()
  /** The last turn the transcript delivered: it can be ahead of the hook. */
  const last = new Map<string, { words: string[]; at: number }>()
  const unsent = new Map<string, Unsent>()
  /** When the turn of what `heldBack` kept began; 0: not known. */
  const heldSince = new WeakMap<KeptReply, number>()

  const keep = <T>(map: Map<string, T[]>, paneId: string, list: T[]): void => {
    if (list.length) map.set(paneId, list)
    else map.delete(paneId)
  }
  const drop = (list: string[], words: string): boolean => {
    const i = list.indexOf(words)
    if (i >= 0) list.splice(i, 1)
    return i >= 0
  }
  const addUnsent = (paneId: string, more: Unsent): void => {
    const was = unsent.get(paneId)
    const since = Math.max(was?.unknownSince ?? -1, more.unknownSince ?? -1)
    unsent.set(paneId, { kept: [...(was?.kept ?? []), ...more.kept], unknownSince: since < 0 ? null : since, over: more.over ?? was?.over, session: more.session ?? was?.session })
  }
  const keepBack = (paneId: string, messages: Addressed[], state: KeptReply['state'], over?: boolean): Map<Addressed, KeptReply> => {
    const kept = new Map<Addressed, KeptReply>(messages.filter((m) => m.pane !== '').map((m) => [m, { to: m.to, paneId: m.pane, text: m.text, state }]))
    if (kept.size) addUnsent(paneId, { unknownSince: null, kept: [...kept.values()], over })
    return kept
  }
  const clearKept = (paneId: string, reply: KeptReply): void => {
    const mark = unsent.get(paneId)
    if (!mark) return
    mark.kept = mark.kept.filter((k) => k !== reply)
    if (!mark.kept.length && mark.unknownSince === null) unsent.delete(paneId)
  }
  const stillThere = (m: Addressed): boolean => m.pane === '' || (m.pane !== null && recipient(m.to, m.pane) === m.pane)

  return {
    /** `since`: when the turn began. */
    note(paneId: string, text: string | null, since: number, endedAt: number, items: TurnMsgItem[] = []): void {
      const read = last.get(paneId)
      const seen = read && read.at > since ? [...read.words] : null
      if (text === null && seen) return
      const left = turnMessages(text ?? '', items).filter((m) => !drop(seen ?? [], m.words)).map((m) => ({ ...m, pane: m.to ? recipient(m.to) : '' }))
      if (text === null || left.length) unread.set(paneId, [...(unread.get(paneId) ?? []), { text, items, left, since, endedAt }])
    },
    /** The transcript (of `session`) delivered a turn, written `at`: what of it is still to be sent.
     *  `earlier`: its messages before the last words; those not fresh were dealt with. */
    readTurn(paneId: string, text: string, at: number, earlier: TurnSegment[] = [], session?: string): { text: string; earlier: TurnSegment[] } {
      const all = turnMessages(text, earlier)
      last.set(paneId, { words: all.map((m) => m.words), at })
      const known = new Set(earlier.filter((s) => !s.fresh).flatMap((s) => messagesOf(s.text).map((m) => m.words)))
      const messages = all.filter((m) => !known.has(m.words))
      const waiting = unread.get(paneId) ?? []
      for (const { words, early } of messages) {
        const by = waiting.find((e) => (!early || at > e.since) && e.left.some((m) => m.words === words))
        if (by) by.left.splice(by.left.findIndex((m) => m.words === words), 1)
      }
      // The transcript is read in order: past a turn's end, that turn was read,
      // and what it did not show of it is not sent on a guess.
      for (const e of waiting) e.passed ||= at > e.endedAt
      keep(unread, paneId, waiting.filter((e) => (e.text === null ? !(at > e.since) : e.left.length > 0)))
      const mark = unsent.get(paneId)
      const same = !session || !mark?.session || mark.session === session
      if (mark && same && mark.unknownSince !== null && at > mark.unknownSince) {
        if (mark.kept.length) mark.unknownSince = null
        else unsent.delete(paneId)
      }
      const given = [...(settled.get(paneId) ?? [])]
      const rest = messages.filter(({ words, early }) => {
        const same = given.findIndex((g) => g.words === words && g.early === early && at <= g.at)
        const i = same >= 0 ? same : given.findIndex((g) => g.words === words && at <= g.at)
        const kept = i < 0 ? undefined : given.splice(i, 1)[0].kept
        const goes = !!kept && (kept.paneId === null || recipient(kept.to, kept.paneId) === kept.paneId)
        if (kept && goes) clearKept(paneId, kept)
        return i < 0 || goes
      })
      keep(settled, paneId, given)
      const goes = new Set([...known, ...rest.map((m) => m.words)])
      const inEarly = new Set(all.filter((m) => m.early).map((m) => m.words))
      // The same message twice in the last words is two: each has its own answer in `rest`.
      const lastWords = lastWordsOf(text).filter((m) => inEarly.has(m.words) && goes.has(m.words))
      return {
        text: only(text, [...lastWords, ...rest.filter((m) => !m.early)]),
        earlier: earlier.map((s) => {
          const own = messagesOf(s.text)
          return s.fresh ? { ...s, text: only(s.text, own.filter((m) => goes.has(m.words)), own) } : s
        }),
      }
    },
    /** `readTurn` for a turn of one message. */
    read(paneId: string, text: string, at: number, session?: string): string {
      return this.readTurn(paneId, text, at, [], session).text
    },
    /** Until when a restart waits: panes restart one after another, so one whose
     *  turn ended a while ago is not waited for again. */
    waitsUntil: (paneId: string): number =>
      Math.max(0, ...(unread.get(paneId) ?? []).map((e) => e.passed ? 0 : e.endedAt + UNREAD_REPLY_WAIT_MS)),
    /** For a pane (on `session`) about to be restarted: the words still unread, for the caller to send now. */
    takeTurns(paneId: string, now: number, session?: string): UnreadTurn[] {
      const waiting = unread.get(paneId) ?? []
      unread.delete(paneId)
      // Not on a second try at the same restart: what the first kept back still is.
      if (unsent.get(paneId)?.over) unsent.delete(paneId)
      return waiting.flatMap(({ text, items, left, since, passed }) => {
        const sent = passed ? [] : left.filter(stillThere)
        if (text === null) addUnsent(paneId, { kept: [], unknownSince: since, session })
        const kept = keepBack(paneId, left.filter((m) => !sent.includes(m)), passed ? 'unconfirmed' : 'not-sent')
        const turn = onlySent(text ?? '', items, new Set(sent.map((m) => m.words)))
        // An earlier message that goes out as written is known by its time from then on.
        const whole = new Set(turn.items.filter((i) => items.some((w) => w.text === i.text && w.timestamp === i.timestamp))
          .flatMap((i) => messagesOf(i.text).map((m) => m.words)))
        keep(settled, paneId, [...(settled.get(paneId) ?? []), ...left.filter((m) => (m.to || sent.includes(m)) && (!m.early || !whole.has(m.words)))
          .map((m) => ({ words: m.words, at: now, early: m.early, kept: kept.get(m) }))])
        return text !== null && sent.length ? [turn] : []
      })
    },
    /** `takeTurns` for turns of one message. */
    take(paneId: string, now: number, session?: string): string[] {
      return this.takeTurns(paneId, now, session).map((t) => t.text)
    },
    /** A turn noted under `key` while nobody knew whose it was turned out to be
     *  this pane's: what of `text` can be sent. */
    claimTurn(key: string, paneId: string, text: string, items: TurnMsgItem[] = []): UnreadTurn {
      const noted = unread.get(key)?.flatMap((e) => e.left) ?? []
      unread.delete(key)
      const messages = turnMessages(text, items).map((m) => ({ ...m, pane: m.to ? noted.find((n) => n.words === m.words)?.pane ?? null : '' }))
      const sent = messages.filter(stillThere)
      keepBack(paneId, messages.filter((m) => !sent.includes(m)), 'not-sent', true)
      return onlySent(text, items, new Set(sent.map((m) => m.words)))
    },
    /** Words that cannot be told from old ones: not sent, and `unsent` says so, until
     *  the other half of that turn's end turns out to be sent after all. The same turn
     *  (begun `since`) can be brought more than once. `untold`: nobody told the chats
     *  and phones it was written to either, so those are kept too. */
    heldBack(key: string, paneId: string, text: string, items: TurnMsgItem[], now: number, since = 0, untold = false): void {
      unread.delete(key)
      const said = (unsent.get(paneId)?.kept ?? []).filter((k) => !since || heldSince.get(k) === since)
      const more = turnMessages(text, items).filter((m) => {
        const i = said.findIndex((k) => k.to === m.to && k.text === m.text)
        if (i >= 0) said.splice(i, 1)
        return m.to && i < 0
      })
      const paneOf = (to: string): string | null => {
        const pane = recipient(to)
        return pane === '' && to && untold ? null : pane
      }
      const kept = keepBack(paneId, more.map((m) => ({ ...m, pane: paneOf(m.to) })), 'unconfirmed', true)
      for (const reply of kept.values()) heldSince.set(reply, since)
      keep(settled, paneId, [...(settled.get(paneId) ?? []), ...[...kept].map(([m, reply]) => ({ words: m.words, at: now, early: m.early, kept: reply }))])
    },
    /** Its last restart left words that may not have reached another pane. */
    unsent: (paneId: string): Unsent | undefined => unsent.get(paneId),
    rekey(oldId: string, newId: string): void {
      if (oldId === newId) return
      keep(unread, newId, [...(unread.get(oldId) ?? []), ...(unread.get(newId) ?? [])])
      keep(settled, newId, [...(settled.get(oldId) ?? []), ...(settled.get(newId) ?? [])])
      const mark = unsent.get(oldId)
      if (mark) addUnsent(newId, { ...mark, over: true })
      this.delete(oldId)
    },
    delete(paneId: string): void {
      unread.delete(paneId)
      unsent.delete(paneId)
      last.delete(paneId)
      settled.delete(paneId)
    },
  }
}
