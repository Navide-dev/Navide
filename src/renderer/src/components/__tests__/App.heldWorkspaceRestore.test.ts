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
    // The report is built from these rows, so a filtered-out placeholder is
    // neither resumed nor counted as one that did not come back.
    expect(body).toMatch(/const rows = new Map\(updateRestartPendingIds\(pendingRestorePaneIds\(panes\.value, workspacePath\), \{\s*liveAtLastLaunchIds:/)
    expect(body).toContain('wasLiveAtLastLaunch(')
  })

  it('brings back only the interrupted panes of a held workspace, under the cold restore ceiling', () => {
    const body = fn('runHeldColdRestore')
    expect(body).toContain('const interrupted = heldInterruptedTargets(path)')
    expect(body).toContain('interrupted: interrupted.length > 0')
    expect(body).toMatch(/if \(mode === 'interrupted'\) \{[\s\S]*await runWithConcurrency\(interrupted, COLD_RESTORE_STARTING_LIMIT, realizeRestoredPaneSettled\)\s*return\s*\}/)
    // Not claimed: the switch still runs the workspace's own restore for the rest.
    expect(body.indexOf("if (mode === 'interrupted')")).toBeLessThan(body.indexOf('session.coldRestoreStarted = true'))
    const pick = fn('heldInterruptedTargets')
    expect(pick).toContain('normalizeResumeInterruptedOnLaunch(settingsGet(RESUME_INTERRUPTED_ON_LAUNCH_SETTING_KEY, true))')
    expect(pick).toContain('pendingRestorePaneIds(panes.value, workspacePath)')
    expect(pick).toContain('?.interruptedAtLaunch && !restoreOpensOnlyOnRequest(id)')
    expect(pick).toContain('.slice(0, INTERRUPTED_RESUME_LIMIT)')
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
