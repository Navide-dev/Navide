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

describe('reload reattaches panes live in this launch', () => {
  it('reattaches them on the cold trigger before the restore decision is asked', () => {
    const body = fn('advanceRestoreSession')
    const live = body.indexOf('liveInThisLaunchIds(')
    expect(live).toBeGreaterThan(-1)
    expect(body.slice(live - 400, live)).toContain("trigger === 'cold'")
    expect(body).toContain('CURRENT_LAUNCH_ID_SETTING_KEY')
    expect(body).toMatch(/realizeRestoredPane\(id, true, \{ liveReattach: true \}\)/)
    expect(live).toBeLessThan(body.indexOf('restoreSessionDecision('))
  })

  it('a live reattach resumes regardless of the session decision and probe', () => {
    const body = fn('performRealizeRestoredPane')
    expect(body).toMatch(/opts\?\.liveReattach\s*\n?\s*\? 'resume'/)
    expect(body).toMatch(/const canResume = opts\?\.liveReattach && sessionId\s*\n?\s*\? true/)
  })
})
