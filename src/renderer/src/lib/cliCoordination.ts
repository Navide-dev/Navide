import { isReplayedTurnComplete, parseEventMs, turnTextFingerprint } from './completion'
import type { TurnMsgItem, TurnSegment } from './agentMessaging'
import type { EchoEvidence, SubmitEvidence } from './injectEcho'

/** Attempts a kickoff always gets, however long they take. */
export const MAX_KICKOFF_ATTEMPTS = 3
/** Past MAX_KICKOFF_ATTEMPTS, a kickoff keeps being retried while this much
 *  time has not passed since its first attempt began. Three attempts fit in
 *  about 25 s, and a Windows host with every core busy took longer than that
 *  to echo a paste (0.2.39 VM, `load 12`: three fresh panes, none reached). */
export const KICKOFF_RETRY_BUDGET_MS = 90_000
/** Upper bound on one wait for the pane to read ready before an attempt —
 *  cli_open_agent's prompt-ready deadline (KICKOFF_PROMPT_READY_TIMEOUT_MS). */
export const KICKOFF_READY_WAIT_MS = 30_000
/** How long one pipeline kickoff attempt watches for its echo before it gives
 *  up, clears the box and lets a retry type it again. A CLI starved of CPU
 *  reads its input late, not never: on the 0.2.39 Windows VM (`load 12`) it
 *  read the first paste 40-100 s after it was typed, together with the
 *  516 Ctrl-U three early give-ups had queued behind it, took the lot as one
 *  paste, and held several copies of the kickoff for review. */
export const KICKOFF_ECHO_WAIT_MS = 120_000
export const MAX_PERSIST_PANE_ATTEMPTS = 8

/** Retry only an injection that left the composer empty. A failed submit with
 * an observed echo must never append a second copy of the kickoff. */
export async function runPipelineKickoff(input: {
  /** `stopped`: the injection asked stillWanted right before its Enter, got
   *  no, and cleared the box instead of submitting. */
  inject: () => Promise<{ injected: boolean; echo?: EchoEvidence | null; submit?: SubmitEvidence | null; stopped?: boolean }>
  sleep: (ms: number) => Promise<void>
  paneAlive: () => boolean
  onHeld?: () => void
  onRetry?: (attempt: number) => void
  /** This pane's last kickoff was held in its input box (#448). A copy still
   *  there is submitted with Enter, never pasted a second time. */
  heldCopy?: { holds: () => boolean; submit: () => Promise<boolean>; cleared?: () => boolean }
  /** Read right before a retry types the kickoff again: the framed box is
   *  already holding this kickoff. An echo the window missed is not a copy
   *  that never arrived (0.2.37 Windows, a loaded host with the window in the
   *  background: "[Pasted text #1 +60 lines]" sat in the box, the retry pasted
   *  on top of it, and the box held several copies). A held copy gets Enter,
   *  as #448's heldCopy does, never a second paste. `cleared`: submit
   *  stopped because the run ended before an Enter, and emptied the box. */
  copyInBox?: { holds: () => boolean; submit: () => Promise<boolean>; cleared?: () => boolean }
  /** The pane is parked on a CLI prompt (a permission box, a menu, a startup
   *  dialog). Nothing is typed then: the kickoff's Enter would answer that
   *  prompt for the user, and its echo check cannot tell the difference. */
  parkedOnPrompt?: () => boolean
  /** The run still wants this kickoff. Checked before every attempt: a sibling
   *  slot can fail the run while this one waits, and an attempt that already
   *  typed is never undone. */
  stillWanted?: () => boolean
  /** A kickoff the CLI queued behind a turn still running (submit 'queued')
   *  is not sent yet: resolves true once that turn has ended and the kickoff
   *  started a turn of its own. False holds it, as a kickoff left in the box
   *  is held, and is never typed again. */
  confirmQueued?: () => Promise<boolean>
  /** Resolves once the pane reads ready to be typed into — the prompt-ready
   *  gate cli_open_agent waits on — or `timeoutMs` ran out; it is typed into
   *  either way. Awaited before every attempt, and before a retry looks for
   *  a copy in the box, so a CLI starved of CPU is not typed into while it
   *  cannot read, and an echo it was late to paint has shown by then. */
  awaitReady?: (timeoutMs: number) => Promise<unknown>
  /** Clock for KICKOFF_RETRY_BUDGET_MS. Without it the attempts stop at
   *  MAX_KICKOFF_ATTEMPTS, as they always did. */
  now?: () => number
}): Promise<{ sent: boolean; cancelled: boolean; parked?: boolean; stopped?: boolean }> {
  if (input.parkedOnPrompt?.()) return { sent: false, cancelled: false, parked: true }
  if (input.heldCopy?.holds()) {
    if (input.stillWanted && !input.stillWanted()) return { sent: false, cancelled: false, stopped: true }
    if (await input.heldCopy.submit()) return { sent: true, cancelled: false }
    // The run ended between the copy's Enters: it was cleared, not held.
    if (input.heldCopy.cleared?.()) return { sent: false, cancelled: false, stopped: true }
    input.onHeld?.()
    return { sent: false, cancelled: false }
  }
  const now = input.now
  const startedAt = now?.() ?? 0
  const budgetLeft = (): number => (now ? Math.max(0, startedAt + KICKOFF_RETRY_BUDGET_MS - now()) : 0)
  const awaitReady = async (): Promise<void> => {
    if (input.awaitReady) await input.awaitReady(now ? Math.min(KICKOFF_READY_WAIT_MS, budgetLeft()) : KICKOFF_READY_WAIT_MS)
  }
  if (input.awaitReady) {
    await awaitReady()
    if (!input.paneAlive()) return { sent: false, cancelled: true }
    if (input.parkedOnPrompt?.()) return { sent: false, cancelled: false, parked: true }
  }
  let attempt = 0
  for (;;) {
    attempt++
    if (input.stillWanted && !input.stillWanted()) return { sent: false, cancelled: false, stopped: true }
    const result = await input.inject()
    if (result.injected && result.submit === 'queued' && input.confirmQueued) {
      if (await input.confirmQueued()) return { sent: true, cancelled: false }
      input.onHeld?.()
      return { sent: false, cancelled: false }
    }
    if (result.injected) return { sent: true, cancelled: false }
    if (result.stopped) return { sent: false, cancelled: false, stopped: true }
    if (result.echo != null) {
      input.onHeld?.()
      break
    }
    if (attempt >= MAX_KICKOFF_ATTEMPTS && budgetLeft() <= 0) break
    input.onRetry?.(attempt)
    await input.sleep(3000)
    if (!input.paneAlive()) return { sent: false, cancelled: true }
    if (input.parkedOnPrompt?.()) return { sent: false, cancelled: false, parked: true }
    if (input.awaitReady) {
      await awaitReady()
      if (!input.paneAlive()) return { sent: false, cancelled: true }
      if (input.parkedOnPrompt?.()) return { sent: false, cancelled: false, parked: true }
    }
    if (input.copyInBox?.holds()) {
      if (input.stillWanted && !input.stillWanted()) return { sent: false, cancelled: false, stopped: true }
      if (await input.copyInBox.submit()) return { sent: true, cancelled: false }
      if (input.copyInBox.cleared?.()) return { sent: false, cancelled: false, stopped: true }
      input.onHeld?.()
      return { sent: false, cancelled: false }
    }
  }
  return { sent: false, cancelled: false }
}

/** Ctrl-U presses that empty a Claude Code input box holding `text`, typed
 *  at `cols` columns. Measured on 2.1.286 and 2.1.316: each Ctrl-U deletes one
 *  screen row of the box and the next the line break before it, so a wrapped
 *  line costs one row per wrap; on an empty box it does nothing, so a count
 *  that runs over is harmless. Wide characters count as two columns, the
 *  box's frame and prompt take four, and one row more covers a wide character
 *  wrapping early.
 *
 *  Returned as separate writes of at most 32: one read of 64 or more Ctrl-U
 *  is taken as a paste and does nothing (measured on 2.1.286), so the caller
 *  leaves a gap between them for the CLI to read each on its own. */
export function composerClearKeys(text: string, cols: number): string[] {
  const width = Math.max(1, cols - 4)
  let rows = 0
  for (const line of text.split('\n')) {
    let used = 0
    for (const ch of line) used += /[\u1100-\u115f\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\ufe30-\ufe4f\uff00-\uff60\uffe0-\uffe6]|[\u{1f300}-\u{1faff}\u{20000}-\u{3fffd}]/u.test(ch) ? 2 : 1
    rows += Math.max(1, Math.ceil(used / width))
  }
  const writes: string[] = []
  for (let left = (rows + 1) * 2; left > 0; left -= 32) writes.push('\x15'.repeat(Math.min(32, left)))
  return writes
}

const TURN_STAMPS_KEPT = 512

/** Hook and transcript watcher can report the same turn. Record acceptance
 * synchronously, before a caller dispatches messages and can be reentered. */
export function createTurnTextGate() {
  // A turn end's stamp is its identity: whether that turn was already taken,
  // not whether it is the newest. The log reader can deliver an older turn
  // after a newer one (read late, behind a hook-prioritized file), and a
  // newest-only rule dropped the older turn's MSG blocks without a trace.
  const timestamps = new Map<string, Set<number>>()
  const fingerprints = new Map<string, string>()
  return {
    accept(paneId: string, text: string, timestamp: string): boolean {
      const eventMs = parseEventMs(timestamp)
      if (!Number.isNaN(eventMs)) {
        let seen = timestamps.get(paneId)
        if (!seen) timestamps.set(paneId, (seen = new Set()))
        if (seen.has(eventMs)) return false
        seen.add(eventMs)
        // Bounded: a replay older than this many turns is the boot gate's.
        if (seen.size > TURN_STAMPS_KEPT) seen.delete(seen.values().next().value as number)
      } else {
        const fingerprint = turnTextFingerprint(text)
        if (fingerprint === fingerprints.get(paneId)) return false
        fingerprints.set(paneId, fingerprint)
      }
      return true
    },
    /** A copied conversation starts with the turns already taken under the old id. */
    rekey(oldId: string, newId: string): void {
      const seen = timestamps.get(oldId)
      if (!seen || oldId === newId) return
      timestamps.set(newId, new Set([...seen, ...(timestamps.get(newId) ?? [])]))
      timestamps.delete(oldId)
    },
    delete(paneId: string): void {
      timestamps.delete(paneId)
      fingerprints.delete(paneId)
    },
  }
}

/** Which turn ends the MSG scan reads: each turn once, and none from before
 * this window started.
 *
 * A replay is a turn that ended before this window booted (a backend restart
 * re-emitting history), not one that is merely old: judged against `now`, a
 * turn end the log reader delivered more than the tolerance late was dropped
 * as a replay, MSG blocks and all, with no log row and no notice (2026-11-03,
 * reader lag up to 733 s). Repeats within the session are the text gate's. */
export function createMessagingTurnGate(bootMs: number) {
  const gate = createTurnTextGate()
  const earlierSeen = new Map<string, Set<string>>()
  return {
    accept(paneId: string, text: string, timestamp: string, toleranceMs: number): boolean {
      if (isReplayedTurnComplete(timestamp, bootMs, toleranceMs)) return false
      return gate.accept(paneId, text, timestamp)
    },
    rekey(oldId: string, newId: string): void {
      gate.rekey(oldId, newId)
      const seen = earlierSeen.get(oldId)
      if (!seen || oldId === newId) return
      earlierSeen.set(newId, new Set([...seen, ...(earlierSeen.get(newId) ?? [])]))
      earlierSeen.delete(oldId)
    },
    /** The turn's earlier messages, each marked fresh the first time only: a
     * turn end written in two halves carries them on both. Whether the turn is
     * a replay is judged by its end, not by when a message in it was written. */
    acceptEarlier(paneId: string, items: TurnMsgItem[], endedAt: string, toleranceMs: number): TurnSegment[] {
      const replayed = isReplayedTurnComplete(endedAt, bootMs, toleranceMs)
      const seen = earlierSeen.get(paneId) ?? new Set<string>()
      if (items.length) earlierSeen.set(paneId, seen)
      return items.map(({ text, timestamp }) => {
        const id = `${timestamp} ${turnTextFingerprint(text)}`
        const fresh = !replayed && !seen.has(id)
        seen.add(id)
        if (seen.size > TURN_STAMPS_KEPT) seen.delete(seen.values().next().value as string)
        return { text, fresh }
      })
    },
    delete(paneId: string): void {
      gate.delete(paneId)
      earlierSeen.delete(paneId)
    },
  }
}

/** A missing manual-pane record is normally a transient spawn race. Retrying
 * on later activity is bounded so a permanent miss cannot flood the backend.
 * Undefined means the caller could not attempt a write (e.g. missing stage). */
export function createPaneSessionPersistence() {
  const persisted = new Set<string>()
  const attempts = new Map<string, number>()
  return async (key: string, write: () => Promise<boolean | undefined>): Promise<void> => {
    if (persisted.has(key)) return
    const saved = await write()
    if (saved === undefined) return
    if (saved) {
      persisted.add(key)
      attempts.delete(key)
    } else {
      const count = (attempts.get(key) ?? 0) + 1
      attempts.set(key, count)
      if (count >= MAX_PERSIST_PANE_ATTEMPTS) persisted.add(key)
    }
  }
}
