import { reactive } from 'vue'
import { conversationRows, firstRows, newerCardMode, type NewerCardMode, type NewerCardState, type NewerSessions } from '../lib/newerConversations'

export interface ConversationPane {
  /** Its id now: opening a pane gives it a new one, and the old one still finds it. */
  id: string
  name: string
  workspacePath: string
  /** The conversation the pane is on. */
  sessionId: string
  /** False for a restore placeholder: no CLI runs behind it. */
  realized: boolean
  /** Its CLI ran and ended. */
  ended: boolean
  /** Picked by the user, waiting for the pane's restart. */
  chosenSessionId?: string
}

export interface NewerConversationsDeps {
  pane: (paneId: string) => ConversationPane | null
  paneIds: () => string[]
  /** What is known to be newer, by the session a pane is on. */
  newer: Map<string, NewerSessions>
  /** Null when the backend refused or did not answer. */
  send: <T>(type: string, payload: Record<string, unknown>) => Promise<T | null>
  setChosen: (paneId: string, sessionId: string | undefined) => void
  /** The pane's question is answered: drop its marks. `movedTo` is the
   *  conversation a pane that is not running is on from now on. */
  settle: (paneId: string, movedTo?: string) => void
  /** Whether restarting the pane now would interrupt nothing. */
  free: (paneId: string) => boolean
  /** Resolves undefined on success, else why not. Never forces the pane. */
  restart: (paneId: string, sessionId: string) => Promise<string | undefined>
  /** Opens a placeholder; true once its CLI runs. */
  open: (paneId: string) => Promise<boolean>
  /** The other pane on that conversation, or about to move to it; '' when this
   *  window has none. */
  holder: (sessionId: string, paneId: string) => string
  notify: (what: 'moved' | 'failed' | 'unavailable', paneName: string) => void
}

/** A switch that failed is tried again: every 5 s, six times, then the user is told. */
const RETRY_MS = 5000
const RETRIES = 6

/** The card a pane asks "which conversation?" on, and what its answer does. */
export function useNewerConversations(deps: NewerConversationsDeps) {
  const cards = reactive(new Map<string, NewerCardState>())
  const answering = new Set<string>()
  const restarting = new Set<string>()
  const retries = new Map<string, { left: number; at: number }>()

  async function readTexts(paneId: string, card: NewerCardState, sessionIds: string[]): Promise<void> {
    const pane = deps.pane(paneId)
    if (!pane) return
    await Promise.all(sessionIds.map(async (sessionId) => {
      const resp = await deps.send<{ text?: string }>('pane.session_last_text', {
        workspace_path: pane.workspacePath, pane_id: paneId, session_id: sessionId,
      })
      if (resp?.text) card.texts[sessionId] = resp.text
    }))
  }

  function show(paneId: string, entry: NewerSessions, mode: NewerCardMode): void {
    cards.set(paneId, { entry, mode, askedOn: deps.pane(paneId)?.sessionId ?? '', texts: {}, busy: false, error: '', heldBy: '' })
    // Read back: the reactive one is what the late answers must land on.
    const card = cards.get(paneId)!
    void readTexts(paneId, card, firstRows(entry).map((row) => row.session_id))
  }

  /** Every conversation the pane can switch to, those passed over before included. */
  async function openAll(paneId: string): Promise<void> {
    const pane = deps.pane(paneId)
    if (!pane) return
    const resp = await deps.send<{ current?: NewerSessions['current']; others?: NewerSessions['newer'] }>(
      'pane.other_sessions', { workspace_path: pane.workspacePath, pane_id: paneId })
    if (!deps.pane(paneId)) return
    if (!resp?.current) {
      deps.notify('unavailable', pane.name)
      return
    }
    const others = resp.others ?? []
    show(paneId, { pane_id: paneId, current: resp.current, newer: others }, others.length ? 'pick' : 'none')
  }

  /** The card for what is known to be newer; false when nothing is. */
  function offer(paneId: string): boolean {
    const pane = deps.pane(paneId)
    const entry = pane && deps.newer.get(pane.sessionId)
    if (!entry?.newer.length) return false
    show(paneId, entry, newerCardMode(entry.newer))
    return true
  }

  /** The pane's badge was clicked. */
  async function open(paneId: string): Promise<void> {
    if (!deps.pane(paneId)?.chosenSessionId && offer(paneId)) return
    await openAll(paneId)
  }

  /** True once the pane is on the picked conversation. `batch`: one of many, so
   *  a placeholder is not opened and the caller does the telling. */
  async function answer(paneId: string, sessionId: string, batch = false, card = cards.get(paneId)): Promise<boolean> {
    const pane = deps.pane(paneId)
    if (!card || !pane || answering.has(paneId)) return false
    const staying = sessionId === card.entry.current.session_id
    answering.add(paneId)
    card.busy = true
    card.error = ''
    // A pane waiting to move there holds it already; the backend cannot tell.
    const holder = staying ? '' : deps.holder(sessionId, paneId)
    type Answer = { ok?: boolean; reason?: string; restart_needed?: boolean }
    const resp: Answer | null = holder ? { ok: false, reason: 'held-elsewhere' } : await deps.send<Answer>('pane.choose_session', {
      workspace_path: pane.workspacePath,
      pane_id: paneId,
      session_id: sessionId,
      over: card.entry.newer.map((row) => row.session_id).filter((id) => id !== sessionId),
    })
    card.busy = false
    answering.delete(paneId)
    if (!resp?.ok) {
      card.heldBy = resp?.reason === 'held-elsewhere' ? holder || deps.holder(sessionId, paneId) : ''
      card.error = resp?.reason !== 'held-elsewhere' ? 'failed' : card.heldBy ? 'held-by' : 'held'
      // "Choose a different one" needs the others in sight.
      if (card.error !== 'failed' && card.mode === 'offer') card.mode = 'pick'
      if (resp?.reason === 'no-session' && !staying) {
        // Gone from disk: it leaves the list, and the badge with the last one.
        const newer = card.entry.newer.filter((row) => row.session_id !== sessionId)
        card.entry = { ...card.entry, newer }
        if (card.mode !== 'pick' || !newer.length) card.mode = newerCardMode(newer)
        if (!newer.length) deps.newer.delete(card.entry.current.session_id)
      }
      return false
    }
    cards.delete(paneId)
    deps.newer.delete(card.entry.current.session_id)
    // Read again: it may have been opened meanwhile, under a new id.
    const now = deps.pane(paneId)
    if (!now) return false
    cards.delete(now.id)
    retries.delete(now.id)
    // A pane whose CLI ended counts as not running for the backend, but it is
    // still a terminal here: it changes over by a restart, like a running one. So
    // does one not opened here whose CLI still runs, once it is opened.
    const restart = !staying && (now.realized || !!resp.restart_needed)
    deps.setChosen(now.id, restart ? sessionId : undefined)
    deps.settle(now.id, staying || restart ? undefined : sessionId)
    if (restart && !now.realized && !batch) await deps.open(now.id)
    if (restart) return restartWhenFree(deps.pane(now.id)?.id ?? now.id, batch) // opening gave it a new id
    // What restarts panes by itself passed over this one while the question stood.
    if (staying && now.ended) await deps.restart(now.id, sessionId)
    if (staying || batch) return !staying
    const opened = await deps.open(now.id)
    if (opened) deps.notify('moved', now.name)
    return opened
  }

  /** Answers a question a chat asked, showing no card. `chosen`: answered before;
   *  `more`: `newerId` is not the only newer one any more. `moved` only once the pane is
   *  on it, `waiting` only when it is tried again by itself, else `failed`: asked again. */
  async function answerFromChat(paneId: string, currentId: string, newerId: string, keep: boolean): Promise<'moved' | 'waiting' | 'kept' | 'chosen' | 'more' | 'held' | 'failed'> {
    const pane = deps.pane(paneId)
    const entry = deps.newer.get(currentId)
    // Picked, but it could not be opened then: pressing again opens it.
    const again = !keep && !!pane && !pane.realized && !answering.has(pane.id) && (pane.chosenSessionId || pane.sessionId) === newerId
    if (again) return !await deps.open(pane.id) ? 'failed' : deps.pane(pane.id)?.chosenSessionId ? 'waiting' : 'moved'
    if (!pane || !entry || pane.sessionId !== currentId || pane.chosenSessionId || answering.has(pane.id)) return 'chosen'
    if (newerCardMode(entry.newer) !== 'offer' || entry.newer[0].session_id !== newerId) return 'more'
    const card: NewerCardState = { entry, mode: 'offer', askedOn: currentId, texts: {}, busy: false, error: '', heldBy: '' }
    const moved = await answer(pane.id, keep ? currentId : newerId, false, card)
    if (card.error) return card.error === 'failed' ? 'failed' : 'held'
    if (keep) return 'kept'
    const now = deps.pane(pane.id)
    if (!moved && now?.realized && now.chosenSessionId) return 'waiting'
    // Opening it can be what put it there: `moved` is false then.
    return moved || (now?.realized && now.sessionId === newerId) ? 'moved' : 'failed'
  }

  /** Takes every pane with exactly one conversation to go on in there; returns how
   *  many are on it now. One at a time: an answer is what keeps the next pane off
   *  the same conversation. */
  async function takeAll(paneIds: string[]): Promise<number> {
    let moved = 0
    for (const paneId of paneIds) {
      const newer = deps.newer.get(deps.pane(paneId)?.sessionId ?? '')?.newer ?? []
      // Any other pane keeps what it shows: a list may be open in it.
      if (newerCardMode(newer) !== 'offer' || cards.get(paneId)?.busy || !offer(paneId)) continue
      if (await answer(paneId, newer[0].session_id, true)) moved++
    }
    return moved
  }

  async function restartWhenFree(paneId: string, batch = false): Promise<boolean> {
    const pane = deps.pane(paneId)
    const sessionId = pane?.chosenSessionId
    const retry = retries.get(paneId) ?? { left: RETRIES, at: 0 }
    if (!sessionId || restarting.has(paneId) || retry.left < 0 || Date.now() < retry.at || !deps.free(paneId)) return false
    restarting.add(paneId)
    try {
      // Looked at again: two CLIs on one conversation write the same file.
      const failure = deps.holder(sessionId, paneId) ? 'held' : await deps.restart(paneId, sessionId)
      if (failure === 'busy' || failure === 'locked') return false
      if (failure === undefined) {
        retries.delete(paneId)
        if (!batch) deps.notify('moved', pane.name)
        return true
      }
      // The choice stands, here as in the backend: any later restart goes there.
      retries.set(paneId, { left: retry.left - 1, at: Date.now() + RETRY_MS })
      if (retry.left === 0) deps.notify('failed', pane.name)
      return false
    } finally {
      restarting.delete(paneId)
    }
  }

  /** Once a second: restart what is free by now, drop cards that lost their pane. */
  function tick(): void {
    for (const [paneId, card] of cards) {
      const pane = deps.pane(paneId)
      if (!card.busy && (pane?.id !== paneId || pane.sessionId !== card.askedOn)) cards.delete(paneId)
    }
    for (const paneId of deps.paneIds()) void restartWhenFree(paneId)
  }

  return {
    cards,
    open,
    openAll,
    offer,
    takeAll,
    answerFromChat,
    choose: (paneId: string, sessionId: string) => answer(paneId, sessionId),
    keep: (paneId: string): void => {
      const card = cards.get(paneId)
      if (card) void answer(paneId, card.entry.current.session_id)
    },
    more: (paneId: string): void => {
      const card = cards.get(paneId)
      if (card) void readTexts(paneId, card, conversationRows(card.entry).map((row) => row.session_id).filter((id) => !(id in card.texts)))
    },
    /** Whether the user's pick for the pane is on its way: the pane can move before it is answered. */
    answering: (paneId: string): boolean => answering.has(paneId),
    close: (paneId: string): void => { cards.delete(paneId) },
    tick,
  }
}
