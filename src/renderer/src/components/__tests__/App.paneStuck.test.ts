import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

// App.vue is not mounted in tests; this checks the source wiring of the
// stuck-pane poll (the verdict itself is unit-tested in lib/paneStuck).
const app = readFileSync(join(__dirname, '..', '..', 'App.vue'), 'utf8')

describe('App.vue — stuck panes are flagged and recorded', () => {
  const start = app.indexOf('function pollStuckPanes(): void {')
  const body = app.slice(start, app.indexOf('\n}\n', start))

  it('runs on the one-second pump, contained per pane', () => {
    expect(start).toBeGreaterThan(-1)
    // The screen is read before messaging.pump (an account dialog holds delivery
    // that same tick), and the busy report follows the pump.
    expect(app).toMatch(/pollAwaitingPanes\(\)\n\s*pollStuckPanes\(\)\n\s*messaging\.pump\(\)\n\s*syncPaneBusy\(\)/)
    expect(body).toContain('try {')
  })

  it('records a warn diagnostic once per stuck episode and clears when it moves again', () => {
    expect(body).toMatch(/if \(since != null && pane\.stuckSince == null\)/)
    expect(body).toMatch(/recordDiagnostic\(\{\s*level: 'warn',\s*code: 'pane\.stuck'/)
    expect(body).toContain('pane.stuckSince = null')
  })

  it('reads the turn as open with turnOpen, not the fused isTurnInFlight, ending it at an interrupt too', () => {
    expect(body).toMatch(/turnInFlight: turnOpen\(\{/)
    expect(body).not.toContain('isTurnInFlight(')
    expect(body).toMatch(/lastTurnEndAt: Math\.max\(paneTurnCompleteAt\.get\(pane\.id\) \?\? 0, paneTurnInterruptedAt\.get\(pane\.id\) \?\? 0\)/)
  })

  it('lets no subagent stop, nor one activity with nothing after it, open a turn', () => {
    // paneLastWorkingAt is stamped by everything but a subagent stop.
    expect(app).toContain("if (activityMeansWorking(ev.detail ?? '')) paneLastWorkingAt.set(ev.pane_id, Date.now())")
    expect(body).toContain('lastActiveAt: paneLastWorkingAt.get(pane.id) ?? lastActive,')
    expect(body).toContain('turnStartedAt: paneTurnStartedAt.get(pane.id) ?? 0,')
    expect(body.split('lastOutputAt: Number(ref?.lastActivityAt ?? 0),').length - 1).toBe(2)
  })

  it('hands the rescue the CPU, typing and failure readings that hold a reopen back', () => {
    const at = app.indexOf('function paneRescueInput(')
    const input = app.slice(at, app.indexOf('\n}\n', at))
    expect(input).toContain('cpuQuiet: life.cpuQuiet')
    expect(input).toMatch(/userKeyAgoMs: ref\?\.lastUserKeyAt \?/)
    expect(input).toMatch(/failureOnScreen: screenNamesFailure\(screenKey,/)
    expect(app).toContain("cpuQuiet: probe?.cpu_quiet === true")
  })

  it('passes the state to the pane title bar', () => {
    expect(app).toContain(':stuck-since="p.stuckSince ?? null"')
  })
})
