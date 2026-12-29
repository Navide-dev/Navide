// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// G6 (plan 0-2-55_72703f): with no account to switch to, a pane the usage
// limit stopped waited at its prompt (or on Claude's limit menu) after the
// reset; only a loop carried on, and it typed into the menu. Source-read like
// the other App.*.test.ts files; the decision is pinned in
// lib/__tests__/quotaResetResume.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(start: string, end: string): string {
  const at = appSource.indexOf(start)
  expect(at, start).toBeGreaterThan(-1)
  return appSource.slice(at, appSource.indexOf(end, at))
}

const check = block('function checkPaneUsageLimit(', '\n}\n')
const resume = block('async function resumeAfterQuotaReset(', '\n}\n')
const loopResume = block('async function fireLoopResume(', '\n}\n')

describe('after the usage limit resets', () => {
  it('an ordinary pane is told to continue, whichever way the flag went', () => {
    const due = check.slice(check.indexOf('if (usageLimitDue('))
    expect(due.slice(0, due.indexOf('return'))).toContain('void resumeAfterQuotaReset(pane.id, limit)')
    const back = check.slice(check.indexOf("clearPaneUsageLimit(pane, 'quota-back', false)"))
    expect(back.slice(0, back.indexOf('return'))).toContain('void resumeAfterQuotaReset(pane.id, limit)')
  })

  it('only as the user set it, never a loop or a pane failover holds', () => {
    expect(resume).toContain('shouldResumeAfterQuotaReset({')
    expect(resume).toContain('settingsGet<boolean>(QUOTA_RESET_RESUME_SETTING_KEY, true) !== false')
    expect(resume).toContain('quotaGated: pane.quotaGateIncidentId != null')
    // One continue per limit (its reset time).
    expect(resume).toContain('alreadyResumed: quotaResetAlreadyResumed(quotaResetResumedFor.get(paneId), limit, Date.now())')
  })

  it("leaves Claude's limit menu with its own cancel before typing", () => {
    expect(resume).toContain('leaveLimitMenuAndResume(')
    expect(resume).toContain("injectUnlessDialog(paneId, settingsGet(LOOP_RESUME_SETTING_KEY, DEFAULT_LOOP_RESUME), 'quota-reset-continue')")
    // A continue that could not go in leaves the button.
    expect(resume).toContain('pane.resumeContinueAvailable = true')
  })

  it('a loop leaves the menu before its resume text too', () => {
    const leave = loopResume.indexOf('(!limitMenuShown(paneId) || await leaveLimitMenuOnly(paneId))')
    expect(leave).toBeGreaterThan(-1)
    expect(leave).toBeLessThan(loopResume.indexOf('await injectUnlessDialog('))
  })
})
