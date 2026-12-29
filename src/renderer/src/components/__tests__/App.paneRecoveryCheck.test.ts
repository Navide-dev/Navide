// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// G4 (plan 0-2-55_72703f): 12-09 03:45 a switch left ~50 panes on Claude's
// account dialog for six hours and nothing looked. Source-read like the other
// App.*.test.ts files; the judgement is pinned in
// lib/__tests__/paneRecoveryCheck.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(start: string, end: string): string {
  const at = appSource.indexOf(start)
  expect(at, start).toBeGreaterThan(-1)
  return appSource.slice(at, appSource.indexOf(end, at))
}

const profilesChanged = block("backend.on('cli_profiles.changed'", '\n})\n')
const settled = block('function onQueuedAccountSwitchSettled(', '\n}\n')
const committed = block('onSwitchCommitted: (ev: QuotaCommitEvent) => {', '\n  },\n')
const ptyLost = block('async function flushPtyLostResumes(', '\n}\n')
const workspace = block('      coldRestoreBatch &&', '\n  }\n')
const run = block('async function checkRecoveredPanes(', '\n}\n')
const report = block('function reportUnrecoveredPanes(', '\n}\n')
const remedy = block('async function remedyPane(', '\n}\n')

describe('every switch, restore and backend restart is followed by a pane check', () => {
  it('after an account switch, forced, hot or by failover', () => {
    expect(profilesChanged).toContain("schedulePaneRecoveryCheck('switch', { agentKey: restartKey, bulk: true })")
    expect(profilesChanged).toContain("schedulePaneRecoveryCheck('switch', { agentKey: ev.agent_key, bulk: true })")
    expect(committed).toContain("schedulePaneRecoveryCheck('switch', { agentKey: ev.agentKey, bulk: true })")
  })

  // 03:52 switch 17 settled stale and nobody followed it.
  it('after a queued switch settles, whatever its outcome', () => {
    expect(settled).toContain("schedulePaneRecoveryCheck('switch', { agentKey: ctx.vendor || undefined, bulk })")
    expect(settled.indexOf('schedulePaneRecoveryCheck(')).toBeLessThan(settled.indexOf('if (!requestId) return'))
  })

  it('after a backend restart, on the panes it brought back', () => {
    expect(ptyLost).toContain("schedulePaneRecoveryCheck('backend-restart', { paneIds: replacedIds.values() })")
  })

  // 12-26 aff7063d4796: a pane with a background command stayed on the spent
  // account, and the backend had closed its run.
  it('after a move to the account in use that left panes behind', () => {
    const moved = block('  announceFolderLogin: (name, stayed) => {', '\n  },\n')
    expect(moved).toContain("if (stayed > 0) schedulePaneRecoveryCheck('switch', { agentKey: FOLLOW_SWITCH_AGENT, bulk: true })")
    // Before any pane is closed, or one that failed to reopen reads as dead before.
    const reopen = block('  reopen: (paneId, profileId, offLimitMenu = true) => {', '\n  announce: (')
    expect(reopen.indexOf('if (!profileId) noteAccountSwitchStart(FOLLOW_SWITCH_AGENT)')).toBeGreaterThan(-1)
    expect(reopen.indexOf('noteAccountSwitchStart')).toBeLessThan(reopen.indexOf('reopenOnKey'))
  })

  it('after the app restores its panes', () => {
    expect(workspace).toContain("schedulePaneRecoveryCheck('restore')")
  })
})

describe('the check', () => {
  it('remedies once, looks again, and reports what is left', () => {
    expect(run).toContain('remediesFor(row.problems)')
    expect(run.indexOf('await sleep(PANE_RECHECK_MS)')).toBeGreaterThan(run.indexOf('remedyPane('))
    expect(run).toContain('void reportUnrecoveredPanes(left)')
  })

  it('answers the dialog, leaves the menu, reopens a dead CLI and moves the queue', () => {
    expect(remedy).toContain('resolvePaneAccountMismatch(paneId, true)')
    expect(remedy).toContain('leaveLimitMenuAfterSwitch(paneId, !pane.loopActive)')
    expect(remedy).toContain('rebuildPaneViaResume(paneId, {')
    expect(remedy).toContain('messaging.pump()')
    // A pane at work is never cut off to be checked.
    expect(remedy).not.toContain('forceWhenRunning')
  })

  it('tells the user in the window and in the bound chats, naming the panes', () => {
    expect(report).toContain("notifyRestore.toast(`${title}\\n${list}`, { type: 'error' })")
    expect(report).toContain("sysNotify.notifyPaneState(rows[0].pane.id, 'attention', title, list)")
    expect(report).toContain("sendQuiet('panes.recovery_failed', { text: `${title}\\n${list}`, workspace_path: workspacePath, ...(closedPaneId ? { closed_pane_id: closedPaneId } : {}) })")
    expect(report).toContain("workspacePath = currentWorkspace.value ?? ''")
  })
})

describe('what was dead before a switch', () => {
  it('is read when the switch began, not when its check runs', () => {
    for (const start of [
      'async function agentAccountSwitch(',
      'async function agentPaneAccountSwitch(',
    ]) expect(block(start, '\n}\n')).toContain('noteAccountSwitchStart(')
    expect(profilesChanged).toContain('noteAccountSwitchStart(ev.agent_key)')
    expect(committed).toContain('noteAccountSwitchStart(ev.agentKey)')
    const schedule = block('function schedulePaneRecoveryCheck(', '\n}\n')
    expect(schedule).toContain('deadBeforeSwitch(switchSnapshots, opts.agentKey, deadPaneIds(), Date.now())')
  })
})

