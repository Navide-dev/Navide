// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// App.vue cannot be mounted by this suite, so the wiring is asserted against
// the source the way the other App.*.test.ts files do; the rule itself runs in
// lib/__tests__/endedTurnRecord.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

describe('agent_active — a late record of the turn that already ended', () => {
  it('is not work: it does not stamp the in-flight clock', () => {
    const start = appSource.indexOf("} else if (ev.event_type === 'agent_active') {")
    expect(start).toBeGreaterThan(-1)
    const branch = appSource.slice(start, appSource.indexOf('paneLastActiveAt.set(ev.pane_id, Date.now())', start))
    expect(branch).toContain('isRecordOfEndedTurn(ev.timestamp, paneTurnCompleteAt.get(ev.pane_id) ?? 0, activityPane)')
    expect(branch).toContain('|| isRecordOfEndedTurn(')
    expect(branch).toContain('const work = !replayed && ')
  })

  it('a dequeued envelope it files as history still counts for the quiet-turn clock', () => {
    // Recorded only where an envelope user record releases its delivery.
    const sets = appSource.split('paneConsumedAt.set(').length - 1
    expect(sets).toBe(1)
    const at = appSource.indexOf('paneConsumedAt.set(')
    const envelope = appSource.lastIndexOf('if (isInjectedMessageText(ev.text)) {', at)
    expect(envelope).toBeGreaterThan(-1)
    const guard = appSource.slice(envelope, appSource.indexOf('clearDeliveredPending', at))
    expect(guard).toContain('consumeStartsTurn({')
    expect(guard).toContain('replayedBeforeResume')
    // ...and read by the clock the relaunch list and the reclaim guard use.
    const quiet = appSource.slice(appSource.indexOf('function paneQuietTurnInFlight('))
    expect(quiet.slice(0, quiet.indexOf('\n}'))).toContain('lastConsumedAt: paneConsumedAt.get(pane.id) ?? 0')
  })
})
