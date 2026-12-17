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
    expect(mirrorBody()).toContain('seedTurnClocks(pane.id, answer?.activity)')
  })

  it('only fills clocks this window has not stamped itself', () => {
    const start = appSource.indexOf('function seedTurnClocks(')
    expect(start).toBeGreaterThan(-1)
    const body = appSource.slice(start, appSource.indexOf('\n}\n', start))
    expect(body).toContain('turnClocksFromActivity(activity, Date.now())')
    expect(body).toContain('paneLastActiveAt.has(paneId) || paneTurnCompleteAt.has(paneId)')
  })
})

// The background tasks that held the badge RUNNING come back the same way; the
// terminal they go into may mount before or after the register answer.
describe('mirrorMessagingHandle hands back background tasks', () => {
  function offerBody(): string {
    const at = appSource.indexOf('function offerBackgroundTasks(')
    expect(at).toBeGreaterThan(-1)
    return appSource.slice(at, appSource.indexOf('\n}\n', at))
  }

  it('offers them from the register answer', () => {
    expect(mirrorBody()).toContain('offerBackgroundTasks(pane.id, backgroundTaskSeeds(answer?.background_tasks, Date.now()))')
  })

  it('gives them to a terminal already there, or watches for one that mounts after the answer', () => {
    const body = offerBody()
    expect(body).toContain('backgroundTaskSeeder.offer(paneId, seeds, paneRefs[paneId])')
    expect(body).toContain('watch(() => paneRefs[paneId]')
    expect(body).toContain('backgroundTaskSeeder.attach(paneId, terminal)')
  })

  it('drops what a closed pane was still holding, watch included', () => {
    const start = appSource.indexOf('function unregisterPaneMessaging(')
    const body = appSource.slice(start, appSource.indexOf('\n}\n', start))
    expect(body).toContain('forgetBackgroundTasks(paneId)')
  })

  // The replacement registers only after the old id is let go (so its handle
  // comes back unsuffixed); the backend must keep what the old id knew until
  // then, or a reloaded pane's background task and turn read idle.
  it('tells the backend which pane replaces the id it lets go', () => {
    const start = appSource.indexOf('function unregisterPaneMessaging(')
    const body = appSource.slice(start, appSource.indexOf('\n}\n', start))
    expect(body).toContain('...(opts.replacedBy ? { replaced_by: opts.replacedBy } : {})')
    expect(appSource).toMatch(/unregisterPaneMessaging\(opts\.replacePaneId, \{\s*keepPersisted: true,\s*replacedBy: opts\.formerPaneIds\?\.includes\(opts\.replacePaneId\) \? id : undefined,/)
  })
})
