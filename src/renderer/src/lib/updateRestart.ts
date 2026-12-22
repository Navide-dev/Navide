// The launch after an update restart (main/update-restart.ts): every placeholder
// is resumed, whatever the restore settings say, the panes that were working are
// told to continue, and what came back is reported to the backend, which tells
// the owner's chat (channels/app_update.py). The settings themselves are not
// changed.

import { RESUME_BOOT_MAX_MS } from './resumeBoot'

/** How long queued messages wait for their pane to come back after an update
 *  restart. Every pane comes back, a few at a time, which can take a while. */
export const UPDATE_RESTART_REVIVE_WINDOW_MS = 60 * 60_000

/** How long a resumed pane that was working gets to open its input before the
 *  continue prompt is given up on. A pane in a hidden tab opens its input only
 *  once it is shown. */
export const UPDATE_RESTART_CONTINUE_WAIT_MS = 10 * 60_000

/** How long a pane whose spawn is still being retried is waited for before its
 *  outcome is taken (the retries give up within about eight minutes). */
export const UPDATE_RESTART_RETRY_WAIT_MS = 9 * 60_000

/** How long a resumed pane gets to show its CLI came up on its conversation
 *  before it is counted; past the boot hold, so a silent CLI that keeps
 *  running is settled by then (updateRestartSettle). */
export const UPDATE_RESTART_SETTLE_WAIT_MS = RESUME_BOOT_MAX_MS + 30_000

/** How long a resumed CLI with a push channel must keep running to count as
 *  back. A CLI that cannot reopen its conversation exits within a second or
 *  two of starting (0.2 s and 1.2 s on the VM). */
export const UPDATE_RESTART_PUSH_SETTLE_MS = 5_000

/** Where one resumed pane stands: its CLI came up ('up'), ended before it did
 *  ('ended'), or neither yet. A process that started is not yet a conversation
 *  that came back: a CLI that cannot reopen it exits a moment later. */
export type UpdateRestartSettle = 'up' | 'ended' | 'pending'

export function updateRestartSettle(input: {
  /** useTerminal's status. */
  status: string | undefined
  /** When the resume spawn ran; 0 when the pane was not resumed (a live reattach). */
  resumeSpawnedAt: number
  /** The newest thing the CLI itself reported (activity, a turn end). */
  lastSignalAt: number
  /** The CLI announced its push channel. */
  pushReady: boolean
  now: number
}): UpdateRestartSettle {
  if (input.status === 'exited' || input.status === 'error' || input.status === 'stopped') return 'ended'
  if (input.status !== 'running') return 'pending'
  if (input.resumeSpawnedAt <= 0 || input.lastSignalAt > input.resumeSpawnedAt) return 'up'
  const age = input.now - input.resumeSpawnedAt
  // A push channel is announced as soon as the PTY exists, before the CLI has
  // opened anything: it counts only once the CLI has outlived a failed resume.
  if (input.pushReady && age >= UPDATE_RESTART_PUSH_SETTLE_MS) return 'up'
  // The same limit after which a message is typed into a silent resume.
  return age >= RESUME_BOOT_MAX_MS ? 'up' : 'pending'
}

export type UpdateRestartFailure = 'fresh' | 'failed' | 'manual' | 'unopened'

export interface UpdateRestartPane {
  name: string
  /** Opens only on request (SSH): never resumed by a batch. */
  manual: boolean
  /** realizeRestoredPane's outcome; null when it was not run. */
  outcome: string | null
  /** The pane runs now (realized, not ended or failed). */
  running: boolean
  /** The pane's error text, when it has one. */
  error?: string | null
  /** Not open when the app went down, so not started by this restore; one
   *  click (or "open all") brings it back. */
  unopened?: boolean
}

export interface UpdateRestartOutcome {
  resumed: string[]
  failed: { name: string; reason: UpdateRestartFailure; detail?: string }[]
}

/** realizeRestoredPane outcomes meaning the saved conversation could not be
 *  reopened. The restore asks for the saved conversation only, so these panes
 *  stay placeholders instead of starting a new one. */
const CONVERSATION_LOST = new Set(['fresh', 'fresh-refused', 'session-unavailable', 'resume-unavailable'])

/** Sort one workspace's panes into resumed and not, with a reason for each of
 *  the latter. A pane that came back as a new conversation is not resumed. */
export function updateRestartOutcome(panes: readonly UpdateRestartPane[]): UpdateRestartOutcome {
  const resumed: string[] = []
  const failed: UpdateRestartOutcome['failed'] = []
  for (const pane of panes) {
    if (pane.unopened) failed.push({ name: pane.name, reason: 'unopened' })
    else if (pane.manual) failed.push({ name: pane.name, reason: 'manual' })
    else if (pane.outcome !== null && CONVERSATION_LOST.has(pane.outcome)) failed.push({ name: pane.name, reason: 'fresh' })
    else if ((pane.outcome === 'opened' || pane.outcome === 'already-open') && pane.running) resumed.push(pane.name)
    else failed.push({ name: pane.name, reason: 'failed', ...(pane.error ? { detail: pane.error } : {}) })
  }
  return { resumed, failed }
}
