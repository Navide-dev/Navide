// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { isTurnInFlight, TURN_STALE_MS, turnClocksFromActivity } from '../../lib/agentMessaging'

// A window reload rebuilds each pane around its still-running PTY under a new
// pane id. The turn clocks the messaging gate reads (paneLastActiveAt,
// paneTurnCompleteAt) live in this window's memory, so they came back empty:
// a pane mid-turn read idle, reported busy=false, and took deliveries, until
// its CLI's next event. agent_msg.register now answers with the last activity
// the backend holds for the pane, and the window refills its clocks from it.
//
// App.vue cannot be mounted by this suite, so the wiring is asserted against
// the source the way the other App.*.test.ts files do.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

describe('turnClocksFromActivity', () => {
  const now = 1_000_000

  it('puts a pane whose last event opened a turn back mid-turn', () => {
    const clocks = turnClocksFromActivity({ event_type: 'agent_active', age_ms: 5_000, turn_started_age_ms: 60_000 }, now)
    expect(clocks).toEqual({ lastActiveAt: now - 5_000, turnStartedAt: now - 60_000 })
    expect(isTurnInFlight(clocks!.lastActiveAt ?? 0, clocks!.turnCompleteAt ?? 0, now)).toBe(true)
  })

  it('leaves a pane whose last event ended its turn idle', () => {
    const clocks = turnClocksFromActivity({ event_type: 'turn_complete', age_ms: 5_000, turn_started_age_ms: null }, now)
    expect(clocks).toEqual({ turnCompleteAt: now - 5_000 })
    expect(isTurnInFlight(clocks!.lastActiveAt ?? 0, clocks!.turnCompleteAt ?? 0, now)).toBe(false)
  })

  it('keeps the same fuse as a window that never reloaded', () => {
    const clocks = turnClocksFromActivity({ event_type: 'agent_active', age_ms: TURN_STALE_MS + 1, turn_started_age_ms: null }, now)
    expect(clocks).toEqual({ lastActiveAt: now - TURN_STALE_MS - 1 })
    expect(isTurnInFlight(clocks!.lastActiveAt ?? 0, 0, now)).toBe(false)
  })

  it('ignores an answer without a usable activity', () => {
    expect(turnClocksFromActivity(undefined, now)).toBeNull()
    expect(turnClocksFromActivity({ event_type: 'agent_active', age_ms: -1 }, now)).toBeNull()
    expect(turnClocksFromActivity({ event_type: '', age_ms: 1 }, now)).toBeNull()
  })
})

function mirrorBody(): string {
  const start = appSource.indexOf('function mirrorMessagingHandle(pane: ActivePane): void {')
  expect(start).toBeGreaterThan(-1)
  const end = appSource.indexOf('\n}\n', start)
  return appSource.slice(start, end)
}

describe('mirrorMessagingHandle refills the turn clocks', () => {
  it('reads the activity the register answer carries', () => {
    expect(mirrorBody()).toMatch(/seedTurnClocks\(pane\.id, \(resp\.payload as [^)]*\)\?\.activity\)/)
  })

  it('only fills clocks this window has not stamped itself', () => {
    const start = appSource.indexOf('function seedTurnClocks(')
    expect(start).toBeGreaterThan(-1)
    const body = appSource.slice(start, appSource.indexOf('\n}\n', start))
    expect(body).toContain('turnClocksFromActivity(activity, Date.now())')
    expect(body).toContain('paneLastActiveAt.has(paneId) || paneTurnCompleteAt.has(paneId)')
  })
})
