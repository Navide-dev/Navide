// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Source-scanned like the other App.*.test.ts files: App.vue cannot be mounted.
// 0.2.57: a message to a reclaimed pane opens it — cli_send (ui.pane.open with
// `throttle`), an MSG block naming one pane, and an Ask several answerer — all
// through one function. Many such messages at once must not start every CLI together.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function handler(name: string): string {
  const at = appSource.indexOf(`registerCommand('${name}'`)
  if (at < 0) throw new Error(`${name} not found`)
  const end = appSource.indexOf('\nregisterCommand(', at + 1)
  return appSource.slice(at, end)
}

function body(name: string): string {
  const pat = `async function ${name}(`
  const at = appSource.indexOf(pat)
  if (at < 0) throw new Error(`${name} not found`)
  const next = /\n(?:async )?function \w+|\nregisterCommand\(/.exec(appSource.slice(at + pat.length))
  return appSource.slice(at, at + pat.length + (next ? next.index : 4000))
}

describe("a message's open waits for a starting slot", () => {
  it('shares one pool with a cold restore, capped at the cold-restore starting limit', () => {
    expect(appSource).toContain('const startingSlots = createStartingSlots(COLD_RESTORE_STARTING_LIMIT)')
    expect(appSource.match(/createStartingSlots\(/g)).toHaveLength(1)
    // A cold restore's pane (and a relaunch retry, and a resume in place) takes its
    // slot from the same pool, held until its prep settles.
    const settled = body('realizeRestoredPaneSettled')
    expect(settled).toMatch(/const release = await startingSlots\.acquire\(\)\s*try \{/)
    expect(settled.indexOf('startingSlots.acquire()')).toBeLessThan(settled.indexOf('await realizeRestoredPane('))
    expect(settled).toMatch(/await waitForPanePrepSettled\(newId\)[\s\S]*\} finally \{\s*release\(\)/)
  })

  it('takes a slot before the restore starts, unless it joins one under way', () => {
    const open = body('openPlaceholderForMessage')
    expect(open).toContain('restoringPanePromises.has(paneId) ? null : await startingSlots.acquire()')
    expect(open.indexOf('startingSlots.acquire()')).toBeLessThan(open.indexOf('await realizeRestoredPane('))
  })

  it('holds the slot until the opened pane settles, and frees it on every other way out', () => {
    const open = body('openPlaceholderForMessage')
    expect(open).toContain('if (opened?.realized) void waitForPanePrepSettled(opened.id).finally(release)')
    expect(open).toMatch(/else release\(\)/)
    expect(open).toMatch(/catch \(err\) \{\s*release\?\.\(\)\s*throw err/)
  })

  it('is what ui.pane.open runs for a throttled open', () => {
    const open = handler('ui.pane.open')
    expect(open).toMatch(/if \(throttle === true\) \{\s*const woke = await openPlaceholderForMessage\(paneId, required, byUser === true\)/)
  })
})

describe('an Ask several answerer that was reclaimed', () => {
  const dispatch = body('dispatchAnswerRun')

  it('is opened through the same function', () => {
    expect(dispatch).toContain('await openPlaceholderForMessage(paneId)')
  })

  it('starts its time limit only once the open is decided', () => {
    // messageSettled reads the clock when called: called after the open, the wait
    // for a starting slot is not charged against the answerer.
    const open = dispatch.indexOf('await openPlaceholderForMessage(paneId)')
    const settle = dispatch.indexOf('await messageSettled(msg.id, limitMs)')
    expect(open).toBeGreaterThan(0)
    expect(settle).toBeGreaterThan(open)
  })

  it('is armed under the id the opened pane is known by', () => {
    expect(dispatch).toContain('armAnswer(run, cand.id, paneId)')
    expect(dispatch).not.toContain('armAnswer(run, cand.id, cand.pane_id)')
  })

  it('has its question queued before the open, so the open moves it along', () => {
    expect(dispatch.indexOf('messaging.sendMessage(sender, to, run.task')).toBeLessThan(
      dispatch.indexOf('await openPlaceholderForMessage(paneId)'),
    )
  })
})
