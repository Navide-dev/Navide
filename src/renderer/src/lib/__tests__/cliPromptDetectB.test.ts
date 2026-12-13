import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

import { matchAwaitingInput } from '../cliAwaitingInput'
import { IDLE_RECLAIM_DEFAULT_MINUTES, reclaimBlockedBy, type ReclaimCandidate } from '../idleReclaim'
import { parseMenuOptions, resolveAnswerKeys, type PaneAnswer } from '../paneAnswerKeys'

// A permission prompt nobody detects reads as an idle pane, and an idle pane is
// reclaimed after IDLE_RECLAIM_DEFAULT_MINUTES: the CLI is closed while it waits
// for the user, who is never asked. Each vendor below is checked three ways on
// its own prompt screen: the prompt is detected, it can be answered from a
// chat, and a pane showing it is not reclaimed.
//
// Fixtures named *.composed.txt are built from the vendor's own source or docs
// (that CLI was not signed in on the machine that captured them); the others
// are rendered screens captured from a real pane. Paths keep placeholders for
// the home and temp folders, filled in here.

const HOME = ['', 'Users', 'tester'].join('/')
const TMP = ['', 'private', 'tmp', 'navide-test'].join('/')

function fixture(name: string): string {
  return readFileSync(resolve(__dirname, 'fixtures', name), 'utf8')
    .replaceAll('{{HOME}}', HOME)
    .replaceAll('{{TMP}}', TMP)
}

const NOW = 1_700_000_000_000
const THRESHOLD = IDLE_RECLAIM_DEFAULT_MINUTES * 60_000

/** A pane quiet for twice the reclaim threshold, holding on to nothing. Its
 *  badge is what the screen watcher makes of `screen`. */
function quietPane(agentKey: string, screen: string): ReclaimCandidate {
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

function keys(agentKey: string, screen: string, answer: PaneAnswer) {
  return resolveAnswerKeys({ agentKey, displayStatus: 'awaiting', awaitingKind: 'permission', screen, answer })
}

const allow: PaneAnswer = { kind: 'permission', choice: 'allow' }
const deny: PaneAnswer = { kind: 'permission', choice: 'deny' }
const option = (n: number): PaneAnswer => ({ kind: 'question', option: n })

describe('cursor — approval menu (cursor-agent 2026.08.25, from its bundle)', () => {
  const shell = fixture('cursor-2026.08.25-approval.composed.txt')
  const write = fixture('cursor-2026.08.25-write.composed.txt')

  it('detects the shell and file-write approval menus', () => {
    expect(matchAwaitingInput('cursor', shell)).toBe(true)
    expect(matchAwaitingInput('cursor', write)).toBe(true)
  })

  it('does not take the conversation without a menu for a prompt', () => {
    const answered = shell.slice(0, shell.indexOf(' Run this command?'))
    expect(matchAwaitingInput('cursor', answered)).toBe(false)
    expect(matchAwaitingInput('cursor', 'Run this command? I would rather not.')).toBe(false)
  })

  it('reads the unnumbered menu', () => {
    expect(parseMenuOptions(shell)).toEqual([
      'Run (once) (y)',
      'Add Shell(echo) to allowlist? (tab)',
      'Run Everything (shift+tab)',
      'Skip & tell the agent what to do instead (esc or n)',
    ])
  })

  it('answers from a chat with the key each option names', () => {
    expect(keys('cursor', shell, allow)).toEqual({ ok: true, keys: 'y' })
    expect(keys('cursor', shell, deny)).toEqual({ ok: true, keys: '\x1b' })
    expect(keys('cursor', shell, option(4))).toEqual({ ok: true, keys: '\x1b' })
    expect(keys('cursor', write, allow)).toEqual({ ok: true, keys: 'y' })
    expect(keys('cursor', write, deny)).toEqual({ ok: true, keys: '\x1b' })
  })

  it('never presses allowlisting or Run Everything from here', () => {
    expect(keys('cursor', shell, option(2))).toMatchObject({ ok: false })
    expect(keys('cursor', shell, option(3))).toMatchObject({ ok: false })
    expect(keys('cursor', write, option(3))).toMatchObject({ ok: false })
  })

  it('keeps a pane waiting on it from being reclaimed', () => {
    expect(reclaimBlockedBy(quietPane('cursor', shell), THRESHOLD, NOW)).toBe('not-idle')
  })
})
