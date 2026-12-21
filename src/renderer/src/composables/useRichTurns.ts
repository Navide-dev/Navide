/**
 * Per-pane recent turns for the rich output view. One instance per window,
 * made in App.vue and provided under `richTurnsKey`; it listens to
 * `agent.activity` from the start so a pane switched to the rich view later
 * still shows the turns since the window opened, and reads what came before
 * back from the CLI's own log (`rich.history`) when the view asks.
 */
import { reactive, shallowReactive, shallowRef, type InjectionKey, type ShallowRef } from 'vue'
import type { useBackend } from './useBackend'
import {
  applyActivity,
  mergeHistory,
  RICH_PANE_MAX_CHARS,
  RICH_TURNS_MAX,
  turnSize,
  type ActivityLike,
  canLoadFullReply,
  type HistoryTurn,
  type RichTurn,
} from '../lib/richTurns'

type Backend = Pick<ReturnType<typeof useBackend>, 'on'> & Partial<Pick<ReturnType<typeof useBackend>, 'send'>>

/** Turns asked for per `rich.history` page. */
export const RICH_HISTORY_PAGE = 50

export interface RichHistoryState {
  /** idle: never asked; loading: the first read is out; ready / error: the
   *  last read's outcome (a later reload keeps showing the turns it has). */
  status: 'idle' | 'loading' | 'ready' | 'error'
  /** The backend's error code when status is error (no-session, …). */
  error: string
  /** A read is out (first, reload or earlier page). */
  busy: boolean
}

/** A cut reply's full text, read on request ("show full reply"). */
export interface RichFullReplyState {
  status: 'loading' | 'ready' | 'error'
  /** The whole reply once status is ready. */
  text: string
  /** The backend's error code when status is error (turn-missing, …). */
  error: string
}

/** Full replies held at once: they sit outside the per-pane budget, so only
 *  the few last opened are kept; an older one shows cut again. */
export const RICH_FULL_REPLIES_KEPT = 2

interface FullReply {
  ok?: boolean
  error?: string
  /** The segment from the offset asked for. */
  reply?: string
  /** The reply's whole length. */
  total?: number
}

interface HistoryReply {
  ok?: boolean
  error?: string
  start?: number
  /** Whether the log holds turns before this page. */
  has_older?: boolean
  turns?: HistoryTurn[]
}

export interface RichTurnsOptions {
  /** Whether a pane's turns may be kept: false for a pane this window does
   *  not hold and for a sign-in pane, whose replies can quote its sign-in. */
  accepts: (paneId: string) => boolean
  /** The pane's workspace when its turns come from Navide's own record
   *  (`rich.record`, a CLI without a readable log), null when its CLI's log
   *  has them. */
  recordedIn?: (paneId: string) => string | null
  /** Told when the window lets go of a pane (forget). */
  onForget?: (paneId: string) => void
}

export function createRichTurns(backend: Backend, opts: RichTurnsOptions) {
  // Reactive by key, so a view reading a pane with no entry yet (or one just
  // forgotten) picks up the entry its next turn creates.
  const byPane = shallowReactive(new Map<string, ShallowRef<RichTurn[]>>())
  const none: Readonly<ShallowRef<RichTurn[]>> = shallowRef<RichTurn[]>([])
  const history = shallowReactive(new Map<string, RichHistoryState>())
  const idle: Readonly<RichHistoryState> = { status: 'idle', error: '', busy: false }
  // Turns a pane may hold, and their characters: both grow by each earlier
  // page read back, so a page asked for is never dropped to make room.
  const maxTurns = new Map<string, number>()
  const maxChars = new Map<string, number>()
  // Bumped by forget, so a read that lands after it is dropped.
  const generation = new Map<string, number>()
  // Whether the log holds turns before the oldest one read back, as the read
  // that brought that turn said. A log read from its end indexes turns by
  // byte offset, so the oldest index being above 0 does not mean more.
  const olderLeft = shallowReactive(new Map<string, boolean>())

  function stateFor(paneId: string): RichHistoryState {
    let st = history.get(paneId)
    if (!st) {
      st = reactive<RichHistoryState>({ status: 'idle', error: '', busy: false })
      history.set(paneId, st)
    }
    return st
  }

  function refFor(paneId: string): ShallowRef<RichTurn[]> {
    let r = byPane.get(paneId)
    if (!r) {
      r = shallowRef<RichTurn[]>([])
      byPane.set(paneId, r)
    }
    return r
  }

  /** Where a pane's turns are read back from: its CLI's log, or Navide's own
   *  record of them. */
  function source(paneId: string): Record<string, unknown> {
    const ws = opts.recordedIn?.(paneId) ?? null
    return ws === null ? {} : { record: true, workspace_path: ws }
  }

  backend.on('agent.activity', (raw) => onActivity(raw))
  // A recorded pane's turns, shaped like a reader's activity.
  backend.on('rich.record', (raw) => onActivity(raw))

  function onActivity(raw: unknown): void {
    const ev = raw as ActivityLike | null
    const paneId = typeof ev?.pane_id === 'string' ? ev.pane_id : ''
    // Steps (tool calls, their output, mid-turn words) carry entries, not text.
    const hasText = typeof ev?.text === 'string' && !!ev.text
    const hasEntries = Array.isArray(ev?.entries) && ev.entries.length > 0
    if (!paneId || !(hasText || hasEntries) || !opts.accepts(paneId)) return
    const r = refFor(paneId)
    // A new array per change: a view reads it through a computed, which only
    // notifies when the value it returns is a different one.
    const next = r.value.slice()
    if (applyActivity(next, ev as ActivityLike, maxTurns.get(paneId) ?? RICH_TURNS_MAX, maxChars.get(paneId) ?? RICH_PANE_MAX_CHARS)) {
      r.value = next
    }
    // The read went out before the pane's session was known (a pane restored
    // with --resume is tracked only once its terminal.create lands): the log
    // is readable now that it reports activity.
    const st = history.get(paneId)
    if (st?.status === 'error' && st.error === 'no-session' && !st.busy) void read(paneId, 'newest')
  }

  /** Read a page of the pane's turns back from its CLI's log and merge it
   *  in: the newest page, or the page before the oldest turn read so far.
   *  The turns already shown stay up while it runs. */
  async function read(paneId: string, mode: 'newest' | 'older'): Promise<void> {
    if (!backend.send || !opts.accepts(paneId)) return
    const st = stateFor(paneId)
    if (st.busy) return
    const before = mode === 'older' ? firstSeq(paneId) : undefined
    if (mode === 'older' && (!before || olderLeft.get(paneId) === false)) return
    const gen = generation.get(paneId) ?? 0
    st.busy = true
    if (st.status === 'idle') st.status = 'loading'
    try {
      const resp = await backend.send<HistoryReply>('rich.history', {
        pane_id: paneId,
        ...source(paneId),
        limit: RICH_HISTORY_PAGE,
        ...(before !== undefined ? { before } : {}),
      })
      if ((generation.get(paneId) ?? 0) !== gen) return
      const body = resp.payload
      if (!resp.ok || !body || body.ok === false || !Array.isArray(body.turns)) {
        st.status = 'error'
        st.error = body?.error || resp.error?.code || 'scan-failed'
        return
      }
      let cap = maxTurns.get(paneId) ?? RICH_TURNS_MAX
      let chars = maxChars.get(paneId) ?? RICH_PANE_MAX_CHARS
      if (mode === 'older') {
        cap += body.turns.length
        chars += body.turns.reduce((n, h) => n + turnSize(h), 0)
        maxTurns.set(paneId, cap)
        maxChars.set(paneId, chars)
      }
      const r = refFor(paneId)
      const pageFirst = body.turns[0]?.index
      const earlier = r.value.some((t) => t.seq !== undefined && (pageFirst === undefined || t.seq < pageFirst))
      if (typeof body.has_older === 'boolean' && (mode === 'older' || !earlier)) olderLeft.set(paneId, body.has_older)
      r.value = mergeHistory(r.value, body.turns, mode, cap, chars)
      st.status = 'ready'
      st.error = ''
    } catch {
      if ((generation.get(paneId) ?? 0) !== gen) return
      st.status = 'error'
      st.error = 'scan-failed'
    } finally {
      if ((generation.get(paneId) ?? 0) === gen) st.busy = false
    }
  }

  // Thumbnails by path, as data URLs ('' once a read failed), so a re-render
  // or another turn showing the same image never reads it again.
  const IMAGE_CACHE_MAX = 100
  const images = new Map<string, Promise<string>>()
  function imageUrl(path: string): Promise<string> {
    let hit = images.get(path)
    if (!hit) {
      hit = backend.send
        ? backend
            .send<{ ok?: boolean; data_url?: string }>('rich.image', { path })
            .then((resp) => (resp.ok && resp.payload?.ok && resp.payload.data_url) || '')
            .catch(() => '')
        : Promise.resolve('')
      while (images.size >= IMAGE_CACHE_MAX) images.delete(images.keys().next().value as string)
      images.set(path, hit)
    }
    return hit
  }

  // Full replies by turn id (ids are unique across panes), oldest first.
  const fullReplies = shallowReactive(new Map<number, RichFullReplyState & { paneId: string }>())

  /** Read one turn's reply (or, with `toolId`, that call's output) whole
   *  from the CLI's log (`rich.history` full) into `st`, held in `held` under
   *  `key`; the oldest ready ones beyond RICH_FULL_REPLIES_KEPT are let go. */
  async function readWhole<K>(
    paneId: string,
    turn: RichTurn,
    toolId: string,
    held: Map<K, RichFullReplyState & { paneId: string }>,
    key: K
  ): Promise<void> {
    const gen = generation.get(paneId) ?? 0
    const st = reactive<RichFullReplyState & { paneId: string }>({ status: 'loading', text: '', error: '', paneId })
    held.delete(key)
    held.set(key, st)
    const stale = () => (generation.get(paneId) ?? 0) !== gen || held.get(key) !== st
    try {
      // In segments: a reply of megabytes never travels in one answer.
      let text = ''
      for (;;) {
        const resp = await backend.send!<FullReply>('rich.history', {
          pane_id: paneId,
          ...source(paneId),
          full: true,
          offset: text.length,
          ...(turn.seq !== undefined ? { index: turn.seq } : {}),
          ...(turn.startedAt ? { started_at: turn.startedAt } : {}),
          prompt: turn.prompt,
          ...(toolId ? { tool_id: toolId } : {}),
        })
        if (stale()) return
        const body = resp.payload
        if (!resp.ok || !body || body.ok === false || typeof body.reply !== 'string') {
          st.status = 'error'
          st.error = body?.error || resp.error?.code || 'scan-failed'
          return
        }
        text += body.reply
        const total = typeof body.total === 'number' ? body.total : text.length
        if (!body.reply || text.length >= total) break
      }
      st.text = text
      st.status = 'ready'
      const ready = [...held].filter(([, v]) => v.status === 'ready')
      for (const [id] of ready.slice(0, Math.max(0, ready.length - RICH_FULL_REPLIES_KEPT))) held.delete(id)
    } catch {
      if (stale()) return
      st.status = 'error'
      st.error = 'scan-failed'
    }
  }

  /** Read one cut reply whole from the CLI's log (`rich.history` full). */
  async function loadFull(paneId: string, turn: RichTurn): Promise<void> {
    if (!backend.send || !opts.accepts(paneId) || !canLoadFullReply(turn)) return
    const held = fullReplies.get(turn.id)
    if (held && held.status !== 'error') return
    await readWhole(paneId, turn, '', fullReplies, turn.id)
  }

  // Full outputs of cut tool results, by `turn id:tool id`, oldest first.
  const fullOutputs = shallowReactive(new Map<string, RichFullReplyState & { paneId: string }>())

  /** Read one cut tool output whole from the CLI's log ("show full output"). */
  async function loadOutput(paneId: string, turn: RichTurn, toolId: string): Promise<void> {
    if (!backend.send || !opts.accepts(paneId) || !toolId) return
    if (turn.seq === undefined && !(turn.startedAt && turn.prompt)) return
    const key = `${turn.id}:${toolId}`
    const held = fullOutputs.get(key)
    if (held && held.status !== 'error') return
    await readWhole(paneId, turn, toolId, fullOutputs, key)
  }

  /** Log index of the oldest turn read back, undefined when none was. */
  function firstSeq(paneId: string): number | undefined {
    return byPane.get(paneId)?.value.find((t) => t.seq !== undefined)?.seq
  }

  return {
    turnsFor: (paneId: string): readonly RichTurn[] => (byPane.get(paneId) ?? none).value,
    historyFor: (paneId: string): Readonly<RichHistoryState> => history.get(paneId) ?? idle,
    /** Whether the log holds turns before the oldest one shown. */
    hasOlder: (paneId: string): boolean => {
      const first = firstSeq(paneId)
      return first !== undefined && (olderLeft.get(paneId) ?? first > 0)
    },
    /** An attached image's thumbnail as a data URL, '' when it cannot be read
     *  (read on this machine by the backend; it never leaves it). */
    imageUrl,
    /** Read the newest turns back from the log (the view opening, ↻). */
    load: (paneId: string): Promise<void> => read(paneId, 'newest'),
    /** Read the page before the oldest turn shown (scrolled to the top). */
    loadOlder: (paneId: string): Promise<void> => read(paneId, 'older'),
    /** A cut reply's full text as read on request, null when never asked
     *  (or let go to keep only the last few). */
    fullReplyFor: (turnId: number): Readonly<RichFullReplyState> | null => fullReplies.get(turnId) ?? null,
    /** Read a cut reply whole ("show full reply"). */
    loadFull,
    /** A cut tool output read whole on request, null when never asked. */
    fullOutputFor: (turnId: number, toolId: string): Readonly<RichFullReplyState> | null =>
      fullOutputs.get(`${turnId}:${toolId}`) ?? null,
    /** Read a cut tool output whole ("show full output"). */
    loadOutput,
    /** Drop a pane's turns when the window lets go of it (close, rebuild,
     *  reclaim, detach). */
    forget: (paneId: string): void => {
      for (const [id, v] of [...fullReplies]) if (v.paneId === paneId) fullReplies.delete(id)
      for (const [id, v] of [...fullOutputs]) if (v.paneId === paneId) fullOutputs.delete(id)
      byPane.delete(paneId)
      history.delete(paneId)
      maxTurns.delete(paneId)
      maxChars.delete(paneId)
      olderLeft.delete(paneId)
      generation.set(paneId, (generation.get(paneId) ?? 0) + 1)
      opts.onForget?.(paneId)
    },
  }
}

export type RichTurns = ReturnType<typeof createRichTurns>

export const richTurnsKey: InjectionKey<RichTurns> = Symbol('richTurns')
