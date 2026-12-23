// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// App.vue mounts backend/terminal/onboarding lifecycles, so it isn't practical
// to mount it here (same reasoning as App.interruptCommand.test.ts). These
// parse the source instead, guarding the wiring of ui.pane.reclaim — the MCP
// entry point to the status bar's "reclaim now". The guard itself is unit
// tested in lib/__tests__/idleReclaim.test.ts and the argument and reason
// helpers in lib/__tests__/paneReclaimRequest.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(startMarker: string, endMarker: string): string {
  const start = appSource.indexOf(startMarker)
  expect(start, `${startMarker} should exist`).toBeGreaterThan(-1)
  const end = appSource.indexOf(endMarker, start + startMarker.length)
  expect(end, `${endMarker} should exist after ${startMarker}`).toBeGreaterThan(-1)
  return appSource.slice(start, end)
}

describe('reclaimPanesNow', () => {
  const fn = block(
    'async function reclaimPanesNow(',
    '\n/** The reclaimable count per workspace',
  )

  it('keeps its existing callers on the same signature and guards', () => {
    expect(fn).toContain("async function reclaimPanesNow(paneIds?: string[], named = false, outcome?: ReclaimOutcome, source?: ReclaimRetroSource, force: boolean | 'chat' = false): Promise<number> {")
    expect(fn).toContain('namedReclaimBlockedBy(reclaimCandidate(pane), Date.now())')
    expect(fn).toContain('reclaimBlockedBy(reclaimCandidate(pane), RECLAIM_NOW_THRESHOLD_MS, Date.now())')
  })

  it('reports each refusal and each reclaim to a caller that asks', () => {
    expect(fn).toContain("outcome?.refused.push({ paneId, reason: 'not-found' })")
    expect(fn).toContain('outcome?.refused.push({ paneId, reason: blocked })')
    expect(fn).toContain('outcome?.reclaimed.push(paneId)')
  })

  it('says a pane gone after its kill went, not that it was never there', () => {
    // reclaimIdlePane answers false once onKill has run and the pane left the
    // list: the CLI is dead, so 'not-found' would tell the caller nothing happened.
    expect(fn).toContain("outcome?.refused.push({ paneId, reason: 'gone-after-kill' })")
    expect(fn).not.toMatch(/reclaimIdlePane\(paneId\)[^]*?reason: 'not-found'/)
  })

  it('keeps earlier results when one pane throws, for a caller collecting them', () => {
    expect(fn).toContain("outcome.refused.push({ paneId, reason: 'error', message: err instanceof Error ? err.message : String(err) })")
    // Callers that pass no outcome still see the throw, as before.
    expect(fn).toMatch(/if \(!outcome\) throw err/)
  })

  it('asks for a retrospective only with a source, and judges the pane again after it', () => {
    expect(fn).toContain('retroBeforeReclaim(backend, pane.workspacePath, paneId, source)')
    expect(fn).toContain('outcome?.refused.push({ paneId, reason: again })')
  })
})

describe('ui.pane.reclaim wiring', () => {
  const cmd = block(
    "registerCommand('ui.pane.reclaim', async (args) => {",
    '\nregisterCommand(',
  )

  it('demands a pane id and says where one comes from', () => {
    expect(cmd).toContain('reclaimRequestPaneIds(args)')
    expect(cmd).toContain("throw new Error(missingPaneIdMessage('ui.pane.reclaim', args, true))")
  })

  it('goes through the status bar path with its guards, focus included', () => {
    // `named` stays false: the focused-pane guard is part of what the status
    // bar refuses, and an agent naming a pane is not the user picking it.
    expect(cmd).toContain("await reclaimPanesNow(ids, false, outcome, 'agent')")
    expect(cmd).not.toContain('reclaimIdlePane(')
  })

  it('forces only on an explicit force flag, with the forced guard and no retrospective', () => {
    // The backend stopping a webhook run whose pane is still on a prompt.
    expect(cmd).toContain('?.force')
    expect(cmd).toContain('if (force === true) {')
    expect(cmd).toContain('await reclaimPanesNow(ids, false, outcome, undefined, true)')
    expect(block('async function reclaimPanesNow(', '\n/** The reclaimable count per workspace')).toContain('forcedReclaimBlockedBy(reclaimCandidate(pane), Date.now())')
  })

  it('a chat\'s "Reclaim anyway" (force "chat") takes the narrower guard and no retrospective', () => {
    expect(cmd).toContain("} else if (force === 'chat') {")
    expect(cmd).toContain("await reclaimPanesNow(ids, false, outcome, undefined, 'chat')")
    const fn = block('async function reclaimPanesNow(', '\n/** The reclaimable count per workspace')
    expect(fn).toContain("force === 'chat'\n      ? chatForcedReclaimBlockedBy(reclaimCandidate(pane), Date.now())")
  })

  it('answers which panes went and why the others stayed', () => {
    expect(cmd).toContain('reclaimed: outcome.reclaimed')
    expect(cmd).toContain('reclaimRefusalReason(r.reason)')
    expect(cmd).toContain('r.message')
  })

  // 0.2.55 B5: a not-idle refusal says whether the pane is busy or its finished
  // turn's output is still arriving.
  it('adds the output timing to a not-idle refusal only', () => {
    expect(cmd).toContain("...(r.reason === 'not-idle' ? notIdleOutputTiming(r.paneId) : {})")
    const timing = block('function notIdleOutputTiming(', '\n}\n')
    expect(timing).toContain('paneRefs[paneId]?.turnEndOutputStats?.()')
    expect(timing).toContain('output_after_turn_end_ms: stats?.outputAfterTurnEndMs ?? null')
    expect(timing).toContain('last_clean_age_ms: stats?.lastCleanAgeMs ?? null')
    // 0.2.57: and whether that output was only the CLI's working spinner.
    expect(timing).toContain('last_output_spinner: stats?.lastOutputSpinner ?? null')
    expect(cmd).toContain("r.reason === 'not-idle' && notIdleOutputTiming(r.paneId).last_output_spinner")
    expect(cmd).toContain('its CLI is still drawing its working spinner')
  })
})

describe('the reclaim retrospective (S5b) stays out of the reclaim itself', () => {
  it('leaves reclaimIdlePane as it was: no retrospective inside the kill path', () => {
    const fn = block('async function reclaimIdlePane(paneId: string): Promise<boolean> {', '\n}\n')
    expect(fn).not.toContain('retroBeforeReclaim')
    expect(fn).toContain('await onKill(paneId, { markRemoved: false, keepInList: true, force: false })')
  })

  it('asks only from the agent, idle-sweep and pipeline paths; a click never waits', () => {
    expect(appSource.match(/retroBeforeReclaim\(/g)).toHaveLength(3)
    expect(appSource).toContain("retroBeforeReclaim(backend, pane.workspacePath, paneId, 'idle-sweep')")
    expect(appSource).toContain("retroBeforeReclaim(backend, pane.workspacePath, paneId, 'pipeline')")
    const withSource = appSource.match(/reclaimPanesNow\([^)]*'agent'\)/g) ?? []
    expect(withSource).toEqual(["reclaimPanesNow(ids, false, outcome, 'agent')"])
  })
})
