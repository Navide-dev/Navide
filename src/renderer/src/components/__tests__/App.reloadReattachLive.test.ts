// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// A window reload rebuilds every pane as a cold-restore placeholder, but the
// backend (and every CLI in it) kept running. Placeholders whose CLI is live in
// THIS launch must reattach whatever the restore scope or resume behavior says;
// only the scope pick used to run, so after a relaunch-restored window was
// reloaded its live panes sat as "Click to resume" and parked every message.
// The pick is unit-tested in resumeBehavior.test.ts; App.vue cannot be mounted,
// so its wiring is asserted against the source like the other App.*.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function fn(name: string): string {
  const start = appSource.search(new RegExp(`function ${name}\\(`))
  expect(start).toBeGreaterThan(-1)
  const end = appSource.indexOf('\n}\n', start)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

describe('a window reload takes back only the CLIs still running', () => {
  it('on a reload it reattaches live panes and returns before any scope pick', () => {
    const body = fn('advanceRestoreSession')
    const reload = body.indexOf('noteColdRestore(')
    expect(reload).toBeGreaterThan(-1)
    expect(body.slice(reload - 900, reload)).toContain("trigger === 'cold'")
    expect(body).toContain('CURRENT_LAUNCH_ID_SETTING_KEY')
    // The launch id is only current once the settings cache has reconciled
    // with the backend: the boot snapshot predates the backend's rotation, so
    // reading it earlier recorded the previous (or no) launch and the next
    // reload never matched.
    const ready = body.indexOf('await settingsReady()')
    expect(ready).toBeGreaterThan(-1)
    expect(ready).toBeLessThan(reload)
    const branch = body.slice(reload, body.indexOf('restoreSessionDecision('))
    // The scope pick, the interrupted-pane resume and the modal all come after
    // this early return: a reload never opens a true placeholder.
    expect(branch).toMatch(/await reattachLivePanes\(session\.workspacePath\)\s*\n\s*return/)
  })

  it('asks the backend which placeholder owns which live PTY, then reattaches only those', () => {
    const body = fn('reattachLivePanes')
    expect(body).toContain('liveReattachCandidates(')
    expect(body).toContain("'terminal.alive'")
    expect(body).toMatch(/panes: candidates\.map\(/)
    expect(body).toMatch(/realizeRestoredPane\(paneId, true, \{ liveReattach: true, livePtyId: ptyId \}\)/)
    expect(body.indexOf("'terminal.alive'")).toBeLessThan(body.indexOf('realizeRestoredPane('))
  })

  it('a live reattach is reattach-only: it never starts a CLI of its own', () => {
    const body = fn('performRealizeRestoredPane')
    expect(body).toMatch(/opts\?\.liveReattach\s*\n?\s*\? 'resume'/)
    expect(body).toMatch(/const canResume = opts\?\.liveReattach && sessionId\s*\n?\s*\? true/)
    expect(body).toMatch(/reattachOnly: opts\?\.liveReattach/)
    expect(body).toMatch(/reattachPtyId: opts\?\.livePtyId/)
    expect(fn('spawnRestoredPane')).toContain('reattachOnly: opts.reattachOnly')
    expect(fn('spawnPane')).toMatch(/reattachOnly: opts\.reattachOnly/)
    expect(fn('spawnRestoredPane')).toContain('reattachPtyId: opts.reattachPtyId')
    expect(fn('spawnPane')).toMatch(/reattachPtyId: opts\.reattachPtyId/)
  })

  it('a workspace first opened empty in this page still counts its reload', () => {
    // A brand-new workspace has no project, so no cold restore runs when it
    // first opens and nothing recorded the launch: the first reload then read
    // as a first open, and only the pane realized by focus came back (VM r4,
    // Linux and macOS). A CLI started fresh in this page records it instead.
    const body = fn('spawnPane')
    const note = body.indexOf('noteFreshSpawn(opts.workspacePath)')
    expect(note).toBeGreaterThan(-1)
    // A restore realize (it carries the placeholder's former id) must not:
    // on a reload the focused pane realizes before the cold restore decides.
    expect(body.slice(note - 200, note)).toContain('!opts.formerPaneIds?.length')
    const helper = fn('noteFreshSpawn')
    expect(helper).toContain('spawnedFreshThisPage.add(workspacePath)')
    expect(helper).toContain('noteColdRestore(')
    expect(helper).toContain('CURRENT_LAUNCH_ID_SETTING_KEY')
    // Closing and reopening that workspace in the same page is not a reload.
    expect(fn('advanceRestoreSession')).toMatch(
      /const firstThisPage = !coldRestoredThisPage\.has\(session\.workspacePath\) &&\s*!spawnedFreshThisPage\.has\(session\.workspacePath\)/,
    )
  })
})
