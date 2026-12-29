// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { isRecordOfEndedTurn, isReplayedBeforeResume, relaunchReplayCutoff } from '../../lib/agentMessaging'
import { isInformationalNotice, isToolResultHook } from '../../lib/cliAwaitingInput'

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

  it('nor is a finish notice of a subagent the pane was not waiting for; one it waited for is', () => {
    const from = appSource.indexOf('const replayedBeforeResume = ')
    const last = '&& !isToolResultHook(ev.detail)'
    const rule = appSource.slice(from, appSource.indexOf(last, from) + last.length)
    const scope = { isRecordOfEndedTurn, isReplayedBeforeResume, relaunchReplayCutoff, isInformationalNotice, isToolResultHook, paneTurnCompleteAt: new Map([['p', 1]]), activityPane: { agentKey: 'claude' } }
    const work = new Function('ev', ...Object.keys(scope), `${rule}\nreturn work`)
    const works = (late?: boolean): boolean =>
      work({ pane_id: 'p', detail: 'hook:subagent_stop', timestamp: '', notification_type: '', late }, ...Object.values(scope))
    expect(works(true)).toBe(false)
    expect(works()).toBe(true)
  })

  it('a dequeued envelope it files as history still counts for the quiet-turn clock', () => {
    // Recorded only where an envelope user record releases its delivery.
    expect(appSource.split('paneConsumedDelivery.set(').length - 1).toBe(1)
    const at = appSource.indexOf('paneConsumedDelivery.set(')
    const envelope = appSource.lastIndexOf('if (isInjectedMessageText(ev.text)) {', at)
    expect(envelope).toBeGreaterThan(-1)
    const guard = appSource.slice(envelope, appSource.indexOf('clearDeliveredPending', at))
    expect(guard).toContain('consumedRecordAt(ev.timestamp, replayedBeforeResume)')
    // The logged turn ends it is placed against: only turn_complete, not superseded.
    expect(appSource.split('paneLoggedTurnEndAt.set(').length - 1).toBe(1)
    const end = appSource.indexOf('paneLoggedTurnEndAt.set(')
    const turnEnd = appSource.lastIndexOf("if (ev.event_type === 'turn_complete') {", end)
    expect(appSource.slice(turnEnd, end)).toContain('if (!ev.superseded) {')
    // ...and read by the clock the relaunch list and the reclaim guard use.
    const quiet = appSource.slice(appSource.indexOf('function paneQuietTurnInFlight('))
    const body = quiet.slice(0, quiet.indexOf('\n}'))
    expect(body).toContain('consumed: paneConsumedDelivery.get(pane.id)')
    expect(body).toContain('lastLoggedTurnEndAt: paneLoggedTurnEndAt.get(pane.id) ?? 0')
  })
})
