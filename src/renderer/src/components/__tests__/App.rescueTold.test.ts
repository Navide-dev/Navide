// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// 12-17: a pane reclaimed and woken came back on the resume menu under a new
// id and was told again each time; a rescue pressed in a chat, or a stalled
// window, also dropped what the watch had told. These parse the source (App.vue
// is not practical to mount): every notice the watch sends on its own goes
// through rescueTellDue, keyed by workspace and name. The rule itself is unit
// tested in lib/__tests__/paneRescue.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(startMarker: string, endMarker: string): string {
  const start = appSource.indexOf(startMarker)
  expect(start, `${startMarker} should exist`).toBeGreaterThan(-1)
  const end = appSource.indexOf(endMarker, start + startMarker.length)
  expect(end, `${endMarker} should exist after ${startMarker}`).toBeGreaterThan(-1)
  return appSource.slice(start, end)
}

describe('the rescue watch tells a finding once per pane, not once per pane id', () => {
  const sweep = block('async function sweepPanesForRescue(): Promise<void> {', '\n/** A pane as rescueTold knows it')

  it('sends every notice of its own through rescueTellDue', () => {
    const records = sweep.match(/recordPaneRescue\(pane, rescueOutcome\(row, false, [^)]*\), 'auto'\)/g) ?? []
    expect(records).toHaveLength(3)
    const gated = sweep.match(/if \(rescueTellDue\(rescueTold, (?:rescueIdentity\(pane\)|who), [^\n]*\) \{\n\s*recordPaneRescue\(/g) ?? []
    expect(gated).toHaveLength(3)
  })

  it('keeps what it told across a stalled window and a rescue by hand', () => {
    expect(sweep).not.toContain('rescueTold.clear()')
    expect(block('function forgetRescueHistory(paneId: string): void {', '\n}')).not.toContain('rescueTold')
  })

  it('knows a pane by its workspace and name', () => {
    expect(appSource).toContain('return `${pane.workspacePath}\\u0000${paneRescueName(pane)}`')
  })
})
