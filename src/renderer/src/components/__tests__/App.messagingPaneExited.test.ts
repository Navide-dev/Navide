// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// The messaging queue fails what it holds for a pane whose CLI has exited
// (useAgentMessaging's paneExited dep; behaviour tested in
// useAgentMessagingExitedTarget.test.ts). App.vue supplies the judgement; it
// cannot be mounted by the suite, so the wiring is asserted against the source.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

describe('App messaging deps — paneExited', () => {
  it('is supplied to configureMessaging', () => {
    const start = appSource.indexOf('messaging.configureMessaging({')
    expect(start).toBeGreaterThan(-1)
    const body = appSource.slice(start, appSource.indexOf('\n  })\n', start))
    const dep = body.slice(body.indexOf('paneExited: (paneId) => {'))
    expect(body).toContain('paneExited: (paneId) => {')
    // A restore placeholder and an ACP pane are never exited: a placeholder's
    // queue waits for it to be opened.
    expect(dep).toContain('acp.owns(paneId) || !panes.value.find((p) => p.id === paneId)?.realized')
    expect(dep).toContain("return status === 'exited' || status === 'error'")
  })
})
