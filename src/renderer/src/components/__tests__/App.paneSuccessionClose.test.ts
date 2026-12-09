// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Pane succession (2026-12-09 rescue, steps 4-6): when the backend's unspawn
// answer names the pane taking the closed one over, the window moves the queue
// and the recently failed messages onto it BEFORE the release fails them as
// 'pane-closed', does not park the chat binding the backend already moved, and
// gives the successor the closed pane's name.
//
// Source-scanned, like the other App.*.test.ts files: App.vue cannot be
// mounted, since backend and terminal lifecycles start on mount.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function body(start: string): string {
  const at = appSource.indexOf(start)
  return appSource.slice(at, appSource.indexOf('\n}\n', at))
}

describe('onKill with a successor', () => {
  const fn = body('async function onKill(')

  it('reads the successor from the unspawn answer', () => {
    expect(fn).toContain('successor = unspawned?.successor ?? null')
  })

  it('hands the queue and the failed messages over before releasing the pane', () => {
    const release = fn.indexOf('unregisterPaneMessaging(paneId)')
    const queue = fn.indexOf('messaging.handOverQueue(paneId, successor.pane_id)')
    const failed = fn.indexOf('messaging.handOverFailed(closedName, successor.pane_id)')
    const name = fn.indexOf('const closedName = messaging.nameOf(paneId)')
    expect(name).toBeGreaterThan(-1)
    expect(queue).toBeGreaterThan(name)
    expect(failed).toBeGreaterThan(queue)
    expect(release).toBeGreaterThan(failed)
  })

  it('renames the successor once the closed pane has let go of its name', () => {
    const release = fn.indexOf('unregisterPaneMessaging(paneId)')
    const rename = fn.indexOf('takeOverClosedName(successor.pane_id, closedName)')
    expect(rename).toBeGreaterThan(release)
  })

  it('parks the binding unless the successor took it over', () => {
    expect(fn).toContain('if (markRemoved && !keepInList && !successor?.binding_moved) {\n    useChannels(backend).paneClosed(')
  })
})

describe('takeOverClosedName', () => {
  const fn = body('async function takeOverClosedName(')

  it('never takes a name another pane answers to', () => {
    expect(fn).toContain('if (owner !== null && owner !== successorId) return')
    expect(fn).toContain('await setPaneCustomName(successorId, name)')
  })
})

// Review of G3 batch 2: a pane resumed in place keeps its own account and
// settings, so what cli_open_agent asked for there is reported, not silently dropped.
describe('cli_open_agent resumed in place', () => {
  const fn = body('async function handleMcpSpawnRequest(')

  it('tells the caller which requested settings were not applied', () => {
    for (const field of ["(ev.profile_id ?? '').trim() ? '帳號'", "ev.model ? '模型'", "ev.effort ? '推理強度'", "ev.run_group_id ? '分頁'"]) {
      expect(fn).toContain(field)
    }
    expect(fn).toContain('原地接回沿用原分格的帳號與設定')
    expect(fn).toContain('const notes = [placement, inPlaceNote].filter(Boolean) as string[]')
    expect(fn).toContain('report({ ok: true, paneId, name: childName, advisories })')
  })
})
