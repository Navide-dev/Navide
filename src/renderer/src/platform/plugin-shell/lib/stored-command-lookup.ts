import type { StoredCommandRegistration } from './restore-options'

/** One pane's stored launch command, as the record store is asked about it: the
 * record's pane id and the raw stored line. */
export interface StoredCommandItem {
  paneId: string
  command: string
}

/** What `pane_commands.check` answers. `known` holds one boolean per pane the
 * store could answer for; a pane left out has no answer. It counts only with
 * `status: 'ok'`: an `unavailable` store lists every pane as false. */
export interface StoredCommandReply {
  status?: string
  known?: Record<string, unknown>
}

/** Backend error codes that asking again cannot clear, so the panes asked about
 * are held at once: this backend has no such check, or the request itself is
 * malformed (a single bad pane is marked in the reply and is no error). Any
 * other code, an unknown one included, is taken as passing (a locked database, a
 * full disk) and asked again until the limit. Compared like useGuard compares
 * its code, whatever the case. */
const FINAL_ERROR_CODES: ReadonlySet<string> = new Set(['UNKNOWN_TYPE', 'BAD_REQUEST'])

export interface StoredCommandLookupDeps {
  /** One request for a few panes of one workspace. `error` is the backend's
   *  code when it answered with one. May reject. */
  query: (workspacePath: string, items: StoredCommandItem[]) => Promise<StoredCommandReply | { error: string } | null>
  sleep: (ms: number) => Promise<void>
  /** Longest a wave waits on a store that does not answer. If the store comes
   *  back and falls silent again, the wave waits once more, never a third time. */
  timeoutMs: number
  /** Pause before asking again about panes that got no answer. */
  intervalMs: number
  /** Pause for panes that need an answer at about the same time to share a request. */
  gatherMs: number
  /** Most panes in one request. */
  chunkSize: number
  /** Pause between probes of a silent store once the wave's time is spent. */
  probeMs: number
  /** Panes were left without an answer. Once per wave, at the first of them. */
  onUnanswered?: (panes: number, lastReason: string) => void
}

/** Panes restored together, which share one time limit. */
export interface StoredCommandWave {
  /** The restore is over. */
  end(): void
}

export interface StoredCommandLookup {
  /** Declare the panes of one restore. Sends nothing by itself. */
  beginWave(paneIds: Iterable<string>): StoredCommandWave
  /** The store's verdict for one pane. A pane of an open wave shares its time
   *  limit; any other pane gets a full limit of its own. Never rejects; no
   *  answer is `unknown`. */
  resolve(workspacePath: string, item: StoredCommandItem): Promise<StoredCommandRegistration>
}

interface Waiter {
  workspacePath: string
  item: StoredCommandItem
  /** Not in a request and not pausing before the next one. */
  ready: boolean
  done: (verdict: StoredCommandRegistration) => void
}

class Wave {
  private readonly deps: StoredCommandLookupDeps
  private readonly waiting = new Set<Waiter>()
  private ended = false
  private gathering = false
  /** Names the running limit; a new value cancels the one before it. */
  private clock = 0
  private clockRunning = false
  /** The limit ran out once: from here on nobody waits for a second try. */
  private spent = false
  /** Nobody waits in this wave any more, whatever the store does. */
  private closed = false
  private waitLeftMs: number
  private clockStartedAt = 0
  /** Whether the store replied, whatever it said, last time it was heard from. */
  private replying = false
  private repliedDuringClock = false
  private probing = false
  private reported = false
  private lastReason = 'no reply'
  private requestCount = 0
  private lastReplyTo = 0

  constructor(deps: StoredCommandLookupDeps) {
    this.deps = deps
    this.waitLeftMs = deps.timeoutMs * 2
  }

  resolve(workspacePath: string, item: StoredCommandItem): Promise<StoredCommandRegistration> {
    // The wave already waited its time on a store that is still silent.
    if (this.closed || (this.spent && !this.replying)) return Promise.resolve('unknown')
    return new Promise((done) => {
      this.waiting.add({ workspacePath, item, ready: true, done })
      this.gather()
      this.startClock()
    })
  }

  /** Panes still waiting keep their time limit; only the probing stops. */
  end(): void {
    this.ended = true
  }

  private settle(waiter: Waiter, verdict: StoredCommandRegistration): void {
    if (!this.waiting.delete(waiter)) return
    waiter.done(verdict)
    if (this.waiting.size === 0) this.stopClock()
  }

  private stopClock(): void {
    if (!this.clockRunning) return
    this.clockRunning = false
    this.clock++
    this.waitLeftMs -= performance.now() - this.clockStartedAt
  }

  private report(count: number): void {
    if (this.reported || count === 0) return
    this.reported = true
    this.deps.onUnanswered?.(count, this.lastReason)
  }

  /** One limit for everyone waiting, from the first of them. It runs beside the
   *  requests, so one that hangs cannot stretch it. */
  private startClock(): void {
    if (this.clockRunning) return
    this.clockRunning = true
    this.repliedDuringClock = false
    this.clockStartedAt = performance.now()
    const mine = ++this.clock
    void this.deps.sleep(Math.max(0, Math.min(this.deps.timeoutMs, this.waitLeftMs))).then(() => {
      if (mine === this.clock) this.expire()
    })
  }

  private expire(): void {
    this.closed = this.spent
    this.spent = true
    if (!this.repliedDuringClock) this.replying = false
    const held = [...this.waiting]
    this.report(held.length)
    for (const waiter of held) this.settle(waiter, 'unknown')
    if (!this.replying) void this.probe(held[held.length - 1].workspacePath, held[held.length - 1].item)
  }

  /** Ask about one already held pane now and then, only to learn that the store
   *  is back. The answer goes to nobody: a held command stays held. Runs
   *  whenever the limit is spent and the store is silent, since later panes are
   *  held without asking until something hears from it. */
  private async probe(workspacePath: string, item: StoredCommandItem): Promise<void> {
    if (this.probing) return
    this.probing = true
    while (!this.ended && !this.closed && !this.replying) {
      await this.deps.sleep(this.deps.probeMs)
      if (this.ended || this.closed || this.replying) break
      await this.request(workspacePath, [item])
    }
    this.probing = false
  }

  private gather(): void {
    if (this.gathering) return
    this.gathering = true
    void this.deps.sleep(this.deps.gatherMs).then(() => {
      this.gathering = false
      this.sendReady()
    })
  }

  private sendReady(): void {
    for (;;) {
      const chunk: Waiter[] = []
      for (const waiter of this.waiting) {
        if (!waiter.ready || chunk.length >= this.deps.chunkSize) continue
        // A reply is keyed by pane id alone.
        if (chunk.some((w) => w.workspacePath !== waiter.workspacePath || w.item.paneId === waiter.item.paneId)) continue
        chunk.push(waiter)
      }
      if (chunk.length === 0) return
      for (const waiter of chunk) waiter.ready = false
      void this.ask(chunk)
    }
  }

  private async ask(chunk: Waiter[]): Promise<void> {
    const { known, final } = await this.request(chunk[0].workspacePath, chunk.map((w) => w.item))
    const again: Waiter[] = []
    for (const waiter of chunk) {
      const { paneId } = waiter.item
      // Only an explicit boolean is an answer; a pane left out has none.
      const answer = Object.prototype.hasOwnProperty.call(known, paneId) ? known[paneId] : undefined
      if (typeof answer === 'boolean') this.settle(waiter, answer ? 'registered' : 'unregistered')
      else if (this.waiting.has(waiter)) again.push(waiter)
    }
    if (again.length === 0) return
    if (final || this.spent) {
      this.report(again.length)
      for (const waiter of again) this.settle(waiter, 'unknown')
      return
    }
    await this.deps.sleep(this.deps.intervalMs)
    for (const waiter of again) waiter.ready = true
    this.sendReady()
  }

  /** Never rejects: a failed request is no answer, like a silent one. */
  private async request(workspacePath: string, items: StoredCommandItem[]): Promise<{ known: Record<string, unknown>; final: boolean }> {
    const mine = ++this.requestCount
    let known: Record<string, unknown> = {}
    let final = false
    let replied = false
    try {
      const reply = await this.deps.query(workspacePath, items)
      if (reply && 'error' in reply) {
        final = FINAL_ERROR_CODES.has(reply.error.toUpperCase())
        replied = final
        this.lastReason = `error: ${reply.error}`
      } else if (reply?.status === 'ok') {
        replied = true
        known = reply.known ?? {}
        this.lastReason = 'panes left out of the reply'
      } else {
        this.lastReason = 'store not ready'
      }
    } catch (err) {
      this.lastReason = err instanceof Error ? err.message : String(err)
    }
    if (replied) {
      this.replying = true
      this.repliedDuringClock = true
      this.lastReplyTo = Math.max(this.lastReplyTo, mine)
    } else if (mine > this.lastReplyTo) {
      this.replying = false
      if (this.spent) void this.probe(workspacePath, items[0])
    }
    return { known, final }
  }
}

/** Ask the record store about stored launch commands during a restore, a few
 * panes per request and with one time limit for the whole restore.
 *
 * Only a pane that needs an answer is ever asked about: a Guard-off start or a
 * pane that resumes its conversation never gets here. A verdict is only ever the
 * store's own explicit answer for that workspace, pane and command. Running out
 * of time, an error, a failed request or a pane missing from the reply is
 * `unknown`, which the caller withholds.
 *
 * Once a wave has waited its time on a silent store, its later panes are
 * `unknown` at once, and one held pane is asked about now and then until the
 * store is back; later panes are then asked about once each. A second silence
 * closes the wave: everyone left is `unknown`, and a wave never waits longer
 * than twice the limit in all. */
export function createStoredCommandLookup(deps: StoredCommandLookupDeps): StoredCommandLookup {
  const open = new Map<Wave, ReadonlySet<string>>()
  return {
    beginWave(paneIds) {
      const wave = new Wave(deps)
      open.set(wave, new Set(paneIds))
      return {
        end() {
          open.delete(wave)
          wave.end()
        },
      }
    },
    async resolve(workspacePath, item) {
      for (const [wave, paneIds] of open) {
        if (paneIds.has(item.paneId)) return wave.resolve(workspacePath, item)
      }
      const alone = new Wave(deps)
      try {
        return await alone.resolve(workspacePath, item)
      } finally {
        alone.end()
      }
    },
  }
}
