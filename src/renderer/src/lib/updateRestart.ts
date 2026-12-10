// The launch after an update restart (main/update-restart.ts): every placeholder
// is resumed, whatever the restore settings say, the panes that were working are
// told to continue, and what came back is reported to the backend, which tells
// the owner's chat (channels/app_update.py). The settings themselves are not
// changed.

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

export type UpdateRestartFailure = 'fresh' | 'failed' | 'manual'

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
    if (pane.manual) failed.push({ name: pane.name, reason: 'manual' })
    else if (pane.outcome !== null && CONVERSATION_LOST.has(pane.outcome)) failed.push({ name: pane.name, reason: 'fresh' })
    else if ((pane.outcome === 'opened' || pane.outcome === 'already-open') && pane.running) resumed.push(pane.name)
    else failed.push({ name: pane.name, reason: 'failed', ...(pane.error ? { detail: pane.error } : {}) })
  }
  return { resumed, failed }
}
