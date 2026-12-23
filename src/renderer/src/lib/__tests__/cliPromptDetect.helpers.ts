// Shared by the cliPromptDetect.<vendor>.test.ts files: a permission prompt
// nobody detects reads as an idle pane, and an idle pane is reclaimed after
// IDLE_RECLAIM_DEFAULT_MINUTES, closing the CLI while it waits for the user.
//
// Fixtures named *.composed.txt are built from the vendor's own source or
// docs, not captured from a signed-in pane. Paths keep placeholders for the
// home and temp folders, filled in here.

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { matchAwaitingInput } from '../cliAwaitingInput'
import { IDLE_RECLAIM_DEFAULT_MINUTES, type ReclaimCandidate } from '../idleReclaim'

const HOME = ['', 'Users', 'tester'].join('/')
const TMP = ['', 'private', 'tmp', 'navide-test'].join('/')

export function fixture(name: string): string {
  return readFileSync(resolve(__dirname, 'fixtures', name), 'utf8')
    .replaceAll('{{HOME}}', HOME)
    .replaceAll('{{TMP}}', TMP)
}

export const NOW = 1_700_000_000_000
export const THRESHOLD = IDLE_RECLAIM_DEFAULT_MINUTES * 60_000

/** A pane quiet for twice the reclaim threshold, holding on to nothing. Its
 *  badge is what the screen watcher makes of `screen`. */
export function quietPane(agentKey: string, screen: string): ReclaimCandidate {
  return {
    realized: true,
    restoring: false,
    focused: false,
    resumeSessionId: 'sess-1',
    rebuilding: false,
    loopActive: false,
    preparationStatus: 'ready',
    injectionStatus: 'done',
    spawnReportPending: false,
    hasRef: true,
    displayStatus: matchAwaitingInput(agentKey, screen) ? 'awaiting' : 'idle',
    hasDraft: false,
    lastTouchedAt: NOW - 2 * THRESHOLD,
    managerRouting: false,
    globalManagerRouting: false,
    stageWatched: false,
    hasQueuedMessages: false,
    turnInFlight: false,
  }
}
