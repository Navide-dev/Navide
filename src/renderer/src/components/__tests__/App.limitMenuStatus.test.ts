// ui.pane.getStatus tells the chat relay whether a pane is parked on Claude's
// limit menu now (12-22). The relay used to match the menu's words anywhere in
// the 8000-character buffer tail, so a menu answered long ago, or a screen
// replayed after a window reload, kept telling the chat "out of quota".
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { paneParkedOnLimitMenu } from '../../lib/claudeLimitMenu'

const app = readFileSync(resolve(__dirname, '../../App.vue'), 'utf8')

function block(start: string, end: string): string {
  const from = app.indexOf(start)
  expect(from, start).toBeGreaterThan(-1)
  return app.slice(from, app.indexOf(end, from))
}

const MENU = [
  '  ⎿ You\'ve hit your weekly limit · resets Dec 26 at 9pm (Asia/Taipei)',
  '────────────────────────────────',
  '   What do you want to do?',
  '',
  '   ❯ 1. Stop and wait for limit to reset',
  '     2. Wait here, then continue automatically at Dec 26 at 9pm',
  '     3. Switch to usage credits',
  '',
  '   Enter to confirm · Esc to cancel',
].join('\n')

describe('getStatus reports the live limit menu only', () => {
  const getStatus = block("registerCommand('ui.pane.getStatus'", '\n})\n')

  it('reads the visible screen with the parked check, keyed on the screen CLI', () => {
    expect(getStatus).toContain("(paneScreenAgentKey(pane) ?? pane.agentKey) === 'claude' ? paneVisibleScreen(paneId) : ''")
    expect(getStatus).toMatch(/if \(visible && paneParkedOnLimitMenu\(pane\.usageLimitAt, visible\)\) \{\s*reply\.limitMenu = true\s*reply\.limitScreen = visible\s*\}/)
    // A sign-in pane's screen is never handed over.
    expect(getStatus).toContain('!pane.isLogin &&')
  })

  it('counts the menu as the live thing on screen with the quota flag up', () => {
    expect(paneParkedOnLimitMenu(Date.now(), MENU)).toBe(true)
    // The flag cleared by an account switch: a menu still drawn is not the pane stopped.
    expect(paneParkedOnLimitMenu(null, MENU)).toBe(false)
    // The same words higher up, with the pane working again below them.
    expect(paneParkedOnLimitMenu(Date.now(), `${MENU}\n\n⏺ Carrying on.\n\n✻ Worked for 3s\n❯ `)).toBe(false)
  })
})
