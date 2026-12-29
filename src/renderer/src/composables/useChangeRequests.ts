import { computed, reactive, watch, type Ref } from 'vue'
import { i18n, useNotify } from '@navide/plugin-ui/foundation'
import type { useBackend } from './useBackend'

/**
 * Changes an agent asked to make that wait for the user (the backend's change
 * gate). Every request the backend announces is shown, whatever its kind, in
 * the status-bar bell, and a new one says so in a toast; nothing is drawn on
 * the asking pane. The one exception is a pane whose CLI has not started
 * (ON_PANE_KINDS): there is no terminal to cover, so its card waits on the pane
 * while this window shows it, without a toast or the bell. With the status bar hidden there is no bell: the toast then
 * stays until the request ends, and comes back if the user closes it. A request leaves when it is decided anywhere (this window,
 * another window, a chat button) or when it expires; expiry is not announced,
 * so each request is dropped here at its own `expires_at`.
 */

export const CHANGE_REQUEST_EVENT = 'change_gate.request.changed'
/** A change carried out on the user's instruction (backend change_gate.flush_summary). */
export const CHANGE_EXECUTED_EVENT = 'change_gate.executed'
/** How long the notice that a change was carried out stays on screen. */
export const EXECUTED_NOTICE_MS = 8_000
/** The same with an Undo button on it: as long as a changed setting's. */
export const UNDO_NOTICE_MS = 15_000

/** The executed summary as a window receives it (backend change_gate_ws.with_text). */
export interface ChangeExecuted {
  kind?: string
  pane_id?: string
  /** The chat summary's own words, by UI locale ("en" for a backend from before every locale). */
  text?: Record<string, string | undefined>
  /** `undo`: the record to take this item back by (change_log.undo). */
  items?: Array<{ undo?: string }>
}

/** The card in the chat card's own words (backend change_gate_text.window_card). */
export interface ChangeCardItem {
  id: string
  lines: string[]
  /** The sub-line this item sits under when a card holds two ways (pin and unpin). */
  group?: string
}
export interface ChangeCard {
  /** Lines above the title (a card that takes another's place says so). */
  lead?: string[]
  title: string
  lines: string[]
  items: ChangeCardItem[]
  /** Lines after the items (a note the chat card ends with). */
  notes?: string[]
  /** What going ahead risks, said once in the card's language; null for none. */
  warning?: ChangeCardWarning | null
  /** The two buttons in the card's own words, counted for every item. */
  approve_label?: string
  reject_label?: string
  /** The go-ahead's words with a literal {n} for the ticked count; null when they have no count. */
  approve_label_template?: string | null
  /** Deletes or overwrites what can't be brought back. */
  destructive?: boolean
  /** Who asked, in the card's language, the name already made safe to show. */
  requested_by?: string
  /** Where the change goes (a URL, path or service), shown in the grey box. */
  destination?: string | null
}
export interface ChangeCardWarning {
  tone: 'danger' | 'warn' | 'info'
  text: string
}

export interface ChangeRequest {
  request_id: string
  kind: string
  summary?: string
  requester?: { kind?: string; pane_id?: string; pane_name?: string; workspace?: string }
  items?: {
    id: string
    label?: string
    checked?: boolean
    /** The plan document an item is about (a share publish): "Open document". */
    detail?: { open_document?: { workspace_path: string; rel_path: string } }
  }[]
  status: string
  /** How each chosen item went, once the change ran. */
  result?: { ok?: boolean; error_code?: string }[] | null
  created_at: number
  expires_at: number
  /** The card by UI locale ("en" for a backend from before every locale). */
  card?: Record<string, ChangeCard | undefined>
}

export type ChangeRequestError = '' | 'failed' | 'send'

/** Error codes a change can fail with that the user can do something about:
 *  the locale key under change-card that says so (the chat card says the same). */
export const CHANGE_FAILURE_REASONS: Readonly<Record<string, string>> = {
  PLUGIN_UPDATE_REQUIRED: 'reason-plugin-update-required',
  PLUGIN_TOOL_UNAVAILABLE: 'reason-plugin-tool-unavailable',
}

/** The first item of a carried-out request that did not go through, if any. */
function failedResult(request: ChangeRequest): { ok?: boolean; error_code?: string } | undefined {
  return (request.result ?? []).find((r) => r && typeof r === 'object' && r.ok !== true)
}

function knownReason(code: unknown): string {
  return typeof code === 'string' && code in CHANGE_FAILURE_REASONS ? code : ''
}

export interface ChangeRequestEntry {
  request: ChangeRequest
  /** Ticked item ids. */
  selected: string[]
  expanded: boolean
  busy: boolean
  error: ChangeRequestError
  /** Why it failed, when that is one of CHANGE_FAILURE_REASONS. */
  reason?: string
}

/** What a card can ask of the list (callbacks, so a pane can pass them through). */
export interface ChangeRequestActions {
  toggleItem(requestId: string, itemId: string): void
  toggleList(requestId: string): void
  decide(requestId: string, approve: boolean): Promise<void>
  /** Goes to the pane that asked. */
  showPane(paneId: string): void
  /** The pane in this window to go to for the request: the one that asked,
   *  else one whose start waits on the same answer; null with none. */
  askingPane(request: ChangeRequest): string | null
  /** A pane's name as this window has it. */
  paneName(paneId: string): string
}

/** How long a change that could not be carried out stays on screen to say so. */
export const FAILED_NOTICE_MS = 10_000

/** The list answers FORBIDDEN until the backend knows this for a main window:
 *  proven (the ws.welcome challenge useBackend answers right after connecting)
 *  and announced (ui.invoke.ready). One asked for on connect can come before
 *  either, so it is asked for again this many times, 22 s in all: the proof
 *  itself is tried again every second while the main process is busy. */
const FORBIDDEN_RETRIES = 10
const FORBIDDEN_RETRY_MS = 400

const OPEN = new Set(['pending', 'deciding'])

/** The card in the UI language, else English. Without a card (an older
 *  backend) the request's own summary and item names stand in. */
export function cardFor(request: ChangeRequest, locale: string): ChangeCard {
  const card = request.card?.[locale] ?? request.card?.['en-US'] ?? request.card?.en
  if (card) return card
  return {
    title: request.summary ?? '',
    lines: [],
    items: (request.items ?? []).map((item) => ({ id: item.id, lines: [item.label || item.id] })),
  }
}

/** The pane a request shows on, or null for an outside caller. */
/** A pane name as it may be shown: no control, format or bidi characters, no
 *  line breaks, spacing collapsed, at most `max` characters. */
export function shownPaneName(name: string, max = 40): string {
  const clean = name.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, ' ').split(/\s+/).filter(Boolean).join(' ')
  const chars = [...clean]
  return chars.length > max ? chars.slice(0, max).join('') + '…' : clean
}

/** Asked before the pane's CLI process is made (backend folder_start): the
 *  pane has nothing on it yet, and nothing happens there until it is answered. */
export const ON_PANE_KINDS: ReadonlySet<string> = new Set(['folder.start'])

export function requestPaneId(request: ChangeRequest): string | null {
  const who = request.requester
  return who?.kind === 'pane' && who.pane_id ? who.pane_id : null
}

export function useChangeRequests(
  backend: Pick<ReturnType<typeof useBackend>, 'send' | 'on' | 'status'>,
  /** What a notice and a card reach in the window: the bell's popover, a pane. */
  ui: {
    openBell(): void
    showPane(paneId: string): void
    hasPane(paneId: string): boolean
    /** The status bar, and so the bell, is on screen. */
    bellShown: Ref<boolean>
    /** The bell's popover is open. */
    bellOpen: Ref<boolean>
    /** Panes this window shows right now with room for a card. */
    shownPanes: Ref<Set<string>>
    /** Panes here whose start waits for the user to allow a folder, with that folder. */
    startWaits: Ref<Map<string, string>>
    /** A pane's name as this window has it. */
    paneName(paneId: string): string
  },
) {
  const byId = reactive(new Map<string, ChangeRequestEntry>())
  const timers = new Map<string, ReturnType<typeof setTimeout>>()

  function clearTimer(id: string): void {
    const timer = timers.get(id)
    if (timer !== undefined) clearTimeout(timer)
    timers.delete(id)
  }

  /** Requests whose card was on its pane when last looked, and the ones of its
   *  kind that have said so in a notice. */
  const onPaneNow = new Set<string>()
  const toldOffPane = new Set<string>()

  function drop(id: string): void {
    clearTimer(id)
    byId.delete(id)
    onPaneNow.delete(id)
    toldOffPane.delete(id)
    unannounce(id)
  }

  function dropLater(id: string, ms: number): void {
    clearTimer(id)
    timers.set(id, setTimeout(() => drop(id), Math.max(0, ms)))
  }

  /** `announce`: the backend just said so (not a list read on connecting). */
  function upsert(request: ChangeRequest, announce = false): void {
    const id = request.request_id
    const known = byId.get(id)
    if (!OPEN.has(request.status)) {
      // A change this window asked for that could not be carried out says so
      // for a moment; anything else decided or ended simply goes.
      const failedItem = request.status === 'completed' ? failedResult(request) : undefined
      if (known && (request.status === 'failed' || failedItem) && (known.busy || known.error === 'failed')) {
        known.request = request
        known.busy = false
        known.error = 'failed'
        if (failedItem) known.reason = knownReason(failedItem.error_code)
        unannounce(id)
        dropLater(id, FAILED_NOTICE_MS)
      } else {
        drop(id)
      }
      return
    }
    if (request.expires_at * 1000 <= Date.now()) {
      drop(id)
      return
    }
    if (known) {
      known.request = request
    } else {
      byId.set(id, {
        request,
        selected: (request.items ?? []).filter((i) => i.checked !== false).map((i) => i.id),
        expanded: true,
        busy: false,
        error: '',
      })
      // Without a bell every waiting request has its notice, new or not, and
      // the ones the user closed come back with a new one.
      if (onPanes(request).length) onPaneNow.add(id)
      if (!ui.bellShown.value) reannounce()
      else if (announce && !onPanes(request).length) announceRequest(request)
    }
    dropLater(id, request.expires_at * 1000 - Date.now())
  }

  let listSeq = 0
  let retryTimer: ReturnType<typeof setTimeout> | undefined
  /** An answer still on its way, and a try still to come, no longer count. */
  function stopListing(): void {
    listSeq++
    clearTimeout(retryTimer)
  }
  async function refresh(attempt = 0): Promise<void> {
    stopListing()
    const seq = listSeq
    let res
    try {
      res = await backend.send<{ ok?: boolean; requests?: ChangeRequest[] }>('change_gate.request.list')
    } catch {
      return
    }
    if (seq !== listSeq) return
    if (!res.ok && res.error?.code === 'FORBIDDEN' && attempt < FORBIDDEN_RETRIES) {
      retryTimer = setTimeout(() => void refresh(attempt + 1), FORBIDDEN_RETRY_MS * (attempt + 1))
      return
    }
    const list = res.ok && Array.isArray(res.payload?.requests) ? res.payload.requests : null
    if (!list) return
    const live = new Set(list.map((r) => r.request_id))
    for (const [id, entry] of byId) {
      if (!live.has(id) && entry.error !== 'failed') drop(id)
    }
    for (const request of list) upsert(request)
  }

  const notify = useNotify()
  const t = i18n.global.t
  const noticeKey = (id: string): string => `gate-ask:${id}`
  /** A request says so where every other notice does; answering it is in the bell.
   *  For a moment beside the bell's dot; until it ends where there is no bell. */
  function announceRequest(request: ChangeRequest): void {
    // Said once for a card that may go to and from its pane.
    if (ON_PANE_KINDS.has(request.kind)) toldOffPane.add(request.request_id)
    // The popover is open: the card is there to see, and a notice would cover it.
    if (ui.bellOpen.value) return
    const card = cardFor(request, String(i18n.global.locale.value))
    const name = shownPaneName(askerName(request))
    notify.toast(card.title, {
      type: 'info',
      key: noticeKey(request.request_id),
      ...(ui.bellShown.value ? {} : { duration: 0 }),
      ...(name ? { title: t('change-card.requested-by', { pane: name }) } : {}),
      action: { label: t('pane.newer.look'), run: () => ui.openBell() },
    })
  }

  /** The panes whose start waits on the request: the one that asked, then any
   *  other here waiting to start in the same folder (the backend asks once a folder). */
  function waitingPanes(request: ChangeRequest): string[] {
    if (!ON_PANE_KINDS.has(request.kind)) return []
    const asker = requestPaneId(request)
    const folder = request.requester?.workspace
    const others = [...ui.startWaits.value].filter(([id, at]) => id !== asker && !!folder && at === folder).map(([id]) => id)
    return asker ? [asker, ...others] : others
  }
  /** Waits on those of them this window shows: the CLI there has not started. */
  function onPanes(request: ChangeRequest): string[] {
    return waitingPanes(request).filter((id) => ui.shownPanes.value.has(id))
  }
  function askingPane(request: ChangeRequest): string | null {
    const ids = ON_PANE_KINDS.has(request.kind) ? waitingPanes(request) : [requestPaneId(request)]
    return ids.find((id): id is string => !!id && ui.hasPane(id)) ?? null
  }
  /** Who asked: the request's own word; a folder's start, whose card names no
   *  one, else the name of the pane it is for here. Another kind with no name
   *  is one its card says an outside tool asked. */
  function askerName(request: ChangeRequest): string {
    const given = request.requester?.pane_name ?? ''
    if (given || !ON_PANE_KINDS.has(request.kind)) return given
    const paneId = askingPane(request)
    return paneId ? ui.paneName(paneId) : ''
  }

  /** Its notice goes with the request: answered anywhere, or expired, there is nothing left to view. */
  function unannounce(id: string): void {
    const shown = notify.toasts.value.find((toast) => toast.key === noticeKey(id))
    if (shown) notify.dismissToast(shown.id)
  }
  /** With no bell: every request still waiting whose notice is not up gets it
   *  again. `all`: the ones up too, which were put up to go after a moment. */
  function reannounce(all = false): void {
    if (ui.bellShown.value) return
    const up = new Set(all ? [] : notify.toasts.value.map((toast) => toast.key))
    for (const entry of byId.values()) {
      if (entry.error !== 'failed' && !onPanes(entry.request).length && !up.has(noticeKey(entry.request.request_id))) announceRequest(entry.request)
    }
  }
  // The bell comes: its dot takes over. The bell goes: the notices stand in for it.
  const stopBellWatch = watch(ui.bellShown, (shown) => {
    if (shown) for (const id of byId.keys()) unannounce(id)
    else reannounce(true)
  })
  // "View" took the notice down to open the popover: closed with requests
  // still waiting and no bell to open it again, they say so once more.
  // Open, the popover has every card: their notices go, and none comes while it is.
  const stopOpenWatch = watch(ui.bellOpen, (open) => {
    if (open) for (const id of byId.keys()) unannounce(id)
    else reannounce()
  })
  // A card that is on its pane has no notice; off it, with no bell, it gets one.
  // Its pane waits for the answer to start, and the card that left it never
  // said so: beside the bell it says so the first time it leaves, not at every
  // switch back and forth; with no bell, whenever it leaves, the notice being
  // all there is. Only the cards that came to a pane or left one are touched:
  // the set is a new one whenever any pane comes or goes, and a notice the
  // user closed stays closed through that. A card is on a pane while any pane
  // waiting on it is on screen: another one starting to wait, or the one that
  // asked closing, moves it too.
  const stopShownWatch = watch([ui.shownPanes, ui.startWaits], () => {
    for (const entry of byId.values()) {
      const id = entry.request.request_id
      if (onPanes(entry.request).length) {
        if (!onPaneNow.has(id)) unannounce(id)
        onPaneNow.add(id)
      } else if (onPaneNow.delete(id) && entry.error !== 'failed' && !(ui.bellShown.value && toldOffPane.has(id))) {
        announceRequest(entry.request)
      }
    }
  })
  // A notice the user closed is back when they come back to the window.
  const onWindowFocus = (): void => reannounce()
  if (typeof window !== 'undefined') window.addEventListener('focus', onWindowFocus)

  const actions: ChangeRequestActions = {
    showPane: (paneId) => ui.showPane(paneId),
    askingPane,
    paneName: (paneId) => ui.paneName(paneId),
    toggleItem(requestId, itemId) {
      const entry = byId.get(requestId)
      if (!entry || entry.busy) return
      entry.selected = entry.selected.includes(itemId)
        ? entry.selected.filter((i) => i !== itemId)
        : [...entry.selected, itemId]
    },
    toggleList(requestId) {
      const entry = byId.get(requestId)
      if (entry) entry.expanded = !entry.expanded
    },
    async decide(requestId, approve) {
      const entry = byId.get(requestId)
      if (!entry || entry.busy || entry.error === 'failed') return
      if (approve && entry.selected.length === 0) return
      entry.busy = true
      entry.error = ''
      const payload: Record<string, unknown> = { request_id: requestId, approve }
      if (approve) payload.selected = [...entry.selected]
      type DecideReply = {
        ok?: boolean
        error_code?: string
        reason_code?: string
        status?: string
        results?: { ok?: boolean; error_code?: string }[]
      }
      let reply: DecideReply | undefined
      try {
        const res = await backend.send<DecideReply>('change_gate.request.decide', payload)
        reply = res.ok ? (res.payload ?? undefined) : undefined
      } catch {
        reply = undefined
      }
      const current = byId.get(requestId)
      if (!current) return
      current.busy = false
      const failedItem = reply?.ok && reply.status === 'completed'
        ? failedResult({ ...current.request, result: reply.results ?? null })
        : undefined
      if (failedItem) {
        current.error = 'failed'
        current.reason = knownReason(failedItem.error_code)
        dropLater(requestId, FAILED_NOTICE_MS)
      } else if (current.error === 'failed') {
        // Its outcome already came in (the request event) and says so.
      } else if (reply?.ok) {
        drop(requestId)
      } else if (reply?.error_code === 'unknown-request' || reply?.error_code === 'not-pending') {
        // Already decided elsewhere, or gone.
        drop(requestId)
      } else if (reply?.error_code === 'no-apply' || reply?.error_code === 'apply-failed') {
        current.error = 'failed'
        current.reason = knownReason(reply.reason_code)
        dropLater(requestId, FAILED_NOTICE_MS)
      } else {
        current.error = 'send'
      }
    },
  }

  const entries = computed(() =>
    [...byId.values()].sort((a, b) => b.request.created_at - a.request.created_at),
  )
  const byPane = computed(() => {
    const out: Record<string, ChangeRequestEntry[]> = {}
    for (const entry of entries.value) {
      for (const paneId of onPanes(entry.request)) (out[paneId] ??= []).push(entry)
    }
    return out
  })
  const inBell = computed(() => entries.value.filter((entry) => !onPanes(entry.request).length))
  /** The bell's dot: something there still waits for an answer. */
  const bellWaiting = computed(() => inBell.value.some((entry) => entry.error !== 'failed'))

  const offChanged = backend.on(CHANGE_REQUEST_EVENT, (raw) => {
    const request = raw as ChangeRequest | null
    if (request && typeof request.request_id === 'string') upsert(request, true)
  })
  async function undoAll(ids: string[]): Promise<void> {
    let failed: string | undefined
    // Newest first: two changes of one thing come back in turn.
    for (const id of [...ids].reverse()) {
      const res = await backend.send<{ ok: boolean; code?: string; error?: string }>(
        'change_log.undo', { source: 'gate', id }).catch(() => null)
      const out = res?.ok ? res.payload : null
      if (!out?.ok) failed ??= out?.error && out.error !== out.code ? out.error : t('guard.error.generic')
    }
    notify.toast(failed ? t('settings-agent.undo-failed', { error: failed }) : t('settings-agent.undone'),
      { type: failed ? 'error' : 'success' })
  }

  const offExecuted = backend.on(CHANGE_EXECUTED_EVENT, (raw) => {
    const done = raw as ChangeExecuted | null
    const text = done?.text?.[String(i18n.global.locale.value)] ?? done?.text?.['en-US'] ?? done?.text?.en
    if (!text) return
    const items = done?.items ?? []
    const ids = items.flatMap((item) => item.undo ?? [])
    // One button takes back all the notice names, or there is none.
    const undoable = ids.length > 0 && ids.length === items.length
    notify.toast(text, {
      type: 'success',
      key: `gate-done:${done?.pane_id ?? ''}:${done?.kind ?? ''}`,
      duration: undoable ? UNDO_NOTICE_MS : EXECUTED_NOTICE_MS,
      ...(undoable ? { action: { label: t('msg.undo'), run: () => void undoAll(ids) } } : {}),
    })
  })
  const stopWatch = watch(
    () => backend.status.value,
    (status, previous) => {
      if (status === 'connected' && previous !== 'connected') void refresh()
      else if (status !== 'connected') stopListing()
    },
    { immediate: true },
  )

  function dispose(): void {
    stopListing()
    offChanged()
    offExecuted()
    stopWatch()
    stopBellWatch()
    stopOpenWatch()
    stopShownWatch()
    if (typeof window !== 'undefined') window.removeEventListener('focus', onWindowFocus)
    for (const id of [...timers.keys()]) clearTimer(id)
  }

  return { entries, byPane, inBell, bellWaiting, actions, refresh, dispose }
}

export type ChangeRequestsApi = ReturnType<typeof useChangeRequests>
