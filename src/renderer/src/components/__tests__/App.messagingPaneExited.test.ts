// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it } from 'vitest'
import { useAgentMessaging, _resetMessagingForTest, type AgentMessage } from '../../composables/useAgentMessaging'
import { createRevivalHolds, paneExitedFor, type RevivalHolds } from '../../lib/paneRevival'

// App.vue's paneExited dep is paneExitedFor over the window's state. These run
// it through the real messaging queue for each condition it weighs; only the
// waves' hold/release placement is read from the source, since a wave needs a
// running window.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

interface FakePane { id: string; realized: boolean; messagingName: string }

describe('App paneExited — through the messaging queue', () => {
  let panes: Map<string, FakePane>
  let status: Map<string, string>
  let acpPanes: Set<string>
  let ptyLost: Set<string>
  let restoring: Map<string, Promise<unknown>>
  let holds: RevivalHolds
  let m: ReturnType<typeof useAgentMessaging>

  beforeEach(() => {
    _resetMessagingForTest()
    panes = new Map([
      ['p1', { id: 'p1', realized: true, messagingName: 'sender' }],
      ['p2', { id: 'p2', realized: true, messagingName: 'target' }],
    ])
    status = new Map([['p1', 'idle'], ['p2', 'exited']])
    acpPanes = new Set()
    ptyLost = new Set()
    restoring = new Map()
    holds = createRevivalHolds()
    m = useAgentMessaging()
    m.configureMessaging({
      now: () => 1_000_000,
      deliver: async () => true,
      isPaneIdle: (id) => status.get(id) === 'idle',
      idleHoldKey: (id) => (status.get(id) === 'idle' ? null : 'not-ready'),
      paneExited: (paneId) => paneExitedFor({
        pane: panes.get(paneId),
        acp: acpPanes.has(paneId),
        status: status.get(paneId),
        revivingIds: [ptyLost, restoring],
        holds,
      }),
    })
    m.registerPane('p1', 'claude', 'sender')
    m.registerPane('p2', 'claude', 'target')
  })

  function sendAndPump(): AgentMessage {
    const msg = m.sendMessage('sender', 'target', 'hi')
    m.pump()
    return msg
  }

  it('fails the queue of an exited pane', () => {
    expect(sendAndPump().reason?.key).toBe('pane-exited')
  })

  it('fails the queue of a pane in error that nothing is retrying', () => {
    status.set('p2', 'error')
    expect(sendAndPump().reason?.key).toBe('pane-exited')
  })

  it('keeps it waiting for an ACP pane', () => {
    acpPanes.add('p2')
    expect(sendAndPump().status).toBe('queued')
  })

  it('keeps it waiting for a restore placeholder', () => {
    panes.get('p2')!.realized = false
    expect(sendAndPump().status).toBe('queued')
  })

  it('keeps it waiting while the pane sits in the PTY-lost batch', () => {
    ptyLost.add('p2')
    expect(sendAndPump().status).toBe('queued')
  })

  it('keeps it waiting while a restore of the pane is in flight', () => {
    restoring.set('p2', new Promise(() => {}))
    expect(sendAndPump().status).toBe('queued')
  })

  it('keeps an error pane waiting while a wave retries it, and fails it once the retries are over', () => {
    status.set('p2', 'error')
    const hold = holds.hold(['p2'])
    const msg = sendAndPump()
    expect(msg.status).toBe('queued')
    hold.release()
    m.pump()
    expect(msg.reason?.key).toBe('pane-exited')
  })

  it('keeps following the pane when a retry rebuilds it under a new id and name', () => {
    const hold = holds.hold(['p2'])
    const msg = sendAndPump()
    // A failed rebuild swaps in its replacement (spawnPane's replace branch):
    // queue and hold move to the new id; the handle came back suffixed.
    panes.set('p2b', { id: 'p2b', realized: true, messagingName: 'target-2' })
    status.set('p2b', 'error')
    m.handOverQueue('p2', 'p2b')
    holds.transfer('p2', 'p2b')
    m.pump()
    expect(msg.status).toBe('queued')
    hold.release()
    m.pump()
    expect(msg.reason?.key).toBe('pane-exited')
  })

  it('leaves a live pane alone', () => {
    status.set('p2', 'running')
    expect(sendAndPump().status).toBe('queued')
  })
})

describe('App wiring', () => {
  function fn(signature: string): string {
    const start = appSource.indexOf(signature)
    expect(start).toBeGreaterThan(-1)
    return appSource.slice(start, appSource.indexOf('\n}\n', start))
  }

  it('supplies paneExitedFor with every id collection that means "coming back"', () => {
    const start = appSource.indexOf('messaging.configureMessaging({')
    const body = appSource.slice(start, appSource.indexOf('\n  })\n', start))
    expect(body).toContain('paneExited: (paneId) => paneExitedFor({')
    expect(body).toContain('revivingIds: [pendingPtyLostPanes, pendingOffScreenPtyLostPanes, restoringPanePromises, scheduledRestoreIds, openSwitches]')
    expect(body).toContain('holds: revivalHolds')
  })

  it('a replacement pane takes over the hold with the queue', () => {
    const start = appSource.indexOf('messaging.configureMessaging({')
    const body = appSource.slice(start, appSource.indexOf('\n  })\n', start))
    expect(body).toContain('onQueueHandOver: (fromId, toId) => revivalHolds.transfer(fromId, toId)')
  })

  it('a rebuild gives the queue and the hold back to the old pane when its spawn fails', () => {
    const body = fn('async function rebuildPaneViaResume(')
    expect(body).toContain('const newId = await spawnOrHandBack((from, to) => messaging.handOverQueue(from, to), queueHold, paneId, () => spawnPane({')
    // The parked queue goes back to the old pane rather than failing as pane-closed.
    expect(body).not.toContain('messaging.unregisterPane(queueHold)')
  })

  for (const [wave, work] of [
    ['async function flushPtyLostResumes(', 'await heldThrough(revival, () => runWithConcurrency(plan.resume'],
    ['async function advanceRestoreSession(', '} catch (err) {\n    // Its retries would never run to release the hold.\n    revival.release()\n    throw err'],
  ] as const) {
    it(`${wave} holds its panes by id, releases them if the wave throws, and after its retries`, () => {
      const body = fn(wave)
      const hold = body.indexOf('const revival = revivalHolds.hold(')
      expect(hold).toBeGreaterThan(-1)
      expect(body.indexOf(work)).toBeGreaterThan(hold)
      expect(body.lastIndexOf('revival.release()')).toBeGreaterThan(body.indexOf('resumeLeftBehindInBackground('))
    })
  }
})
