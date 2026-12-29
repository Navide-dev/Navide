// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Reads the source like the other App.*.test.ts files: mounting App starts
// its backend and terminal lifecycles. The backend half is pinned in
// backend/tests/test_mcp_rebuild_pane.py.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(start: string, end: string): string {
  const at = appSource.indexOf(start)
  expect(at, start).toBeGreaterThan(-1)
  return appSource.slice(at, appSource.indexOf(end, at))
}

const action = block("registerCommand('ui.pane.rebuild'", '\n})\n')
const one = block('async function rebuildPaneForAgent(', '\n}\n')

describe('ui.pane.rebuild (cli_rebuild_pane)', () => {
  it('rebuilds through the toolbar path on the named pane, never the focused one', () => {
    expect(one).toContain("await rebuildPaneViaResume(paneId, { suppressBusyToast: true, tellStopped: true, forceWhenRunning: opts.force, byUser: opts.byUser, reopenReason: 'agent-rebuild', onReplaced })")
    expect(action).not.toContain('effectiveFocusPaneId')
    expect(one).not.toContain('effectiveFocusPaneId')
    expect(one).not.toContain('focusPane')
  })

  it('refuses a pane on a prompt or at work unless forced, before any rebuild', () => {
    const guard = one.indexOf('if (!opts.force) {')
    expect(guard).toBeGreaterThan(-1)
    expect(one).toContain("if (display === 'awaiting') return refuse('pane-awaiting', status)")
    expect(one).toContain("return refuse('pane-busy', status)")
    expect(guard).toBeLessThan(one.indexOf('rebuildPaneViaResume('))
  })

  it('suppresses every dialog and toast: a busy answer is a row, not a confirm', () => {
    expect(one).toContain('suppressBusyToast: true')
    expect(action).not.toContain('confirm')
    expect(one).not.toContain('confirm')
  })

  it('answers each pane with ok, rebuilt, its new id and the resumed session', () => {
    expect(one).toContain('newPaneId = id')
    expect(one).toContain('const sessionId = paneResumeSessionId(pane)')
    expect(one).toContain('...(newPaneId ? { newPaneId } : {})')
    expect(one).toContain('...(sessionId ? { resumedSessionId: sessionId } : {})')
    expect(one).toContain("return refuse('unknown-pane-id')")
    expect(one).toContain("return refuse('pane-not-open')")
  })

  it('filters by error, exited or account mismatch, and hands a mismatched pane to the account handling', () => {
    expect(one).toContain("const status = mismatch ? 'account_mismatch' : raw === 'error' || raw === 'exited' ? raw : display")
    expect(one).toContain("return refuse('status-not-matched', status)")
    expect(one).toContain('const mismatch = rebuildAccountMismatch.is(paneId)')
    // A mismatched pane is on the CLI's prompt: it goes to the account handling
    // before the busy guard, never through a rebuild.
    const handOff = one.indexOf('await rebuildAccountMismatch.resolve(paneId)')
    expect(handOff).toBeGreaterThan(-1)
    expect(handOff).toBeLessThan(one.indexOf('if (!opts.force) {'))
    expect(one).toContain("if (!settled.ok) return refuse(settled.reason ?? 'account-mismatch-unresolved', status)")
    expect(action).toContain("rows.filter((r) => r.reason !== 'status-not-matched')")
  })

  it('runs a batch a few at a time and skips the excluded caller', () => {
    expect(appSource).toContain('const PANE_REBUILD_CONCURRENCY = 3')
    expect(action).toContain('Math.min(PANE_REBUILD_CONCURRENCY, queue.length)')
    expect(action).toContain('const queue = ids.filter((id) => !excluded.has(id))')
  })
})
