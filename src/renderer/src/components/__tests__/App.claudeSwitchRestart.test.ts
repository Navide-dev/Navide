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
    // A deferred (unattended) restart goes through the same helper, which
    // keeps a claude pane's scrollback (lib/accountSwitchRestart).
    expect(body).toContain('restartPaneForAccountSwitch(paneId, agentKey, {')
  })

  it('a clicked switch queues a working pane until its turn ends, as an unattended one does; a pane at the limit restarts at once', () => {
    // 12-11: the click path restarted 33 panes at once and cut running turns off.
    const body = fn('restartAgentPanes')
    expect(body).not.toContain('if (opts?.unattended)')
    expect(body).toContain('const mustWait = (paneId: string): boolean => !goesNow(paneId) &&\n    (accountSwitchBusy(paneId) || ')
    expect(body).toContain('const limited = (paneId: string): boolean => limitDeps.atLimit(paneId) && ')
    expect(body).toContain('for (const p of batch.filter((pane) => mustWait(pane.id))) deferRestart(p.id)')
  })

  it('brings switched panes back a few at a time, the deferred ones too', () => {
    // 12-11: 33 at once left the account dialogs they raised unanswered.
    const body = fn('restartAgentPanes')
    expect(body.split('await waitForSwitchRestartSlot(switchRestartSlotDeps)').length - 1).toBe(2)
    expect(body.split('rebuild: trackSwitchRestart(').length - 1).toBe(2)
    const settling = fn('switchRestartsSettling')
    expect(settling).toContain('!ref?.sessionId || !!pane.accountMismatch || resumeTypingHeld(pane)')
  })

  it('a pane the usage limit stopped is told to carry on, its opener is told, and its old banner is not a new hit', () => {
    const body = fn('restartAgentPanes')
    expect(body).toContain('if (!pane || (!opts?.limitedAtSwitch?.has(paneId) && pane.usageLimitAt == null)) return false')
    expect(body).toContain('opts?.limitedAtSwitch?.get(previousPaneId)')
    expect(body).toContain('const goOn = switchContinueText(account, i18n.global.t)')
    expect(body).toContain('announceResumedFromLimit(agentKey, newPaneId, previousPaneId,')
    expect(fn('announceResumedFromLimit')).toContain("sendQuiet('cli_profiles.switch_resumed', {")
    expect(fn('startPaneHealthWatcher')).toContain('dismissedLimitUntil: carriedLimit,')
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
    expect(body).toContain("if (!onPaidMenu && !opts.quotaRestart && !opts.forceWhenRunning && messagingHoldKey(paneId) !== null\n        && !(opts.offLimitMenu && paneOnLimitMenu(paneId))) return 'busy'")
    // The caller's own last look comes after every wait and before anything is given up.
    const lastLook = body.indexOf("if (opts?.heldBeforeKill?.()) return 'busy'")
    expect(lastLook).toBeGreaterThan(body.lastIndexOf('await ', body.indexOf('await messaging.parkWhileEnding(paneId') - 1))
    expect(lastLook).toBeLessThan(body.indexOf('if (explicitPin) accountFollow.remove(paneId)'))
    // The CLI is ended first thing in there: nothing is waited for on the way.
    expect(body).toContain('await messaging.parkWhileEnding(paneId, queueHold, async () => {\n      await onKill(paneId')
    // Identity handoff of the replacement stays as it was: same session, old id named.
    expect(body).toContain('replacePaneId: paneId')
    expect(body).toContain('previous_pane_id: paneId')
  })
})
