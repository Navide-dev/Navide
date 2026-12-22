// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { isTurnInFlight, quietTurnInFlight } from '../../lib/agentMessaging'
import { isInformationalNotice, isToolResultHook } from '../../lib/cliAwaitingInput'

// Claude fires Notification(idle_prompt) about a minute after EVERY finished
// turn. It arrives as an agent_active, but it says the pane is WAITING. Letting
// it stamp the activity clocks made isTurnInFlight read a finished pane as
// mid-turn for up to TURN_STALE_MS, holding queued messages behind a turn that
// had already ended. permission_prompt and real activity must still stamp.
//
// App.vue cannot be mounted by this suite, so the wiring is asserted against
// the source the way the other App.*.test.ts files do.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function agentActiveBranch(): string {
  const start = appSource.indexOf("} else if (ev.event_type === 'agent_active') {")
  expect(start).toBeGreaterThan(-1)
  const end = appSource.indexOf('sysNotify.markActive(ev.pane_id)', start)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

function idleGuardBlock(): string {
  const body = agentActiveBranch()
  // `!replayed`: history a relaunch replayed is not activity either (relaunchReplay.test.ts).
  const work = "const work = !replayed && ev.notification_type !== 'idle_prompt'\n      && !isInformationalNotice(ev.detail, ev.notification_type) && !isToolResultHook(ev.detail)\n      && !ev.after_turn_end"
  const at = body.indexOf(work)
  expect(at).toBeGreaterThan(-1)
  // The guard is the next line: from the rule to the end of what it gates.
  expect(body.slice(at + work.length, at + work.length + 16)).toBe('\n    if (work) {')
  const close = body.indexOf('\n    }\n', at)
  expect(close).toBeGreaterThan(at)
  return body.slice(at, close)
}

describe('idle_prompt does not count as activity', () => {
  it('leaves the shared clock alone, so isTurnInFlight keeps the turn ended', () => {
    expect(idleGuardBlock()).toContain('paneLastActiveAt.set(ev.pane_id, Date.now())')
  })

  it('does not open a new turn', () => {
    expect(idleGuardBlock()).toContain('paneTurnStartedAt.set(ev.pane_id, Date.now())')
  })

  it("leaves the loop's working clock alone too", () => {
    expect(idleGuardBlock()).toContain(
      "if (activityMeansWorking(ev.detail ?? '')) paneLastWorkingAt.set(ev.pane_id, Date.now())"
    )
  })

  it('narrows on idle_prompt alone, so permission_prompt and real activity still stamp', () => {
    const body = agentActiveBranch()
    expect(body.match(/idle_prompt'/g)?.length).toBe(1)
    expect(body).not.toContain("notification_type === 'permission_prompt'")
  })

  it('stamps nowhere else in the branch', () => {
    const body = agentActiveBranch()
    expect(body.split('paneLastActiveAt.set(').length - 1).toBe(1)
  })
})

// PostToolUse / PostToolUseFailure are installed async, so the last tool's
// result can land after Stop. It arrives as an agent_active too, but it only
// releases a permission hold; stamping with it reopened the finished turn.
describe('a late tool result does not count as activity', () => {
  // The same stamping rule the guard above applies to the shared clock.
  function stamps(ev: { detail?: string; notification_type?: string }): boolean {
    return ev.notification_type !== 'idle_prompt'
      && !isInformationalNotice(ev.detail, ev.notification_type) && !isToolResultHook(ev.detail)
  }

  it('leaves isTurnInFlight false when a Post event arrives after turn_complete', () => {
    const turnCompleteAt = 2_000
    const now = 2_500
    for (const detail of ['hook:post_tool_use', 'hook:post_tool_use_failure']) {
      const lastActive = stamps({ detail }) ? now : 1_900
      expect(isTurnInFlight(lastActive, turnCompleteAt, now), detail).toBe(false)
    }
    // A real tool start after the turn end still opens a turn.
    const lastActive = stamps({ detail: 'hook:pre_tool_use' }) ? now : 1_900
    expect(isTurnInFlight(lastActive, turnCompleteAt, now)).toBe(true)
  })

  it('is excluded from the clocks by the very guard that stamps them', () => {
    expect(idleGuardBlock()).toContain('!isToolResultHook(ev.detail)')
  })

  it('does not re-arm the done notification either', () => {
    expect(appSource).toContain(
      'if (!isToolResultHook(ev.detail)) sysNotify.markActive(ev.pane_id)'
    )
  })
})

// 12-17: a Notification that asks the user nothing (push_notification,
// agent_completed, an unknown type) landed 0.23 s after Stop. Stamped as work it
// held the finished pane mid-turn until QUIET_TURN_STALE_MS, and every reclaim
// in those 30 minutes was refused as "mid-turn".
describe('a Notification that asks nothing does not count as activity', () => {
  function stamps(ev: { detail?: string; notification_type?: string }): boolean {
    return ev.notification_type !== 'idle_prompt'
      && !isInformationalNotice(ev.detail, ev.notification_type) && !isToolResultHook(ev.detail)
  }

  it('leaves the turn ended for the reclaim guard when one arrives after turn_complete', () => {
    const lastTurnEndAt = 2_000
    for (const type of ['push_notification', 'agent_completed', 'auth_success', 'elicitation_complete', '', undefined]) {
      const lastActiveAt = stamps({ detail: 'hook:notification', notification_type: type }) ? 2_230 : 1_900
      // 1700 s later, as on the pane of 12-17: not mid-turn, so it can be reclaimed.
      const now = 2_230 + 1_700_000
      expect(quietTurnInFlight({ trustsTurnEnd: true, lastActiveAt, lastTurnEndAt, now }), String(type)).toBe(false)
      expect(isTurnInFlight(lastActiveAt, lastTurnEndAt, 2_230), String(type)).toBe(false)
    }
  })

  it('still counts a Notification that waits on the user, and real work', () => {
    for (const type of ['permission_prompt', 'worker_permission_prompt', 'elicitation_dialog', 'agent_needs_input']) {
      expect(stamps({ detail: 'hook:notification', notification_type: type }), type).toBe(true)
    }
    expect(stamps({ detail: 'hook:pre_tool_use' })).toBe(true)
    expect(stamps({ detail: 'hook:stop-blocked' })).toBe(true)
    expect(stamps({ detail: 'assistant' })).toBe(true)
  })

  it('is the guard that stamps the clocks', () => {
    expect(idleGuardBlock()).toContain('!isInformationalNotice(ev.detail, ev.notification_type)')
  })
})

// 12-22: Claude Code fired SubagentStop about a second after Stop on panes that
// had started no subagent. Stamped as work it reopened the finished turn, and
// every reclaim was refused as "mid-turn" until QUIET_TURN_STALE_MS.
describe('a subagent stop after the turn end does not count as activity', () => {
  const lastTurnEndAt = 2_000
  function inFlight(afterTurnEnd: boolean | undefined, now: number): boolean {
    const work = !afterTurnEnd
    return quietTurnInFlight({ trustsTurnEnd: true, lastActiveAt: work ? 3_000 : 1_900, lastTurnEndAt, now })
  }

  it('leaves the finished pane reclaimable', () => {
    expect(inFlight(true, 303_000)).toBe(false)
  })

  it('still holds a pane whose own subagent came back', () => {
    expect(inFlight(false, 303_000)).toBe(true)
    // A backend that does not send the mark keeps the old reading.
    expect(inFlight(undefined, 303_000)).toBe(true)
  })

  it('is the guard that stamps the clocks', () => {
    expect(idleGuardBlock()).toContain('!ev.after_turn_end')
  })
})
