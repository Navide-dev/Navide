import { computed, reactive, watch, type Ref } from 'vue'
import { i18n, useNotify } from '@navide/plugin-ui/foundation'
import type { useBackend } from './useBackend'

/**
 * Changes an agent asked to make that wait for the user (the backend's change
 * gate). Every request the backend announces is shown, whatever its kind: on
 * top of the asking pane while this window shows that pane, otherwise in the
 * status-bar bell. A request leaves when it is decided anywhere (this window,
 * another window, a chat button) or when it expires; expiry is not announced,
 * so each request is dropped here at its own `expires_at`.
 */

export const CHANGE_REQUEST_EVENT = 'change_gate.request.changed'
/** A change carried out on the user's instruction (backend change_gate.flush_summary). */
export const CHANGE_EXECUTED_EVENT = 'change_gate.executed'
/** How long the notice that a change was carried out stays on screen. */
export const EXECUTED_NOTICE_MS = 8_000

/** The executed summary as a window receives it (backend change_gate_ws.with_text). */
export interface ChangeExecuted {
  kind?: string
  pane_id?: string
  /** The chat summary's own words, by UI locale ("en" for a backend from before every locale). */
  text?: Record<string, string | undefined>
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
}

/** How long a change that could not be carried out stays on screen to say so. */
export const FAILED_NOTICE_MS = 10_000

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
export function requestPaneId(request: ChangeRequest): string | null {
  const who = request.requester
  return who?.kind === 'pane' && who.pane_id ? who.pane_id : null
}

export function useChangeRequests(
  backend: Pick<ReturnType<typeof useBackend>, 'send' | 'on' | 'status'>,
  /** Panes this window shows right now with room for a card. */
  shownPanes: Ref<Set<string>>,
) {
  const byId = reactive(new Map<string, ChangeRequestEntry>())
  const timers = new Map<string, ReturnType<typeof setTimeout>>()

  function clearTimer(id: string): void {
    const timer = timers.get(id)
    if (timer !== undefined) clearTimeout(timer)
    timers.delete(id)
  }

  function drop(id: string): void {
    clearTimer(id)
    byId.delete(id)
  }

  function dropLater(id: string, ms: number): void {
    clearTimer(id)
    timers.set(id, setTimeout(() => drop(id), Math.max(0, ms)))
  }

  function upsert(request: ChangeRequest): void {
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
    }
    dropLater(id, request.expires_at * 1000 - Date.now())
  }

  async function refresh(): Promise<void> {
    let res
    try {
      res = await backend.send<{ ok?: boolean; requests?: ChangeRequest[] }>('change_gate.request.list')
    } catch {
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

  const actions: ChangeRequestActions = {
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
  /** Shown on its pane while this window shows that pane. */
  function onPane(entry: ChangeRequestEntry): string | null {
    const paneId = requestPaneId(entry.request)
    return paneId && shownPanes.value.has(paneId) ? paneId : null
  }
  const byPane = computed(() => {
    const out: Record<string, ChangeRequestEntry[]> = {}
    for (const entry of entries.value) {
      const paneId = onPane(entry)
      if (paneId) (out[paneId] ??= []).push(entry)
    }
    return out
  })
  const inBell = computed(() => entries.value.filter((entry) => onPane(entry) === null))
  /** The bell's dot: something there still waits for an answer. */
  const bellWaiting = computed(() => inBell.value.some((entry) => entry.error !== 'failed'))

  const offChanged = backend.on(CHANGE_REQUEST_EVENT, (raw) => {
    const request = raw as ChangeRequest | null
    if (request && typeof request.request_id === 'string') upsert(request)
  })
  const notify = useNotify()
  const offExecuted = backend.on(CHANGE_EXECUTED_EVENT, (raw) => {
    const done = raw as ChangeExecuted | null
    const text = done?.text?.[String(i18n.global.locale.value)] ?? done?.text?.['en-US'] ?? done?.text?.en
    if (!text) return
    notify.toast(text, {
      type: 'success',
      key: `gate-done:${done?.pane_id ?? ''}:${done?.kind ?? ''}`,
      duration: EXECUTED_NOTICE_MS,
    })
  })
  const stopWatch = watch(
    () => backend.status.value,
    (status, previous) => {
      if (status === 'connected' && previous !== 'connected') void refresh()
    },
    { immediate: true },
  )

  function dispose(): void {
    offChanged()
    offExecuted()
    stopWatch()
    for (const id of [...timers.keys()]) clearTimer(id)
  }

  return { entries, byPane, inBell, bellWaiting, actions, refresh, dispose }
}

export type ChangeRequestsApi = ReturnType<typeof useChangeRequests>
