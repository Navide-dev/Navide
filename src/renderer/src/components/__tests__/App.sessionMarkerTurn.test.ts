// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Mounting App starts backend/terminal/settings lifecycles, so — like the other
// App.*.test.ts files — these assert against the source text. The decision
// itself is unit-tested in lib/__tests__/sessionMarkerTurn.test.ts; what is
// checked here is the wiring, i.e. that the marker gate is actually armed by
// the bootstrap and that every side effect it is supposed to drop consults it.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

// Matched as a pattern, not a literal line: the call's arguments have been
// wrapped across lines before, and reflowing them is not a behaviour change.
// What is owned here is that the idle timestamp is recorded for THIS pane.
const RECORD_TURN_COMPLETE = /recordTurnComplete\(\s*paneTurnCompleteAt,\s*ev\.pane_id\b/

function fnBody(header: string): string {
  const start = appSource.indexOf(header)
  expect(start).toBeGreaterThan(-1)
  const end = appSource.indexOf('\n}\n', start)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

function activityHandler(): string {
  const start = appSource.indexOf("backend.on('agent.activity'")
  expect(start).toBeGreaterThan(-1)
  const end = appSource.indexOf('backend.on(', start + 1)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

describe('session-marker gate wiring', () => {
  it('the bootstrap arms the gate only after the marker was actually sent', () => {
    const body = fnBody('async function sendSessionMarkerBootstrap(')
    expect(body).toContain('pane.markerReplyPending = true')
    // Armed after the Enter that submits the marker, never on an early return.
    expect(body.indexOf("data: '\\r'")).toBeLessThan(body.indexOf('pane.markerReplyPending = true'))
  })

  it('the bootstrap holds for a keystroke-swallowing dialog before it pastes', () => {
    const body = fnBody('async function sendSessionMarkerBootstrap(')
    const hold = body.indexOf('paneScreenBlocked(pane.id)')
    const paste = body.indexOf('BRACKETED_PASTE_START + markerText')
    expect(hold).toBeGreaterThan(-1)
    // Checked after the CLI settled (a dialog is part of its first screen)
    // and before anything is typed; an unanswered dialog means no marker,
    // never a marker pasted into the dialog.
    expect(body.indexOf('await waitForQuiet(pane.id, 1000, 8000)')).toBeLessThan(hold)
    expect(hold).toBeLessThan(paste)
    const held = body.slice(hold, paste)
    expect(held).toContain('waitForBlockingDialogClear(pane.id, BLOCKING_DIALOG_TIMEOUT_MS)')
    expect(held).toContain('return false')
    // Answering the dialog redraws the screen: settle again before the paste.
    expect(held.indexOf('waitForBlockingDialogClear')).toBeLessThan(held.lastIndexOf('await waitForQuiet(pane.id, 1000, 8000)'))
  })

  it('the hold never answers the dialog on the user\'s behalf', () => {
    const body = fnBody('async function waitForBlockingDialogClear(')
    expect(body).not.toContain('terminal.input')
    expect(body).not.toContain("'\\r'")
  })

  it('a fresh restore types the marker like a manual spawn does', () => {
    // A restart that cannot resume (no session id, or the user chose fresh)
    // opens a NEW conversation; only this path used to leave it unmarked, so
    // the pane could never be resumed again after the next restart.
    const body = fnBody('async function performRealizeRestoredPane(')
    const resumeBranch = body.indexOf('if (isResume) {')
    const send = body.indexOf('void sendSessionMarkerBootstrap(fresh')
    expect(resumeBranch).toBeGreaterThan(-1)
    expect(send).toBeGreaterThan(resumeBranch)
    const gate = body.slice(resumeBranch, send)
    // Only the non-resume branch, and the same gate onManualSpawn applies.
    expect(gate).toContain('} else {')
    expect(gate).toContain('fresh.sessionMarker')
    expect(gate).toContain('!fresh.roleKey && !fresh.kickoffPrompt')
    expect(gate).toContain("fresh.agentKey !== 'terminal'")
  })

  it('the activity handler consults the gate and disarms it', () => {
    const body = activityHandler()
    expect(body).toContain('markerTurnActionFor(ev)')
    expect(body).toContain('markerPane.markerReplyPending = undefined')
    expect(body).toContain("markerReply = action === 'suppress'")
  })

  it('a marker reply never chimes done, names the pane, or carries MSG blocks', () => {
    const body = activityHandler()
    // Matched loosely: what this test owns is that `markerReply` guards the
    // chime, not which other conditions share the same `if`.
    expect(body).toMatch(/if \(!markerReply[^)]*\) scheduleDoneNotify\(/)
    expect(body).toContain("onTurnCompleteForMessaging(ev.pane_id, markerReply ? '' : (ev.text ?? '')")
    const fallback = body.slice(body.indexOf('Auto-name fallback'))
    expect(fallback).toContain('!markerReply')
  })

  it('keeps the bookkeeping a real idle pane still needs', () => {
    const body = activityHandler()
    // The pane genuinely went idle, so the badge and the turn timestamp must
    // stay truthful — only the user-facing effects are dropped.
    expect(body).toMatch(RECORD_TURN_COMPLETE)
    expect(body).toContain('markTurnComplete?.(ev.output_backlog_bytes ?? 0)')
    // Not "appears somewhere in a 360-line handler": the enclosing conditions
    // are what this owns. Everything between the turn_complete branch and the
    // call has to be the superseded check and nothing else — a marker guard
    // spelled `if (!markerReply && !ev.superseded)` satisfied every loose form
    // of this assertion while doing the exact thing it forbids.
    const turnComplete = body.slice(body.indexOf("if (ev.event_type === 'turn_complete') {"))
    const upToRecord = turnComplete.slice(0, turnComplete.search(RECORD_TURN_COMPLETE))
    expect(upToRecord, 'a marker guard on the turn timestamp').not.toContain('markerReply')
    expect(upToRecord.trimEnd().endsWith('if (!ev.superseded) {')).toBe(true)
    // The badge reset is unguarded entirely — the pane really did go idle.
    const upToBadge = turnComplete.slice(0, turnComplete.indexOf('markTurnComplete?.(ev.output_backlog_bytes ?? 0)'))
    expect(upToBadge.slice(upToBadge.lastIndexOf('\n'))).not.toContain('markerReply')
  })
})
