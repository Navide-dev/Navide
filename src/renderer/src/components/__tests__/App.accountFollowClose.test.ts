// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Which closes let the cap drop a pane's follow flag. A reclaimed pane and the
// panes of a closed workspace come back by the same id and read the flag then
// (restoreSpawnPin); without it they would open fixed to their old account.
//
// Source-scanned, like the other App.*.test.ts files: App.vue cannot be
// mounted, since backend and terminal lifecycles start on mount.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function body(start: string): string {
  const at = appSource.indexOf(start)
  expect(at, start).toBeGreaterThan(-1)
  return appSource.slice(at, appSource.indexOf('\n}\n', at))
}

describe('the follow flag of a closed pane', () => {
  it('gives way only on a real close', () => {
    expect(body('async function onKill(')).toContain('if (markRemoved && !keepInList) accountFollow.retire(paneId)')
    expect(appSource.split('accountFollow.retire(').length - 1).toBe(1)
  })

  it('is not taken from a reclaimed pane or the panes of a closed workspace', () => {
    expect(body('async function reclaimIdlePane(')).toContain('await onKill(paneId, { markRemoved: false, keepInList: true, force: false })')
    expect(body('async function closeWorkspace(')).toContain('await onKill(pane.id, { markRemoved: false, force: false })')
  })

  it('is renewed for every pane a workspace still has, before any filter drops one', () => {
    const restore = body('async function restoreWorkspacePanes(')
    const listed = restore.indexOf("let toRestore = allProjectPanes.filter((p) => p.spawn_status === 'spawned')")
    const kept = restore.indexOf('accountFollow.keep(toRestore.map((p) => p.pane_id))')
    expect(listed).toBeGreaterThan(-1)
    expect(kept).toBeGreaterThan(listed)
    expect(restore.indexOf('toRestore = toRestore.filter(')).toBeGreaterThan(kept)
  })
})
