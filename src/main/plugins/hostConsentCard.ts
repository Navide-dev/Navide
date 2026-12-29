/**
 * Consents a plugin needs from the user, asked on the change gate's card
 * (the desktop card and the chat card) instead of a native dialog. The
 * backend files the request on this Host's authenticated session and answers
 * on the same session once the user decides or the request lapses.
 *
 * Anything but a "yes" from the user is a "no". The answer tells the two
 * kinds of "no" apart: `false` is the user's own, `null` is none at all (a
 * backend this Host cannot reach, a dropped session, an answer that never
 * comes), which a caller must not remember as the user's.
 */
import { randomUUID } from 'node:crypto'
import { revealUnsafeLineText } from '../../shared/pluginAgentTools'
import type { WsClient } from '../../shared/wsClient'

export const HOST_CONSENT_ASK = 'change_gate.host.ask'
export const HOST_CONSENT_DECIDED = 'change_gate.host.decided'
/** This Host stopped waiting: the backend withdraws the card, so an Allow
 *  pressed later is not recorded as carried out. */
export const HOST_CONSENT_WITHDRAW = 'change_gate.host.withdraw'
/** The backend lets a request lapse after five minutes (host_consent.ASK_TTL_S);
 *  this Host stops waiting a little after that on its own. */
export const HOST_CONSENT_WAIT_MS = 5 * 60_000 + 30_000

export interface HostConsentItem {
  id: string
  /** The item's own line on the card (a path, a pane, an account). */
  label: string
  /** What the dialog used to say about it, one line each (a line break in
   *  one is shown, not followed). */
  lines?: string[]
  /** The plan document it is about: the desktop card offers to open it. */
  document?: { workspacePath: string; relPath: string }
  /** The plugin's own reading of an `agentConfirm` batch: the card warns on
   *  medium and high. */
  risk?: 'low' | 'medium' | 'high'
  /** Where an `agentConfirm` batch acts or sends data, on its own line. */
  destination?: string
}

export interface HostConsentRequest {
  /** A change gate kind the backend accepts from the Host (plugin.*). */
  kind: string
  plugin: { id: string; name: string }
  workspace?: string
  /** The pane the request is about, when there is one. */
  paneId?: string
  items: HostConsentItem[]
  /** Settles once the sign-in asked about is filled in (true: the user is told then) or broke off half typed (false). */
  done?: Promise<boolean>
  /** The request that is now `done`, by the backend's id, and how. */
  filled?: { filled: string; broke_off: boolean }
}

/** true: the user allowed it; false: the user said no; null: no answer. */
export type HostConsentAnswer = boolean | null

export class HostConsentCards {
  private readonly waiting = new Map<string, { resolve: (answer: HostConsentAnswer) => void; timer: ReturnType<typeof setTimeout> }>()

  constructor(
    /** The backend client, only while this Host's session is registered. */
    private readonly client: () => WsClient | null,
    private readonly waitMs = HOST_CONSENT_WAIT_MS,
  ) {}

  /** `signal`: the asker no longer needs the answer (it got one elsewhere);
   *  the card is withdrawn and the answer is null. */
  async ask(request: HostConsentRequest, signal?: AbortSignal): Promise<HostConsentAnswer> {
    const client = this.client()
    if (!client) return null
    let requestId = ''
    // Ours, so the card can be withdrawn even if the reply naming it never comes.
    const clientRef = randomUUID()
    try {
      const response = await client.send<{ ok?: unknown; request_id?: unknown }>(HOST_CONSENT_ASK, {
        kind: request.kind,
        // Card K3 as on the dialogs: package text spells out what it hides, so
        // it can neither forge a line nor pass as another name.
        plugin: { id: request.plugin.id, name: revealUnsafeLineText(request.plugin.name) },
        workspace: request.workspace ?? '',
        pane_id: request.paneId ?? '',
        items: request.items.map((item) => ({
          id: item.id,
          label: revealUnsafeLineText(item.label),
          lines: (item.lines ?? []).map(revealUnsafeLineText),
          ...(item.document
            ? { document: { workspace_path: item.document.workspacePath, rel_path: item.document.relPath } }
            : {}),
          ...(item.risk ? { risk: item.risk } : {}),
          ...(item.destination ? { destination: revealUnsafeLineText(item.destination) } : {}),
        })),
        client_ref: clientRef,
        ...request.filled,
      }, 15_000)
      const payload = response.ok ? response.payload : undefined
      if (payload?.ok === true && typeof payload.request_id === 'string') requestId = payload.request_id
    } catch {
      // No reply in time: the backend may still have put the card up.
      void client.send(HOST_CONSENT_WITHDRAW, { client_ref: clientRef }, 15_000).catch(() => undefined)
      return null
    }
    if (!requestId) return null
    void request.done?.then((whole) => this.ask({ ...request, done: undefined, filled: { filled: requestId, broke_off: !whole } }))
    return new Promise<HostConsentAnswer>((resolve) => {
      const timer = setTimeout(() => this.giveUp(requestId), this.waitMs)
      this.waiting.set(requestId, { resolve, timer })
      if (signal?.aborted) this.giveUp(requestId)
      else signal?.addEventListener('abort', () => this.giveUp(requestId), { once: true })
    })
  }

  /** The backend's `change_gate.host.decided` push. */
  decided(payload: unknown): void {
    const record = payload && typeof payload === 'object' ? payload as Record<string, unknown> : {}
    if (typeof record.request_id !== 'string') return
    this.settle(record.request_id, record.answer === 'allow' ? true : record.answer === 'deny' ? false : null)
  }

  /** The session dropped: no answer can arrive on it any more. */
  dropAll(): void {
    for (const id of [...this.waiting.keys()]) this.settle(id, null)
  }

  /** No answer in time. A dropped session needs none of this: the backend
   *  withdraws that session's cards itself. */
  private giveUp(requestId: string): void {
    this.settle(requestId, null)
    void this.client()?.send(HOST_CONSENT_WITHDRAW, { request_id: requestId }, 15_000).catch(() => undefined)
  }

  private settle(requestId: string, answer: HostConsentAnswer): void {
    const entry = this.waiting.get(requestId)
    if (!entry) return
    this.waiting.delete(requestId)
    clearTimeout(entry.timer)
    entry.resolve(answer)
  }
}
