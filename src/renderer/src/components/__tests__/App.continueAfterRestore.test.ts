// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// The App.vue half of the continue-after-restore affordance: who lights the
// flag, who puts it out, and what the button actually sends. A restored CLI has
// its transcript back but is parked at the prompt — only a turn the last quit
// cut off is continued by itself (continueAfterUpdate) — so this is the way to
// hand the rest of the work back to it. App.vue cannot be mounted by this suite, so the wiring is asserted
// against the source the way the other App.*.test.ts files do; the visibility
// rules that CAN be executed live in TerminalPane.continueButton.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function fn(name: string): string {
  const start = appSource.indexOf(`function ${name}(`)
  expect(start).toBeGreaterThan(-1)
  const end = appSource.indexOf('\n}\n', start)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

describe('continueRestoredPane — the manual nudge', () => {
  it('passes the same typing gate as every other unsolicited injection', () => {
    // Half a typed line is lost just as easily to this button as to a delivered
    // message, so it cannot bypass the hold.
    const body = fn('continueRestoredPane')
    expect(body).toContain('messagingHoldKey(paneId) !== null')
  })

  it('takes the global injection slot around the write', () => {
    const body = fn('continueRestoredPane')
    expect(body).toContain('await acquireInjectionSlot()')
    expect(body).toContain('releaseInjectionSlot()')
  })

  it('sends the resume text the user configured, not a hardcoded string', () => {
    const body = fn('continueRestoredPane')
    expect(body).toContain('settingsGet(LOOP_RESUME_SETTING_KEY, DEFAULT_LOOP_RESUME)')
  })

  it('does not attach the loop done-marker instruction', () => {
    // This is a one-shot nudge with no watcher behind it. Asking the CLI to
    // emit <<LOOP_DONE>> would promise a loop that nobody is running.
    const body = fn('continueRestoredPane')
    expect(body).not.toContain('withLoopDoneInstruction')
  })

  it('refuses to run twice for the same pane while a write is in flight', () => {
    const body = fn('continueRestoredPane')
    expect(body).toContain('continueInFlight.has(paneId)')
    expect(body).toContain('continueInFlight.add(paneId)')
    expect(body).toContain('continueInFlight.delete(paneId)')
  })

  it('does nothing when the pane is not in the parked-after-resume state', () => {
    const body = fn('continueRestoredPane')
    expect(body).toContain('if (!pane?.resumeContinueAvailable) return')
  })

  it('brings the button back when the injection fails', () => {
    // injectPane clears the flag up front, so a failure has to restore it or the
    // only affordance for a stuck pane disappears on a dropped write.
    const body = fn('continueRestoredPane')
    expect(body).toMatch(/if \(!ok\) \{[\s\S]*pane\.resumeContinueAvailable = true/)
  })
})

describe('the flag lifecycle', () => {
  it('is lit only for a pane that came back with --resume', () => {
    const body = fn('performRealizeRestoredPane')
    expect(body).toMatch(/if \(isResume\) \{[\s\S]*resumeContinueAvailable = true/)
  })

  it('is lit for a pane the backend outage rebuilt behind the user', () => {
    // Same interruption, different cause: the PTY died mid-work and the pane was
    // resumed without anyone asking, so it too comes back parked.
    const body = fn('flushPtyLostResumes')
    expect(body).toContain('offerContinue: true')
  })

  it('is not offered for a rebuild the user asked for', () => {
    // ⌘R, the rebuild button, the account-switch batch and the post-install
    // relaunch are all deliberate actions; none of them needs a second one.
    // The three that DO offer it are rebuilds nobody asked for: the backend
    // outage (flushPtyLostResumes), the quota-failover switch that stopped
    // the pane at a turn boundary (quotaRestartPane) — that switch sends no
    // prompt or continue of its own, so the button is its only continuation —
    // and the API key takeover (reopenOnKey), which stops panes the same way.
    const calls = (appSource.match(/rebuildPaneViaResume\([^)]*\{[^}]*\}/gs) ?? []).filter(
      (c) => !c.includes('paneId: string') // drop the declaration itself
    )
    expect(calls.length).toBeGreaterThan(2)
    // F: the background retry of an interrupted pane is a fourth such rebuild.
    // G4: reopening a CLI found dead after a switch or restart is a fifth.
    expect(calls.filter((c) => c.includes('offerContinue'))).toHaveLength(5)
    expect(fn('retryInterruptedPane')).toContain('offerContinue: true')
    expect(fn('flushPtyLostResumes')).toContain('offerContinue: true')
    expect(fn('quotaRestartPane')).toContain('offerContinue: true')
    expect(fn('remedyPane')).toContain('offerContinue: true')
  })

  it('is put out by any injection reaching the prompt', () => {
    const body = fn('injectPane')
    expect(body).toContain('pane.resumeContinueAvailable = false')
  })

  it('is put out when the agent starts working on its own', () => {
    // A pane that woke up is no longer parked where the restore left it, even
    // if the button was never clicked.
    // The whole agent_active branch of the activity handler, not a fixed
    // prefix of it: the branch grew a turn-start stamp ahead of this line.
    const start = appSource.indexOf("ev.event_type === 'agent_active'")
    const activeBranch = appSource.slice(start, appSource.indexOf('\n  }\n', start))
    expect(activeBranch).toContain('resumeContinueAvailable = false')
  })

  it('is runtime-only — the backend pane record never learns about it', () => {
    // Persisting it would resurrect the button on every cold start, including
    // for panes the user had already answered.
    const record = readFileSync(
      resolve(process.cwd(), 'backend/agent_team_backend/projects.py'),
      'utf8'
    )
    expect(record).not.toContain('resume_continue')
    expect(record).not.toContain('resumeContinue')
  })

  it('is documented on ActivePane as not persisted', () => {
    const decl = appSource.indexOf('resumeContinueAvailable?: boolean')
    expect(decl).toBeGreaterThan(-1)
    const doc = appSource.slice(Math.max(0, decl - 500), decl)
    expect(doc).toContain('Not persisted')
  })
})

describe('a pane a relaunch resumed after its turn was cut off', () => {
  // The backend replays a recent transcript's tail when it starts, and the dead
  // turn's records have no turn end: stamped as live they held the pane
  // mid-turn, so Continue (here and in the Formatted view) sent nothing.
  const start = appSource.indexOf("ev.event_type === 'agent_active'")
  const activeBranch = appSource.slice(start, appSource.indexOf('\n  }\n', start))

  it('does not stamp the turn clock with a record written before the resume', () => {
    expect(activeBranch).toMatch(/const work = !replayed && ev\.notification_type !== 'idle_prompt'/)
  })

  it('keeps Continue on offer through the replay', () => {
    expect(activeBranch).toMatch(/if \(work && activePane\?\.resumeContinueAvailable\) activePane\.resumeContinueAvailable = false/)
  })

  it('counts only work, not the idle reminder or a late tool result, as picking the turn up', () => {
    // idle_prompt fires on a CLI parked at its prompt, and a tool result can
    // land after the turn: neither is the user or the agent going on.
    expect(activeBranch).toContain("const work = !replayed && ev.notification_type !== 'idle_prompt'\n      && !isInformationalNotice(ev.detail, ev.notification_type) && !isToolResultHook(ev.detail)")
    expect(activeBranch).toContain('    if (work) {')
  })

  it('is marked only when a fresh CLI resumed it, never on a live reattach', () => {
    // A reattached CLI never stopped: its turn may still be running.
    const body = fn('performRealizeRestoredPane')
    expect(body).toMatch(/isResume && placeholder\.interruptedAtLaunch && !opts\?\.liveReattach \? resumeStartedAt : undefined/)
  })

  it('dates the resume from before the CLI started, so its own records count', () => {
    const body = fn('performRealizeRestoredPane')
    const before = body.indexOf('const resumeStartedAt = Date.now()')
    expect(before).toBeGreaterThan(-1)
    expect(before).toBeLessThan(body.indexOf('await spawnRestoredPane('))
  })

  it('carries the mark on the pane from the moment it exists, so no replay lands before it', () => {
    // Set after spawnRestoredPane returned, a replay in between stamped the
    // activity clock: the boot hold read the CLI as up and the queue typed
    // into a CLI still repainting its resume.
    expect(fn('spawnRestoredPane')).toContain('relaunchInterrupted: opts.relaunchResumedAt ? { resumedAt: opts.relaunchResumedAt, continued: false } : undefined')
    expect(fn('spawnPane')).toContain('relaunchInterrupted: opts.relaunchInterrupted,')
    const body = fn('performRealizeRestoredPane')
    expect(body).not.toContain('revived.relaunchInterrupted =')
    expect(body).not.toContain('paneTurnCompleteAt.set(newId,')
  })

  it('reads replays as history on this machine only', () => {
    // A remote container or SSH host keeps its own clock.
    expect(activeBranch).toContain('isReplayedBeforeResume(ev.timestamp, relaunchReplayCutoff(')
  })

  it('says it continued when the user picks the turn up without the button', () => {
    expect(activeBranch).toMatch(/if \(work && activePane\?\.relaunchInterrupted && !activePane\.relaunchInterrupted\.continued\) activePane\.relaunchInterrupted\.continued = true/)
  })
})

describe('the pane wiring', () => {
  it('passes the flag down and handles the click', () => {
    expect(appSource).toContain(':continue-available="p.resumeContinueAvailable"')
    expect(appSource).toContain('@continue-resume="continueRestoredPane(p.id)"')
  })

  it('has button text and a tooltip in both shipped locales', () => {
    for (const locale of ['en-US', 'zh-TW']) {
      const json = JSON.parse(
        readFileSync(resolve(process.cwd(), `src/renderer/src/i18n/locales/${locale}.json`), 'utf8')
      ) as { pane: { terminal: Record<string, string> } }
      expect(json.pane.terminal['continue']).toBeTruthy()
      expect(json.pane.terminal['continue-tooltip']).toBeTruthy()
    }
  })
})

describe('a turn the last quit cut off carries on after a relaunch', () => {
  it('is continued from the realize path while "resume working panes" is on', () => {
    const body = fn('performRealizeRestoredPane')
    expect(body).toMatch(/revived\?\.relaunchInterrupted &&\s*!updateRestartLaunch &&\s*normalizeResumeInterruptedOnLaunch\(settingsGet\(RESUME_INTERRUPTED_ON_LAUNCH_SETTING_KEY, true\)\)\s*\) void continueAfterUpdate\(newId, i18n\.global\.t\('restore\.relaunch-continue'\)\)/)
    // Still behind the resume: a fresh pane has no turn to carry on.
    expect(body.indexOf('void continueAfterUpdate(newId')).toBeGreaterThan(body.indexOf('if (isResume) {'))
  })

  it('leaves an update restart to restoreAfterUpdate, so no pane is told twice', () => {
    expect(appSource).toContain('if (row.interrupted && running && result?.newId) void continueAfterUpdate(result.newId)')
    expect(fn('performRealizeRestoredPane')).toContain('!updateRestartLaunch &&')
  })

  it('waits for the pane to take input and goes through the injection slot', () => {
    const body = fn('continueAfterUpdate')
    expect(body).toContain('waitUntil(() => messagingHoldKey(paneId) === null')
    expect(body).toContain('await acquireInjectionSlot()')
    expect(body).toContain('releaseInjectionSlot()')
  })

  it('says it was a restart, not an update, and keeps the update wording as the default', () => {
    expect(fn('continueAfterUpdate')).toContain("text = i18n.global.t('update-restart.continue')")
    for (const locale of ['de-DE', 'en-US', 'es-ES', 'fr-FR', 'ja-JP', 'ko-KR', 'pt-BR', 'ru-RU', 'vi-VN', 'zh-CN', 'zh-TW']) {
      const json = JSON.parse(
        readFileSync(resolve(process.cwd(), `src/renderer/src/i18n/locales/${locale}.json`), 'utf8')
      ) as { restore: Record<string, string>; 'update-restart': Record<string, string> }
      expect(json.restore['relaunch-continue']).toBeTruthy()
      expect(json.restore['relaunch-continue']).not.toBe(json['update-restart']['continue'])
    }
  })

  it('keeps the Continue button when the write does not go in', () => {
    const body = fn('continueAfterUpdate')
    expect(body).toMatch(/if \(ok\) \{[\s\S]*resumeContinueAvailable = false[\s\S]*\} else \{[\s\S]*resumeContinueAvailable = true/)
  })
})
