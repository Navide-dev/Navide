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
    expect(appSource.match(/noteAutoOpened\(/g)).toHaveLength(3) // the definition and the two opens above
  })

  it('looks every second, once, within the window after the open, and asks by default', () => {
    expect(block('function pollAwaitingPanes(): void {', '\n}\n')).toContain('syncPaneResumeMenu(pane, screenKey, screen)')
    const sync = block('function syncPaneResumeMenu(', '\n}\n')
    expect(sync).toContain('RESUME_MENU_AUTO_WINDOW_MS')
    expect(sync).toContain("screenKey !== 'claude' || !screenShowsResumeMenu(screen)")
    expect(sync).toContain('autoOpenedAt.delete(pane.id) // one try')
    expect(sync).toContain('normalizeResumeMenuAuto(settingsGet<string | null>(RESUME_MENU_AUTO_SETTING_KEY, null))')
    // Pressed through the same guarded path as a chat's answer: a changed screen is not answered.
    expect(sync).toContain("invokeCommand('ui.pane.sendKeys'")
    expect(sync).toContain('expected: { prompt: awaitingPromptText(screen), options }')
  })
})
