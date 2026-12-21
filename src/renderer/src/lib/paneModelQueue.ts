// A model switch asked for while its pane was busy, waiting for the turn to end
// (backend pane_model_queue). The backend announces every change as a
// "pane.model_queue" event; this window mirrors them so the model chip shows the
// pending switch and the pane's message queue holds until it is made.
import { reactive } from 'vue'

export interface QueuedModel {
  pane_id: string
  pane_name?: string
  model: string
  /** The model as menus name it; the id when not known. */
  label?: string
  effort?: string
  /** "window" (the model chip), "agent" (cli_set_model) or "chat" (/model). */
  origin?: string
  who?: string
}

export interface ModelQueueEvent extends QueuedModel {
  /** "queued", or how it ended: switched | failed | cancelled | replaced | cleared. */
  state: string
  by?: string
  reason?: string
  error?: string
  new_pane_id?: string
}

const queued = reactive(new Map<string, QueuedModel>())

export function queuedModel(paneId: string): QueuedModel | undefined {
  return queued.get(paneId)
}

export function hasQueuedModel(paneId: string): boolean {
  return queued.has(paneId)
}

/** Seed one pane from a pane.model_options answer (null: nothing waits). */
export function setQueuedModel(paneId: string, entry: QueuedModel | null | undefined): void {
  if (entry) queued.set(paneId, entry)
  else queued.delete(paneId)
}

export function applyModelQueueEvent(ev: ModelQueueEvent): void {
  if (!ev?.pane_id) return
  // "replaced" is followed by the newer entry's own "queued".
  if (ev.state === 'queued') queued.set(ev.pane_id, ev)
  else if (ev.state !== 'replaced') queued.delete(ev.pane_id)
}

export function queuedModelName(entry: Pick<QueuedModel, 'model' | 'label' | 'effort'>): string {
  const name = entry.label || entry.model
  return entry.effort ? `${name} · ${entry.effort}` : name
}
