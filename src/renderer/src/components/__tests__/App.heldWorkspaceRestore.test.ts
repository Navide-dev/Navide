// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// A held workspace (in the window, not on screen) is restored without waiting
// for the user to switch to it: after an update restart through
// restoreAfterUpdate, and under the 'auto' scope for the panes live at the last
// close. The decision is unit-tested in heldWorkspaceRestoreMode.test.ts;
// App.vue cannot be mounted, so the wiring is asserted against the source.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function fn(name: string): string {
  const start = appSource.search(new RegExp(`function ${name}\\(`))
  expect(start).toBeGreaterThan(-1)
  const end = appSource.indexOf('\n}\n', start)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

describe('held workspace restore', () => {
  it('hands the cold batch of a held workspace on instead of dropping it', () => {
    const body = fn('restoreHeldWorkspace')
    expect(body).toMatch(/const batch = await restoreWorkspacePanes\(resp, path\)/)
    expect(body).toContain('queueHeldColdRestore(path, batch)')
  })

  it('runs the same cold transition as the workspace on screen', () => {
    const body = fn('runHeldColdRestore')
    expect(body).toContain('heldWorkspaceRestoreMode(')
    expect(body).toContain('await updateRestartLaunchPromise')
    expect(body).toContain('settingsReady()')
    // Claimed so a later switch to the workspace does not start a second one.
    expect(body).toMatch(/session\.coldRestoreStarted = true[\s\S]*await advanceRestoreSession\('cold', batch\)/)
    expect(body).toMatch(/if \(session\.coldRestoreStarted\) return/)
  })

  it('brings back only the live panes after an update restart, on screen or held', () => {
    // Both cold paths reach restoreAfterUpdate, and it filters for both: the
    // workspace on screen no longer takes its put-away panes back.
    expect(fn('runHeldColdRestore')).toContain("await advanceRestoreSession('cold', batch)")
    expect(fn('advanceRestoreSession')).toContain('await restoreAfterUpdate(session)')
    const body = fn('restoreAfterUpdate')
    expect(body).not.toContain('liveOnly')
    // Only the live placeholders are rows to resume; the others are not
    // started, and are reported as not open with "open all" (12-22, a Windows
    // host's update left 4 of 11 panes out of the report with no word).
    expect(body).toContain('const pendingIds = pendingRestorePaneIds(panes.value, workspacePath)')
    expect(body).toMatch(/const liveIds = updateRestartPendingIds\(pendingIds, \{\s*liveAtLastLaunchIds:/)
    expect(body).toContain('const rows = new Map(liveIds.map(')
    expect(body).toContain('wasLiveAtLastLaunch(')
    expect(body).toMatch(/pendingIds\.filter\(\(id\) => !rows\.has\(id\)\)/)
    expect(body).toMatch(/void resumeAfterUpdate\(workspacePath, rows, ids, onScreen, job, \{ skipped, openAll \}\)/)
    const report = fn('resumeAfterUpdate')
    expect(report).toContain('report.push({ name, manual: false, outcome: null, running: false, unopened: true })')
    expect(report).toContain('...(extra.openAll ? { action: extra.openAll } : {})')
    // "Open all" resumes through the same gated batch, once, without a second chat report.
    const openAll = fn('openUpdateRestartSkipped')
    expect(openAll).toContain('await resumeAfterUpdate(workspacePath, rows, ids, onScreen, job, { notifyBackend: false })')
    expect(openAll).toContain('updateRestartOpenAllStarted.has(key)')
  })

  it('restores held workspaces one after another, so the ceilings stay per batch', () => {
    const body = fn('queueHeldColdRestore')
    expect(body).toMatch(/heldColdRestoreChain = heldColdRestoreChain\s*\.then\(\(\) => runHeldColdRestore\(path, batch\)\)/)
  })

  it('brings panes back after an update in staged batches, the working ones first', () => {
    // 12-16: 64 panes resumed within a minute (load 7 → 26). Each window's
    // workspaces share one gate, a slot is held until the CLI is up, and the
    // held-workspace chain does not wait for the batches, so every workspace's
    // working panes join the queue ahead of the idle ones.
    const restore = fn('restoreAfterUpdate')
    expect(restore).toMatch(/void resumeAfterUpdate\(/)
    expect(restore).not.toContain('runWithConcurrency')
    const body = fn('resumeAfterUpdate')
    expect(body).toMatch(/updateRestartSlots\.acquire\(updateRestartPriority\(/)
    expect(body).toMatch(/waitUntil\(\(\) => updateRestartSettleOf\(newId\) !== 'pending',\s*UPDATE_RESTART_SLOT_HOLD_MS/)
    expect(body).toMatch(/finally \{\s*release\(\)/)
    expect(appSource).toMatch(/const updateRestartSlots = createPriorityGate\(\(\) =>\s*updateRestartConcurrency\(navigator\.hardwareConcurrency, getResumeConcurrency\(\)\)\)/)
  })

  it('shows what came back after an update as progress, not as an error', () => {
    // 12-16: "Navide was updated: 1/3 panes back" was an error toast, so it
    // reached the chat as "something went wrong" (app_error_unclear).
    const body = fn('resumeAfterUpdate')
    expect(body).toContain("type: outcome.failed.length ? 'info' : 'success'")
    expect(body).not.toMatch(/type: [^\n]*'error'/)
    // The chat's report waits for the workspaces still bringing panes back.
    expect(fn('restoreAfterUpdate')).toMatch(/sendQuiet\('app\.update_restart\.outcome', \{ workspace_path: workspacePath, pending: true \}\)/)
  })

  it('logs a held restore and an update restore', () => {
    expect(fn('runHeldColdRestore')).toMatch(/diagLog\(terminalPort, 'held-restore'/)
    expect(fn('restoreAfterUpdate')).toMatch(/diagLog\(terminalPort, 'update-restart'/)
  })

  // A detached group window does not go through the placeholder path at all:
  // its panes are spawned (resumed where the conversation exists) as soon as it
  // restores, whatever the scope. Pinned so a change there is a decision.
  it('keeps a detached window restoring its panes eagerly', () => {
    const body = fn('restoreWorkspacePanes')
    expect(body).toContain('const fullRestore = onlyGroupId === undefined && !isDetachedWindow')
    expect(body).toMatch(/if \(!fullRestore\) \{\s*await Promise\.all\(toRestore\.map\(async \(saved, restoreIdx\)/)
    expect(body).toContain('await spawnRestoredPane({')
  })
})
