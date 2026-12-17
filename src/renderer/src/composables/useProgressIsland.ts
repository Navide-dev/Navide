import { readonly, ref } from 'vue'

// The status bar's progress island: one shared list any feature reports a
// long-running job to, shown as a chip beside the bell and a 2px line along
// the bar's top edge (ProgressIslandStatusItem.vue). Module state, so a
// composable or component anywhere in the window reports to the same island.
//
//   const job = progress.start({ label, total })   // total omitted: spinner
//   job.update({ done: 3 })
//   job.finish({ summary })                        // shown briefly, then gone
//   job.finish({ summary, sticky: true })          // stays until dismissed
//   job.fail({ summary, details })                 // stays until dismissed
//
// A job may carry an `action` (start option): a button on its popover row
// that takes the user where the job's work can be followed or acted on; and a
// `hint`: hover text explaining what the job is.

/** How long a finished job's summary stays in the status bar. */
export const PROGRESS_FINISH_LINGER_MS = 4_000

export type ProgressJobStatus = 'running' | 'done' | 'failed'

export interface ProgressJobAction {
  label: string
  run: () => void
}

export interface ProgressJobState {
  id: number
  label: string
  /** Units of work; absent while the total is unknown (shown as a spinner). */
  total?: number
  done: number
  /** Show the progress as a percentage (bytes) instead of done/total. */
  percent: boolean
  status: ProgressJobStatus
  summary?: string
  /** A failed job's reasons, listed in its popover. */
  details: string[]
  /** A button on the job's popover row. */
  action?: ProgressJobAction
  /** Hover text on the job's row, and on the chip while it is the only job running. */
  hint?: string
  /** A finished job that stays, like a failed one, until dismissed. */
  sticky?: boolean
}

export interface ProgressJob {
  readonly id: number
  update(patch: { done?: number; label?: string; total?: number }): void
  /** Ends the job. With a summary it shows briefly (until dismissed when
   *  sticky); without one it goes at once. */
  finish(result?: { summary?: string; sticky?: boolean }): void
  /** Ends the job as failed: it stays, with its details, until dismissed. */
  fail(result: { summary: string; details?: readonly string[] }): void
}

const jobs = ref<ProgressJobState[]>([])
let nextId = 1

function validTotal(total: number | undefined): number | undefined {
  return typeof total === 'number' && Number.isFinite(total) && total > 0 ? total : undefined
}

function remove(id: number): void {
  jobs.value = jobs.value.filter((job) => job.id !== id)
}

/** Runs `fn` on the job while it is still running; an ended job ignores updates. */
function whileRunning(id: number, fn: (job: ProgressJobState) => void): void {
  const job = jobs.value.find((entry) => entry.id === id)
  if (job?.status === 'running') fn(job)
}

function start(options: { label: string; total?: number; percent?: boolean; action?: ProgressJobAction; hint?: string }): ProgressJob {
  const id = nextId++
  jobs.value.push({
    id,
    label: options.label,
    total: validTotal(options.total),
    done: 0,
    percent: options.percent === true,
    status: 'running',
    details: [],
    ...(options.action ? { action: options.action } : {}),
    ...(options.hint ? { hint: options.hint } : {}),
  })
  return {
    id,
    update: (patch) => whileRunning(id, (job) => {
      if (patch.label !== undefined) job.label = patch.label
      if (patch.total !== undefined) job.total = validTotal(patch.total)
      if (patch.done !== undefined && Number.isFinite(patch.done)) job.done = Math.max(0, patch.done)
    }),
    finish: (result = {}) => whileRunning(id, (job) => {
      if (!result.summary) {
        remove(id)
        return
      }
      job.status = 'done'
      job.summary = result.summary
      if (result.sticky) job.sticky = true
      else setTimeout(() => remove(id), PROGRESS_FINISH_LINGER_MS)
    }),
    fail: (result) => whileRunning(id, (job) => {
      job.status = 'failed'
      job.summary = result.summary
      job.details = [...(result.details ?? [])]
    }),
  }
}

/** Takes an ended job off the island (a failed one stays until this). */
function dismiss(id: number): void {
  if (jobs.value.some((job) => job.id === id && job.status !== 'running')) remove(id)
}

/** 0..1 for a job with a known total, null while it has none. */
export function jobFraction(job: Pick<ProgressJobState, 'total' | 'done'>): number | null {
  if (job.total === undefined) return null
  return Math.min(1, job.done / job.total)
}

export const progress = { start }

export function useProgressIsland() {
  return { jobs: readonly(jobs), start, dismiss }
}
