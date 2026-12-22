// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// 12-17: a pane Navide opened on its own (a message, a schedule, a chat's
// wake) answers Claude Code's resume menu as agentTeam.resumeMenuAuto says;
// a pane the user opens is always asked. App.vue is not practical to mount:
// these parse its wiring. The rule is unit tested in lib/__tests__/resumeMenuAuto.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(startMarker: string, endMarker: string): string {
  const start = appSource.indexOf(startMarker)
  expect(start, `${startMarker} should exist`).toBeGreaterThan(-1)
  const end = appSource.indexOf(endMarker, start + startMarker.length)
  expect(end, `${endMarker} should exist after ${startMarker}`).toBeGreaterThan(-1)
  return appSource.slice(start, end)
}

describe('answering the resume menu of a pane opened automatically', () => {
  it('marks the opens a message, a schedule or a chat asks for', () => {
    expect(block('async function openPlaceholderForMessage(', '\n}\n')).toContain('noteAutoOpened(opened.id)')
    expect(block("registerCommand('ui.pane.open', async (args) => {", '\nregisterCommand(')).toContain('noteAutoOpened(opened.id)')
  })

  it('never marks an open the user made', () => {
    // The definition, the two opens above, and rebuildPaneViaResume's autoOpen.
    expect(appSource.match(/noteAutoOpened\(/g)).toHaveLength(4)
  })

  it("does not mark a chat's Bring back now, which the user pressed (byUser)", () => {
    const viaMessage = block('async function openPlaceholderForMessage(', '\n}\n')
    expect(viaMessage).toContain('byUser = false,')
    expect(viaMessage).toContain("reason !== 'already-open' && !byUser) noteAutoOpened(opened.id)")
    const open = block("registerCommand('ui.pane.open', async (args) => {", '\nregisterCommand(')
    expect(open).toContain('openPlaceholderForMessage(paneId, required, byUser === true)')
    expect(open).toContain("reason !== 'already-open' && byUser !== true) noteAutoOpened(opened.id)")
  })

  it('looks every second, once, within the window after the open, and asks by default', () => {
    expect(block('function pollAwaitingPanes(): void {', '\n}\n')).toContain('syncPaneResumeMenu(pane, screenKey, screen)')
    const sync = block('function syncPaneResumeMenu(', '\n}\n')
    expect(sync).toContain('RESUME_MENU_AUTO_WINDOW_MS')
    expect(sync).toContain("screenKey !== 'claude' || !screenShowsResumeMenu(screen)")
    expect(sync).toContain('autoOpenedAt.delete(pane.id) // one try')
    expect(sync).toContain('pressResumeMenu(pane.id, screen, resumeMenuAutoAnswer(opened.cause, screen))')
    const answer = block('function resumeMenuAutoAnswer(', '\n}\n')
    expect(answer).toContain('resumeMenuModeFor(cause, normalizeResumeMenuAuto(settingsGet<string | null>(RESUME_MENU_AUTO_SETTING_KEY, null)))')
    // Pressed through the same guarded path as a chat's answer: a changed screen is not answered.
    const press = block('async function pressResumeMenu(', '\n}\n')
    expect(press).toContain('if (answer.option === null) return false')
    expect(press).toContain("invokeCommand('ui.pane.sendKeys'")
    expect(press).toContain('expected: { prompt: awaitingPromptText(screen), options: answer.options }')
  })
})

// 12-22 09:20: two panes moved to another account stopped on the resume menu
// and every rescue answered needs-user. A restart Navide makes on its own is
// marked 'restart' (the user's decision, 12-22 09:31: "ask" takes the summary
// there); one the user makes is not marked and is asked as before.
describe('a restart Navide makes on its own', () => {
  it('is marked once the replacement pane is in', () => {
    const rebuild = block('async function rebuildPaneViaResume(', '\n}\n')
    expect(rebuild).toContain("if (opts?.autoOpen) noteAutoOpened(newId, 'restart')")
  })

  it('covers account switches, moves, follows, failover and rescue', () => {
    const marked = appSource.match(/autoOpen: (?:true|opts\.autoOpen)/g) ?? []
    // Two CLI-wide switch restarts, the follow batch, the fix batch, a chat's or
    // agent's unattended move, the quota reopen, the failover restart, the
    // switch check's reopen, rescue's reopen, and resumePaneInPlace passing it on.
    expect(marked).toHaveLength(10)
    expect(appSource).toContain('rebuildPaneViaResume(id, { ...rest, autoOpen: true })')
    expect(appSource).toContain('rebuildPaneViaResume(id, { ...o, autoOpen: true })')
    expect(appSource).toContain("opts?.unattended ? { suppressBusyToast: true, autoOpen: true } : {}")
    expect(block('async function rescuePane(', '\n}\n')).toContain('autoOpen: true })')
  })

  it('leaves the user\'s own rebuilds unmarked', () => {
    expect(block('async function onBackendRestartPaneAction(', '\n}\n')).not.toContain('autoOpen')
    expect(block('async function toggleAccountPin(', '\n}\n')).not.toContain('autoOpen')
    expect(block('async function moveFixedAccountPane(', '\n}\n')).not.toContain('autoOpen')
    expect(block('async function rebuildPanesViaResume(', '\n}\n')).not.toContain('autoOpen')
  })

  it('lets a rescue answer the menu as such a restart would', () => {
    const input = block('function paneRescueInput(', '\n}\n')
    expect(input).toContain("resumeMenuAutoAnswer('restart', screen).option")
    const rescue = block('async function rescuePane(', '\n}\n')
    expect(rescue).toContain("remedy === 'answer-resume-menu'")
    expect(rescue).toContain("screenShowsResumeMenu(screen) && await pressResumeMenu(current, screen, resumeMenuAutoAnswer('restart', screen))")
  })
})

describe('the Settings row (agreed mockup, 12-17)', () => {
  const modal = readFileSync(resolve(process.cwd(), 'src/renderer/src/components/SettingsModal.vue'), 'utf8')

  it('sits right after the resume behavior row and saves the same setting the window reads', () => {
    const behavior = modal.indexOf('data-settings-section="general-resume-behavior"')
    const auto = modal.indexOf('data-settings-section="general-resume-menu-auto"')
    expect(behavior).toBeGreaterThan(-1)
    expect(auto).toBeGreaterThan(behavior)
    expect(modal.slice(behavior, auto).match(/<SettingRow/g) ?? []).toHaveLength(1)
    expect(modal).toContain('settingsSet(RESUME_MENU_AUTO_SETTING_KEY, resumeMenuAutoModel.value)')
    expect(modal).toContain("normalizeResumeMenuAuto(settingsGet(RESUME_MENU_AUTO_SETTING_KEY, 'ask'))")
    for (const value of ['ask', 'summary', 'full']) {
      expect(modal).toContain(`<option value="${value}">{{ $t('settings.appearance.resume-menu-auto-${value}') }}</option>`)
    }
  })
})
