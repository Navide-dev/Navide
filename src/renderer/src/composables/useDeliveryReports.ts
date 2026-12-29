/**
 * Delivery verdicts on their way to the backend (`agent_msg.delivered`).
 *
 * A verdict nobody answered is lost with the connection: the backend keeps the
 * message `queued` for good and the sender never hears what became of it. So
 * each one is kept until it is answered and sent again, once a minute at first
 * and as soon as the connection is back. Repeating one is harmless: a verdict
 * that is already on record changes nothing and tells nobody a second time.
 *
 * A factory rather than inline App.vue state so the races have unit tests.
 */

export const REPORT_RETRY_MS = 60_000
/** Unanswered this long after the first report: once in ten minutes will do. */
export const REPORT_SLOW_AFTER_MS = 35 * 60_000
export const REPORT_SLOW_RETRY_MS = 10 * 60_000
/** Given up on after this long, the age at which the backend stops expecting
 *  an outcome too (STRANDED_AGE_MS in agent_message_status.py). */
export const REPORT_MAX_AGE_MS = 6 * 3_600_000
/** Sent again per retry(), which runs once a second. */
export const REPORT_RETRY_BATCH = 10

export interface DeliveryReportsDeps {
  /** Resolves with the backend's answer, rejects when there was none. */
  send: (payload: { msg_key: string; ok: boolean; reason: string }) =>
    Promise<{ ok: boolean; error?: { code: string } | null }>
  isConnected: () => boolean
  now: () => number
}

interface PendingReport {
  ok: boolean
  reason: string
  since: number
  /** When to send it again; null while an answer is still awaited. */
  retryAt: number | null
}

export function createDeliveryReports(deps: DeliveryReportsDeps) {
  /** One per message: a newer verdict takes the older one's place. */
  const pending = new Map<string, PendingReport>()

  function send(msgKey: string, entry: PendingReport): void {
    entry.retryAt = null
    const again = (): void => {
      const now = deps.now()
      entry.retryAt = now + (now - entry.since < REPORT_SLOW_AFTER_MS ? REPORT_RETRY_MS : REPORT_SLOW_RETRY_MS)
    }
    deps.send({ msg_key: msgKey, ok: entry.ok, reason: entry.reason }).then((answer) => {
      // Not recorded (a full disk, say); only a malformed report never will be.
      if (!answer.ok && answer.error?.code !== 'BAD_REQUEST') again()
      // An answer to a verdict that was replaced says nothing about the new one.
      else if (pending.get(msgKey) === entry) pending.delete(msgKey)
    }, again)
  }

  function report(msgKey: string, ok: boolean, reason: string): void {
    // It did arrive: this window's own "no report" verdict must not replace that.
    if (!ok && pending.get(msgKey)?.ok) return
    const entry: PendingReport = { ok, reason, since: deps.now(), retryAt: null }
    pending.set(msgKey, entry)
    send(msgKey, entry)
  }

  function retry(): void {
    const now = deps.now()
    let room = deps.isConnected() ? REPORT_RETRY_BATCH : 0
    for (const [msgKey, entry] of [...pending]) {
      if (now - entry.since >= REPORT_MAX_AGE_MS) pending.delete(msgKey)
      else if (room > 0 && entry.retryAt !== null && now >= entry.retryAt) {
        room -= 1
        send(msgKey, entry)
      }
    }
  }

  /** The connection is back: everything unanswered is due now. */
  function onConnected(): void {
    for (const entry of pending.values()) if (entry.retryAt !== null) entry.retryAt = deps.now()
  }

  return { report, retry, onConnected, pendingCount: () => pending.size }
}
