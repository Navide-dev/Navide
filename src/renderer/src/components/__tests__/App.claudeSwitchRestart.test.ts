import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// The claude account switch restarts panes (plan fb667e, scheme A). App.vue is
// not practical to mount (see App.logPreview.test.ts), so this pins where the
// switch reaches it; the logic itself is lib/accountSwitchRestart.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function fn(name: string): string {
  const lines = appSource.split('\n')
  const start = lines.findIndex((l) => l.startsWith(`function ${name}(`) || l.startsWith(`async function ${name}(`))
  if (start < 0) throw new Error(`no function ${name}`)
  const end = lines.findIndex((l, i) => i > start && l === '}')
  return lines.slice(start, end + 1).join('\n')
}

describe('claude switch restart in App.vue', () => {
  it('restarts only the panes the switch moves, through the switch restart helper', () => {
    const body = fn('restartAgentPanes')
    expect(body).toContain('switchMovesPane(p.id, agentKey, (id) => accountFollow.has(id))')
    expect(body).toContain('restartPaneForAccountSwitch(id, agentKey, {')
    expect(body).toContain('announceSwitchInterrupted(agentKey, newPaneId, previousPaneId)')
    // A deferred (unattended) claude restart keeps the scrollback too.
    expect(body).toMatch(/agentKey === FOLLOW_SWITCH_AGENT \? \{ preserveScrollback: true \}/)
  })

  it('a pane the usage limit stopped is told to carry on, its opener is told, and its old banner is not a new hit', () => {
    const body = fn('restartAgentPanes')
    expect(body).toContain('atLimit: (paneId) => panes.value.find((p) => p.id === paneId)?.usageLimitAt != null')
    expect(body).toContain('carryLimitDismissal(panes.value.find((p) => p.id === previousPaneId)?.usageLimitUntil, newPaneId)')
    expect(body).toContain('armPaneContinue(newPaneId, switchContinueText(')
    expect(body).toContain('announceResumedFromLimit(agentKey, newPaneId, previousPaneId,')
    expect(fn('announceResumedFromLimit')).toContain("sendQuiet('cli_profiles.switch_resumed', {")
    expect(fn('startPaneHealthWatcher')).toContain('dismissedLimitUntil: carriedLimitDismissals.get(paneId) ?? null')
  })

  it('announces an interrupted turn on the pane, as a toast and to the bound chats', () => {
    const body = fn('announceSwitchInterrupted')
    expect(body).toContain('markSwitchInterrupted(paneId, account)')
    expect(body).toContain("i18n.global.t('cli-account.switch-interrupted'")
    expect(body).toContain("sendQuiet('cli_profiles.switch_interrupted', {")
    expect(body).toContain('previous_pane_id: previousPaneId')
  })

  it('keeps a following claude pane unpinned through a quota restart, and a forced rebuild never parks on busy', () => {
    const body = fn('rebuildPaneViaResume')
    expect(body).toContain('!(snap.following && snap.agentKey === FOLLOW_SWITCH_AGENT)')
    expect(body).toContain("if (!opts?.forceWhenRunning && messagingHoldKey(paneId) !== null) return 'busy'")
    // Identity handoff of the replacement stays as it was: same session, old id named.
    expect(body).toContain('replacePaneId: paneId')
    expect(body).toContain('previous_pane_id: paneId')
  })
})
