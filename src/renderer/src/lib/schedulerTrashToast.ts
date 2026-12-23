// The "schedule deleted" toast with its Restore button (scheduler.trashed).
// One request can delete many jobs (an agent's approved batch is one remove
// per job), so deletions arriving close together share one toast: they are
// collected for DEBOUNCE_MS, and while the toast is still up a later batch is
// added to it instead of opening a second one. Restore brings back every job
// the toast names.
import type { useNotify } from '@navide/plugin-ui/foundation'

type Notify = Pick<ReturnType<typeof useNotify>, 'toast' | 'toasts'>
type Translate = (key: string, params?: Record<string, unknown>) => string

export const TRASH_TOAST_KEY = 'scheduler:trashed'
export const TRASH_TOAST_DEBOUNCE_MS = 600
export const TRASH_TOAST_MS = 10_000

export interface TrashedJob {
  id: string
  name: string
}

export interface TrashToastDeps {
  notify: Notify
  t: Translate
  /** Restores one job; resolves false when it could not be restored. */
  restore: (id: string) => Promise<boolean>
}

export function createTrashToast(deps: TrashToastDeps) {
  let collected: TrashedJob[] = []
  /** The jobs the toast on screen names. */
  let shown: TrashedJob[] = []
  let timer: ReturnType<typeof setTimeout> | null = null

  function message(list: TrashedJob[]): string {
    return list.length === 1
      ? deps.t('scheduler.deleted.toast-one', { name: list[0].name })
      : deps.t('scheduler.deleted.toast-many', { n: list.length })
  }

  async function restoreAll(list: TrashedJob[]): Promise<void> {
    const results = await Promise.all(list.map((job) => deps.restore(job.id).catch(() => false)))
    const failed = list.filter((_, i) => !results[i])
    if (!failed.length) return
    deps.notify.toast(
      failed.length === 1
        ? deps.t('scheduler.deleted.restore-failed', { name: failed[0].name })
        : deps.t('scheduler.deleted.restore-failed-many', { n: failed.length }),
      { type: 'error' }
    )
  }

  function flush(): void {
    timer = null
    const stillUp = deps.notify.toasts.value.some((t) => t.key === TRASH_TOAST_KEY)
    const kept = stillUp ? shown.filter((j) => !collected.some((c) => c.id === j.id)) : []
    const list = [...kept, ...collected]
    collected = []
    shown = list
    deps.notify.toast(message(list), {
      type: 'info',
      duration: TRASH_TOAST_MS,
      key: TRASH_TOAST_KEY,
      action: {
        label: deps.t('scheduler.deleted.restore'),
        run: () => {
          shown = []
          void restoreAll(list)
        },
      },
    })
  }

  function push(job: TrashedJob): void {
    if (collected.some((j) => j.id === job.id)) return
    collected.push(job)
    if (timer !== null) clearTimeout(timer)
    timer = setTimeout(flush, TRASH_TOAST_DEBOUNCE_MS)
  }

  function dispose(): void {
    if (timer !== null) clearTimeout(timer)
    timer = null
    collected = []
  }

  return { push, dispose }
}

/** "還可復原 23 小時": whole hours left (rounded down) while at least one is
 *  left, then whole minutes (rounded down, but never 0 while still restorable). */
export function restoreLeftLabel(t: Translate, restoreUntil: number, now: number): string {
  const ms = Math.max(0, restoreUntil - now)
  const hours = Math.floor(ms / 3_600_000)
  if (hours >= 1) return t('scheduler.deleted.hours-left', { n: hours })
  return t('scheduler.deleted.minutes-left', { n: Math.max(1, Math.floor(ms / 60_000)) })
}
