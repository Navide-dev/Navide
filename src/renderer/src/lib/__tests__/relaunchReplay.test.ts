import { describe, expect, it } from 'vitest'
import { TURN_STALE_MS, isReplayedBeforeResume, isTurnInFlight, relaunchReplayCutoff } from '../agentMessaging'
import { resumeBootHold } from '../resumeBoot'

// A relaunch resumes a pane whose last quit cut its turn off. The backend
// re-reads a recently written transcript's tail on start and broadcasts its
// records again; the dead turn's records carry no turn end. App.vue stamps
// the pane's activity clock with the time it RECEIVES a record, so the replay
// read as a turn in flight for TURN_STALE_MS, messagingHoldKey answered
// 'mid-turn', and Continue (the Formatted view's and the title bar's) sent
// nothing. This walks that sequence the way the agent_active branch does.

const RESUMED_AT = Date.parse('2026-12-07T03:00:00Z')
const NOW = RESUMED_AT + 5_000

/** The agent_active branch's clock stamp, for one record received at NOW. */
function receive(lastActive: number, timestamp: string | undefined, resumedAt: number | undefined): number {
  return isReplayedBeforeResume(timestamp, resumedAt) ? lastActive : NOW
}

describe('relaunch replay and Continue', () => {
  it('the dead turn replayed after a relaunch no longer reads as a turn in flight', () => {
    let lastActive = 0
    for (const ts of ['2026-12-07T02:58:00Z', '2026-12-07T02:58:07Z', '2026-12-07T02:58:14Z']) {
      lastActive = receive(lastActive, ts, RESUMED_AT)
    }
    // No turn end ever came for it: in flight would hold Continue.
    expect(isTurnInFlight(lastActive, 0, NOW)).toBe(false)
  })

  it('a turn the resumed CLI really runs is still in flight, so nothing is typed into it', () => {
    let lastActive = 0
    lastActive = receive(lastActive, '2026-12-07T02:58:00Z', RESUMED_AT)
    lastActive = receive(lastActive, '2026-12-07T03:00:03Z', RESUMED_AT)
    expect(isTurnInFlight(lastActive, 0, NOW)).toBe(true)
    expect(isTurnInFlight(lastActive, 0, NOW + TURN_STALE_MS - 1)).toBe(true)
  })

  it('a hook record, which carries no time of its own, still counts as work', () => {
    expect(isReplayedBeforeResume(undefined, RESUMED_AT)).toBe(false)
    expect(isReplayedBeforeResume('', RESUMED_AT)).toBe(false)
    expect(isReplayedBeforeResume('not a time', RESUMED_AT)).toBe(false)
  })

  it('a pane no relaunch resumed keeps every record, however old', () => {
    // A live reattach keeps the CLI process running: its turn may still be going.
    expect(isReplayedBeforeResume('2020-01-01T00:00:00Z', undefined)).toBe(false)
    let lastActive = 0
    lastActive = receive(lastActive, '2026-12-07T02:58:00Z', undefined)
    expect(isTurnInFlight(lastActive, 0, NOW)).toBe(true)
  })

  it('a record written at or after the resume is the resumed CLI\'s own', () => {
    expect(isReplayedBeforeResume('2026-12-07T03:00:00Z', RESUMED_AT)).toBe(false)
    expect(isReplayedBeforeResume('2026-12-07T02:59:59.999Z', RESUMED_AT)).toBe(true)
  })

  it('a replay landing between the spawn and the first word of the CLI keeps the boot hold and the queue shut', () => {
    // The pane carries its mark from the moment it exists; the PTY starts
    // after it, and the replay arrives before the resumed CLI says anything.
    const pane = { relaunchInterrupted: { resumedAt: RESUMED_AT, continued: false } }
    const resumeSpawnedAt = RESUMED_AT + 300
    let lastActive = 0
    for (const ts of ['2026-12-07T02:58:00Z', '2026-12-07T02:59:30Z']) {
      lastActive = receive(lastActive, ts, relaunchReplayCutoff(pane))
    }
    expect(lastActive).toBe(0)
    // resumeBootHold true is messagingHoldKey's 'starting': nothing queued is typed.
    expect(resumeBootHold({ hasPty: true, resumeSpawnedAt, pushReady: false, lastSignalAt: lastActive, now: NOW })).toBe(true)
  })

  it('reads replays by the resume time on this machine only', () => {
    const mark = { resumedAt: RESUMED_AT, continued: false }
    expect(relaunchReplayCutoff({ relaunchInterrupted: mark })).toBe(RESUMED_AT)
    // A container or SSH host stamps records by its own clock, which may drift.
    expect(relaunchReplayCutoff({ relaunchInterrupted: mark, remote: {} })).toBeUndefined()
    expect(relaunchReplayCutoff({ relaunchInterrupted: mark, sshRemote: {} })).toBeUndefined()
    // Cursor's store has no time per record: its events all carry one time
    // per pass, which a resume can move past the cutoff either way.
    expect(relaunchReplayCutoff({ relaunchInterrupted: mark, agentKey: 'cursor' })).toBeUndefined()
    expect(relaunchReplayCutoff({ relaunchInterrupted: mark, agentKey: 'claude' })).toBe(RESUMED_AT)
    expect(relaunchReplayCutoff(undefined)).toBeUndefined()
    expect(relaunchReplayCutoff({})).toBeUndefined()
  })
})
