// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Pane rescue (plan_c798c5). Reads the source like the other App.*.test.ts
// files: mounting App starts its backend and terminal lifecycles. The pure
// judgement is pinned in lib/__tests__/paneRescue.test.ts, the backend half in
// backend/tests/test_mcp_rescue_pane.py and test_pane_rescue.py.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(start: string, end: string): string {
  const at = appSource.indexOf(start)
  expect(at, start).toBeGreaterThan(-1)
  return appSource.slice(at, appSource.indexOf(end, at))
}

const gone = block('async function paneLife(', '\n}\n')
const input = block('function paneRescueInput(', '\n}\n')
const missed = block('function paneMissedMessages(', '\n}\n')
const scan = block('async function scanPanesForRescue(', '\n}\n')
const rescue = block('async function rescuePane(', '\n}\n')
const watch = block('async function sweepPanesForRescue(', '\n}\n')
const record = block('function recordPaneRescue(', '\n}\n')
const panelHandler = block('async function rescueFromPanel(', '\n}\n')

describe('finding a stopped pane', () => {
  // 12-09 09:35, 發版準備-0255-續: the CLI exited after a message and the pane
  // read busy / waiting for 50 minutes. Its badge cannot be trusted.
  it('calls a CLI gone from its exit banner or its process tree, not its badge', () => {
    expect(gone).toContain('screenShowsCliExited(')
    expect(gone).toContain("'pane.reclaim_probe'")
    expect(gone).toContain('probe.no_session === true')
    expect(input).toContain('hasPty: !!ref?.sessionId && !life.gone')
  })

  // Review 12-09: a long command that prints nothing, or a dev server the user
  // ran after the CLI ended, is work a restart would cut off.
  it('asks the same process tree whether work still runs under the pane', () => {
    expect(gone).toContain('liveWork: workUnderPane(probe, tail)')
    expect(input).toContain('liveWork: life.liveWork')
    expect(rescue).toContain('await paneLife(pane, true)')
    expect(rescue).toContain("d.held ? 'live-work'")
  })

  it('remembers a CLI the user ended', () => {
    expect(gone).toContain('if (gone && screenShowsUserExit(')
    expect(gone).toContain('rescueUserEnded.add(pane.id)')
  })

  it('never lists a placeholder, a sign-in pane or a terminal', () => {
    expect(scan).toContain('p.realized && !p.isLogin && p.agentKey !== TERMINAL_AGENT_KEY')
  })

  it('reads the account dialog, the trust and update prompts, quota and a hung turn', () => {
    expect(input).toContain('accountDialog: !!pane.accountMismatch')
    expect(input).toContain('updatePrompt: updatePromptState(screenKey, screen)')
    expect(input).toContain('trustPrompt: pane.realized ? paneTrustPrompt(pane) : \'none\'')
    expect(input).toContain('quotaOut: pane.usageLimitAt != null')
    expect(input).toContain('hungSince: pane.stuckSince ?? null')
    expect(input).toContain('taskDone: !opts.keep && !pane.loopActive && screenSaysWorkDone(tail)')
  })
})

describe('bringing a pane back', () => {
  it('uses the paths that own each fix: the account answer, the toolbar rebuild, the prompts\' own keys', () => {
    expect(rescue).toContain('await resolvePaneAccountMismatch(current)')
    expect(rescue).toContain('await resumePaneInPlace(current, { reason: ')
    expect(rescue).not.toContain('rebuildPaneViaResume(')
    expect(rescue).toContain('await paneClearUpdatePrompt(current)')
    expect(rescue).toContain('await answerWorkspaceTrust(current)')
    expect(rescue).toContain('await leaveLimitMenuAfterSwitch(current, true)')
  })

  it('resumes on the pane\'s own session, never another conversation', () => {
    expect(rescue).not.toMatch(/resumePaneInPlace\([^)]*sessionId/)
  })

  it('brings a finished pane back when the user keeps it', () => {
    expect(appSource).toContain('@keep="(id: string) => rescueFromPanel(id, { keep: true })"')
    expect(panelHandler).toContain("await rescuePane(paneId, 'manual', opts)")
  })

  it('leaves a finished pane and what only the user can fix alone', () => {
    expect(rescue).toContain("if (d.suggestClose) return { ...result, ok: true, reason: 'work-done' }")
    expect(rescue).toContain("const reason = d.needsUser.length ? 'needs-user'")
  })

  it('tells a resumed pane to carry on, with its missed messages, through the queue', () => {
    expect(rescue).toContain("result.done.includes('reopen') || result.done.includes('answer-dialog')")
    expect(rescue).toContain('missedMessagesHandoff(missed, resumed,')
    expect(rescue).toContain("messaging.sendMessage(NOTICE_SENDER, target.messagingName as string, text, { kind: 'notice'")
    expect(rescue).not.toContain('injectPane(')
    expect(rescue).toContain('rescueHandedMessages.add(m.key)')
  })

  it('hands on failed messages only, not ones still queued, not handed before', () => {
    expect(missed).toContain("m.status === 'failed'")
    expect(missed).toContain('!rescueHandedMessages.has(m.uid)')
    expect(missed).toContain('!waiting.has(')
  })

  it('keeps a record of every rescue that found something', () => {
    expect(rescue).toContain('if (!skipped && (result.problems.length || result.suggestClose)) recordPaneRescue(pane, result, trigger, opts.by)')
  })

  it('keeps no record of a watch round that found the pane locked or busy', () => {
    expect(rescue).toContain("const skipped = trigger === 'auto' && (result.reason === 'locked' || result.reason === 'busy')")
    expect(watch).toContain("if (result.reason === 'locked' || result.reason === 'busy') {\n          rescueAttempts.set(row.paneId, tries)")
    expect(record).toContain("backend.send('pane_rescue.record'")
  })
})

describe('the rescue watch', () => {
  it('runs on its own timer, every pane of the window, behind a setting that is on by default', () => {
    expect(appSource).toContain('_paneRescueTimer = window.setInterval(() => void sweepPanesForRescue(), RESCUE_SWEEP_MS)')
    expect(appSource).toContain('window.clearInterval(_paneRescueTimer)')
    expect(watch).toContain('settingsGet<boolean>(PANE_RESCUE_AUTO_SETTING_KEY, true) === false')
  })

  it('acts only on a finding that has stood a while, and backs off a pane that keeps stopping', () => {
    expect(watch).toContain('now - seen.since < RESCUE_SETTLE_MS')
    expect(watch).toContain('rescueAllowed(tries, now)')
    expect(watch).toContain("recordPaneRescue(pane, rescueOutcome(row, false, 'backed-off'), 'auto')")
  })

  // Review 12-09: the window rule alone let the watch try again every 30
  // minutes, and tell the chat each time.
  it('gives up on a pane for the rest of the episode once it backs off', () => {
    expect(watch).toContain('if (seen.backedOff) continue')
    expect(watch).toContain('seen.backedOff = true')
    expect(watch).toContain('rescueSeen.set(row.paneId, { key, since: now, told: false, backedOff: false })')
    expect(panelHandler).toContain('forgetRescueHistory(paneId)')
  })

  it('stops trying a pane that has no conversation to resume', () => {
    expect(watch).toContain("if (result.reason === 'not-resumable') Object.assign(seen, { backedOff: true, told: true })")
  })

  it('leaves alone a CLI the user ended, or one ended before the window opened', () => {
    expect(watch).toContain("if (row.problems.includes('exited') && (row.userEnded || rescueDeadAtLoad.has(row.paneId))) continue")
    expect(watch).toContain('for (const id of ended) if (!rescueSeenRunning.has(id)) rescueDeadAtLoad.add(id)')
  })

  it('forgets what it saw when it is turned off', () => {
    expect(watch).toContain('rescueSeen.clear()')
  })

  it('tells the user once per episode about what only they can settle', () => {
    expect(watch).toContain('!seen.told')
    expect(watch).toContain("row.suggestClose ? 'work-done' : 'needs-user'")
  })
})

describe('handing over what a pane missed', () => {
  // A chat's or an MCP client's words stay marked as outside content when they
  // are repeated to the pane, as they were on first delivery.
  it('fences a missed message that no pane of the user sent', () => {
    expect(missed).toContain('external: !m.fromAgent || isChannelTarget(m.from)')
    // What the fence does to the text is pinned in lib/__tests__/paneRescue.test.ts.
  })
})

describe('screenshot report #22 (0.2.55)', () => {
  it('does not reuse a process-tree reading from before the CLI ended', () => {
    expect(gone).toContain("const ended = banner || raw === 'exited' || raw === 'error'")
    expect(gone).toContain('reuseRescueProbe(cached, ended, Date.now())')
    expect(gone).toContain('rescueProbeCache.set(pane.id, { at: Date.now(), ended, probe })')
  })

  it('says why a pane did not come back', () => {
    expect(panelHandler).toContain("if (!result.ok && result.reason !== 'needs-user')")
    expect(panelHandler).toContain('reason: i18n.global.t(rescueFailureKey(result.reason))')
  })
})

// 12-10 16:52: a stalled window got working panes reported as stopped, and a
// pump that restarts nothing was told as "brought back".
describe('a stalled window is not a stopped pane', () => {
  it('skips a round, and forgets what it saw, when the window itself stalled', () => {
    expect(watch).toContain('if (windowStalled(sinceLast, await rescuePingMs())) {')
    expect(watch).toContain('rescueWindowStallAt = Date.now()')
    expect(appSource).toContain("await backend.send('ping', {}, RESCUE_SLOW_PING_MS)")
  })

  it('counts a queue\'s wait from no earlier than the last stall', () => {
    expect(input).toContain('queuedWaitMs: oldest === null ? null : Date.now() - Math.max(oldest, rescueWindowStallAt)')
    expect(input).toContain('messaging.oldestQueuedAt(pane.id)')
  })

  it('asks the backend how long the PTY was quiet before restarting a hung pane', () => {
    expect(gone).toContain('probe?.output_idle_s')
    expect(input).toContain('ptyQuietMs: life.ptyQuietMs')
  })

  it('pumps a stuck queue without a notice, and tells only one the pump did not move', () => {
    expect(watch).toContain("row.remedies.length === 1 && row.remedies[0] === 'pump'")
    expect(watch).toContain('now - pumpedAt >= RESCUE_PUMP_GIVE_UP_MS')
    expect(watch).toContain("recordPaneRescue(pane, rescueOutcome(row, false, 'queue-not-moving'), 'auto')")
  })
})
