import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'

// App.vue cannot be mounted by this suite: the statements that announce a
// finished turn are taken from its source and run.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

type Ev = { pane_id: string; timestamp?: string; superseded?: boolean; handoff?: boolean }

function turnEnd(ev: Partial<Ev>, markerReply = false) {
  const branch = appSource.slice(appSource.indexOf("if (turnEndConsumesDeliveries("), appSource.indexOf("// Judge THIS turn's own text"))
  const code = branch.split('\n').filter((l) => l.includes('DoneNotify')).join('\n')
  const schedule = vi.fn()
  const clear = vi.fn()
  new Function('ev', 'markerReply', 'scheduleDoneNotify', 'clearDoneNotifyTimer', code)({ pane_id: 'p', timestamp: 't', ...ev }, markerReply, schedule, clear)
  return { schedule, clear }
}

describe('the finished sound and notification at a turn end', () => {
  it('are not for the handoff an old CLI writes when a pane switches CLI', () => {
    const { schedule, clear } = turnEnd({ handoff: true })
    expect(schedule).not.toHaveBeenCalled()
    // The Stop hook may have told of the same turn before anyone knew what it was.
    expect(clear).toHaveBeenCalledWith('p')
  })

  it('come as before for any other turn', () => {
    const { schedule, clear } = turnEnd({})
    expect(schedule).toHaveBeenCalledExactlyOnceWith('p', 't')
    expect(clear).not.toHaveBeenCalled()
    expect(turnEnd({ superseded: true }).schedule).not.toHaveBeenCalled()
    expect(turnEnd({}, true).schedule).not.toHaveBeenCalled()
  })

  it('have no other way to be asked for', () => {
    expect(appSource.split('scheduleDoneNotify(').length - 1).toBe(2) // the function and this call
  })
})
