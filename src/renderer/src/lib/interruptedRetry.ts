/**
 * interruptedRetry.ts
 *
 * What happens, after a relaunch or a backend restart, to the interrupted
 * panes its first wave did not bring back: the ones that failed, and the ones
 * over the cap (INTERRUPTED_RESUME_LIMIT). On a loaded host most of the first
 * kind fail for a reason that passes — the resume queue or terminal.create
 * timed out — so a failed one is tried again a few times, further apart each
 * time, and the ones over the cap come back in further batches of the same
 * size, all after the wave and without holding it up. Only what is still not
 * back at the end is reported to the parent, with the reason of its last try.
 *
 * Pure so it can be tested; App.vue supplies the attempt (realize or rebuild)
 * and decides what a pane the user opened or closed meanwhile counts as.
 */
import type { InterruptedNotResumedReason } from './agentMessaging'
import { runWithConcurrency } from './resumeBehavior'

/** Waits before each retry of a failed pane: three retries, ~65s in all. The
 *  first gives a loaded host a moment; the last matches the resume queue's own
 *  45s wait. A pane still failing a minute on is not having a passing moment,
 *  so its parent is told rather than kept waiting. */
export const INTERRUPTED_RETRY_DELAYS_MS: readonly number[] = [5_000, 15_000, 45_000]

export type InterruptedAttempt =
  /** A CLI is running behind the pane, under `id` (a rebuild or realize gives
   *  the pane a new id). */
  | { outcome: 'resumed'; id: string }
  /** Still not back; `error` is what the attempt failed with, when known. */
  | { outcome: 'failed'; id: string; error?: string | null }
  /** Someone else has it: the user opened it (it is running) or one of their
   *  own opens is in flight. Never tried again from here. */
  | { outcome: 'taken-over'; id: string }
  /** The pane was closed. */
  | { outcome: 'gone' }

export type InterruptedFinal =
  | { resumed: true; id: string }
  | { resumed: false; id: string; reason: InterruptedNotResumedReason }

export interface InterruptedRetryDeps {
  attempt: (id: string) => Promise<InterruptedAttempt>
  sleep: (ms: number) => Promise<void>
  /** Panes per background batch: the cap the first wave used. */
  batchSize: number
  /** Panes starting at once inside a batch. */
  concurrency: number
  delays?: readonly number[]
}

/** The reason a pane's last failed try gives its parent. */
export function classifyResumeFailure(error: string | null | undefined): InterruptedNotResumedReason {
  const text = error ?? ''
  if (/resume spawn queue timed out/.test(text)) return 'queue-timeout'
  if (/request terminal\.create timeout/.test(text)) return 'create-timeout'
  return 'failed'
}

/**
 * Retry `failed` with backoff and bring `overflow` back in batches, all at
 * once in the background. Returns, by the id each pane had when handed in,
 * how it ended; a pane closed meanwhile is left out.
 */
export async function retryInterruptedResumes(
  failed: readonly { id: string; error?: string | null }[],
  overflow: readonly string[],
  deps: InterruptedRetryDeps,
): Promise<Map<string, InterruptedFinal>> {
  const delays = deps.delays ?? INTERRUPTED_RETRY_DELAYS_MS
  const finals = new Map<string, InterruptedFinal>()

  const settle = (key: string, r: InterruptedAttempt): boolean => {
    if (r.outcome === 'gone') return true
    if (r.outcome === 'resumed' || r.outcome === 'taken-over') {
      finals.set(key, { resumed: true, id: r.id })
      return true
    }
    return false
  }

  const retry = async (key: string, id: string, error: string | null | undefined): Promise<void> => {
    let current = id
    let lastError = error
    for (const wait of delays) {
      await deps.sleep(wait)
      const r = await deps.attempt(current)
      if (settle(key, r)) return
      if (r.outcome !== 'failed') return
      current = r.id
      lastError = r.error
    }
    finals.set(key, { resumed: false, id: current, reason: classifyResumeFailure(lastError) })
  }

  const retries: Promise<void>[] = failed.map((f) => retry(f.id, f.id, f.error))
  const batches = (async () => {
    for (let at = 0; at < overflow.length; at += deps.batchSize) {
      const batch = overflow.slice(at, at + deps.batchSize)
      await runWithConcurrency(batch, deps.concurrency, async (id) => {
        const r = await deps.attempt(id)
        if (settle(id, r) || r.outcome !== 'failed') return
        // Retried on its own schedule: the next batch does not wait for it.
        retries.push(retry(id, r.id, r.error))
      })
    }
  })()
  await batches
  // Retries started by the batches join the list while it is awaited.
  for (let i = 0; i < retries.length; i++) await retries[i]
  return finals
}
