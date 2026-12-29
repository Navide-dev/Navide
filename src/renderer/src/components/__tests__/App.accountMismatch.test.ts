// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Reads the source like the other App.*.test.ts files: mounting App starts
// its backend and terminal lifecycles. The screen reading and the keys are
// pinned in lib/__tests__/accountMismatch.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(start: string, end: string): string {
  const at = appSource.indexOf(start)
  expect(at, start).toBeGreaterThan(-1)
  return appSource.slice(at, appSource.indexOf(end, at))
}

const sync = block('function syncPaneAccountMismatch(', '\n}\n')
const settle = block('async function resolvePaneAccountMismatch(', '\n}\n')
const poll = block('function pollAwaitingPanes(', '\n}\n')
const copied = block('function noteAccountCopied(', '\n}\n')
const gate = block('function messagingHoldKey(', '\n}\n')
const inject = block('async function injectText(', '\n}\n')
const deliver = block('async function deliverAgentMessage(', '\n}\n')
const getStatus = block("registerCommand('ui.pane.getStatus'", '\n})\n')
const sendKeys = block("registerCommand('ui.pane.sendKeys'", '\n})\n')

describe('a session that belongs to another account', () => {
  it('is read off every awaiting poll and kept on the pane', () => {
    expect(poll).toContain('syncPaneAccountMismatch(pane, screenKey, screen)')
    expect(sync).toContain('pane.accountMismatch = { startedAs: read.startedAs, loggedInAs: read.loggedInAs, since: Date.now() }')
    // Gone from the screen clears it, unless an answer is still being typed.
    expect(sync).toContain('if (pane.accountMismatch && !accountMismatchInFlight.has(pane.id)) pane.accountMismatch = undefined')
  })

  it('is answered on its own only when copying is allowed, again while it stays up', () => {
    expect(sync).toContain('if (!copyOnAccountMismatch() || accountMismatchInFlight.has(pane.id)) return')
    expect(sync).toContain('if (!accountMismatchSelfAnswering(pane)) {')
    expect(sync).toContain('if (tried && Date.now() - tried.at < ACCOUNT_MISMATCH_RETRY_MS) return')
    expect(sync).toContain('void resolvePaneAccountMismatch(pane.id, true)')
    // A prompt seen before the dialog starts no settle time after it.
    expect(sync.indexOf('resumePromptSince.delete(pane.id)')).toBeLessThan(sync.indexOf('if (!pane.accountMismatch) {'))
    const copy = settle.indexOf('if (copyOnAccountMismatch()) {')
    expect(copy).toBeGreaterThan(-1)
    expect(copy).toBeLessThan(settle.indexOf('copySessionToCurrentLogin('))
  })

  it('shares the keys sent into the dialog across answers until it is gone (12-11 01:09)', () => {
    expect(settle).toContain('copySessionToCurrentLogin(accountMismatchDeps(pane))')
    expect(sync).toContain('if (!pane.accountMismatch) accountMismatchKeys.delete(pane.id)')
  })

  it('remembers the session it copied from, so the copy\'s id is adopted', () => {
    expect(settle).toContain('noteAccountCopied(pane, from, loggedInAs)')
    expect(copied).toContain('if (from) pane.accountCopiedFrom = from')
    expect(settle).toContain("return { ok: true, mode: 'copied', paneId }")
    const adopt = block('// The conversation was copied to the login the pane runs on now', '} else {')
    expect(adopt).toContain('pane.accountCopiedFrom === pane.pinnedSessionId && attributedId !== pane.pinnedSessionId')
    expect(adopt).toContain('migrateTerminalPtyKey(pane.pinnedSessionId, attributedId)')
    expect(adopt).toContain('adopt()')
  })

  it('reopens on the account it started on only while that one has quota left', () => {
    expect(settle).toContain("hasHeadlineHeadroom(accountUsageFor(pane.agentKey, origin === '__default__' ? null : origin))")
    expect(settle).toContain('profileId: origin,')
    expect(settle).toContain("return { ok: true, mode: 'original-account', paneId: newPaneId ?? paneId")
    expect(settle).toContain("return { ok: false, reason: 'only-original-account' }")
  })

  it('badges a copied pane with the account\'s name, never its email', () => {
    expect(copied).toContain('const slot = accountWithLogin(pane.agentKey, loggedInAs)')
    expect(copied).toContain("markAccountCopied(pane.id, slot === undefined ? '' : accountDisplayName(")
  })

  it('plugs into cli_rebuild_pane', () => {
    expect(appSource).toContain('} = { is: paneAccountMismatch, resolve: resolvePaneAccountMismatch }')
  })

  it('reads as awaiting on the pane only once Navide stopped answering it itself', () => {
    // 12-11: awaiting the moment it showed sent every switched pane to the
    // chat as "needs a confirmation" while the copy was seconds from done.
    // matchAwaitingInput alone matches the dialog, so it goes through the gate too.
    expect(poll).toContain('accountDialogAwaiting({ boxMatched: matchAwaitingInput(screenKey, screen), dialogUp: !!pane.accountMismatch, selfAnswering: !!pane.accountMismatch && accountMismatchSelfAnswering(pane) })')
    expect(poll.indexOf('syncPaneAccountMismatch(')).toBeLessThan(poll.indexOf('accountDialogAwaiting({'))
    const self = block('function accountMismatchSelfAnswering(', '\n}\n')
    expect(self).toContain('answeringAccountMismatchItself({')
    // The same test ends the automatic answers and tells the user.
    expect(sync).toContain('if (!accountMismatchSelfAnswering(pane)) {')
  })

  it('does not count an answer whose keys never reached the CLI, and never lets it throw', () => {
    // 12-11 01:07-01:13: terminal.input timed out under 33 restarts; each
    // throw escaped as an unhandled rejection and used up a try.
    const copy = settle.slice(settle.indexOf('if (copyOnAccountMismatch()) {'))
    expect(copy).toContain('} catch {')
    expect(copy).toContain('if (tried) tried.count = Math.max(0, tried.count - 1)')
  })
})

// IDA指揮 12-09: a queued message typed into a CLI still booting was read by
// the dialog, whose default row is Exit Claude Code.
describe('nothing is typed into the dialog', () => {
  it('holds messages while it is up and while a resumed pane boots', () => {
    expect(gate).toContain("if (pane.accountMismatch) return 'not-ready'")
    expect(gate).toContain("if (resumeTypingHeld(pane)) return 'starting'")
    // After the old boot hold, which a push channel announced early opens.
    expect(gate.indexOf('resumeBootHold(')).toBeLessThan(gate.indexOf('resumeTypingHeld(pane)'))
  })

  it('looks again right before the text goes out', () => {
    const send = inject.indexOf('const ackPending = await sendChunks()')
    const lastCheck = inject.lastIndexOf('if (accountDialogUp()) {', send)
    // After clearLeftoverPrompt, which waits and types.
    expect(lastCheck).toBeGreaterThan(inject.indexOf('await clearLeftoverPrompt('))
    expect(inject.slice(lastCheck, send)).not.toContain('await ')
  })

  it('presses no Enter into it, and does not type a message again after an Enter went out', () => {
    const loop = inject.slice(inject.indexOf('for (let attempt = 1; attempt <= MAX_SUBMITS; attempt++) {'))
    const check = loop.indexOf('if (accountDialogUp()) {')
    expect(check).toBeGreaterThan(-1)
    expect(check).toBeLessThan(loop.indexOf("data: '\\r'"))
    const branch = loop.slice(check, loop.indexOf('if (await updatePromptInTheWay()) return false'))
    expect(branch).toContain('if (attempt === 1) {')
    expect(branch).toContain('evidence.accountDialog = true')
    expect(branch).toContain("if (evidence) evidence.submit = 'unconfirmed'\n      return true")
    // The extra Enter of a collapsed paste asks too.
    expect(inject).toContain('if (accountDialogUp() || limitMenuUp() || enterIsTheirs() || await updatePromptInTheWay()) return false')
  })

  it('holds a task typed into a resumed pane the same way', () => {
    const kickoff = block('async function kickoffRequestedPane(', '\n}\n')
    const wait = kickoff.indexOf('await waitResumeTypingClear(paneId)')
    expect(wait).toBeGreaterThan(kickoff.indexOf('await waitForPromptReady(paneId, promptReadyTimeoutMs)'))
    expect(wait).toBeLessThan(kickoff.indexOf('runKickoffAttempts({'))
    const waiter = block('async function waitResumeTypingClear(', '\n}\n')
    expect(waiter).toContain('if (!pane || (!pane.accountMismatch && !resumeTypingHeld(pane))) return')
  })

  it('tells the user once every automatic answer has failed', () => {
    expect(sync).toContain('if (!ended.notified) {')
    const notify = block('function notifyAccountMismatchStuck(', '\n}\n')
    expect(notify).toContain('pipelineLog(')
    expect(notify).toContain('notifyRestore.toast(')
    expect(notify).toContain("sysNotify.notifyPaneState(pane.id, 'attention', title, body)")
  })

  it('reads the screen before the delivery gate in each tick', () => {
    const tickBody = block('_msgPumpTimer = window.setInterval(() => {', '}, 1000)')
    expect(tickBody.indexOf('pollAwaitingPanes()')).toBeLessThan(tickBody.indexOf('messaging.pump()'))
  })

  it('puts a message it stopped back at the head of the queue', () => {
    expect(deliver).toContain('if (!ok && (outcome.accountDialog || outcome.limitMenu)) {')
    const branch = deliver.slice(deliver.indexOf('if (!ok && (outcome.accountDialog || outcome.limitMenu)) {'))
    expect(branch.slice(0, branch.indexOf('\n  }\n'))).toContain('return null')
  })
})

describe('agents see the dialog and can answer it', () => {
  it('lists its rows in cli_get_status', () => {
    expect(getStatus).toContain("ref?.displayStatus === 'awaiting' || pane.accountMismatch")
    expect(getStatus).toContain('const options = mismatch ? mismatch.options : parseMenuOptions(screen)')
  })

  it('answers it by meaning before the numbered-menu keys', () => {
    expect(sendKeys.indexOf('answerAccountMismatch(a.answer.option')).toBeGreaterThan(-1)
    expect(sendKeys.indexOf('answerAccountMismatch(a.answer.option')).toBeLessThan(sendKeys.indexOf('resolveAnswerKeys({'))
    expect(sendKeys).toContain('if (answered.copied) noteAccountCopied(pane, from, mismatch.loggedInAs)')
    expect(sendKeys).toContain('accountMismatchDeps(pane), copyOnAccountMismatch())')
  })
})

// G5 (plan 0-2-55_72703f): Claude's "You've hit your limit" menu is numbered;
// a queued message starting with "3" would pick "Switch to usage credits".
describe('nothing is typed into the usage-limit menu', () => {
  const deliveryGate = block('function deliveryHoldKey(', '\n}\n')

  it('holds messages while the pane is out of quota or the menu is up', () => {
    expect(deliveryGate).toContain('paidMenuOnScreen(')
    expect(deliveryGate).toContain("return 'quota'")
    // Only the message gate: the switch's own continue types past it.
    expect(gate).not.toContain('quotaHoldsMessages(')
  })

  it('writes neither the text nor an Enter while it is on screen', () => {
    const check = inject.indexOf('if (limitMenuUp() || typingIsTheirs()) {')
    expect(check).toBeGreaterThan(-1)
    expect(check).toBeLessThan(inject.indexOf('const ackPending = await sendChunks()'))
    // Again right before the write, after clearLeftoverPrompt.
    const send = inject.indexOf('const preBytes = cleanBytes()')
    expect(inject.lastIndexOf('if (limitMenuUp() || typingIsTheirs()) {', send)).toBeGreaterThan(inject.lastIndexOf('await clearLeftoverPrompt({', send))
    // No Enter into it; after one Enter went out, the message is not typed again.
    const loop = inject.slice(inject.indexOf('for (let attempt = 1; attempt <= MAX_SUBMITS; attempt++) {'))
    const menu = loop.indexOf('if (limitMenuUp() || enterIsTheirs()) {')
    expect(menu).toBeGreaterThan(-1)
    expect(menu).toBeLessThan(loop.indexOf("data: '\\r'"))
    const branch = loop.slice(menu, loop.indexOf('if (await updatePromptInTheWay()) return false'))
    expect(branch).toContain('if (attempt === 1) {')
    expect(branch).toContain('evidence.limitMenu = true')
    expect(branch).toContain("if (evidence) evidence.submit = 'unconfirmed'\n      return true")
  })

  it('puts a message it stopped back at the head of the queue', () => {
    expect(deliver).toContain('if (!ok && (outcome.accountDialog || outcome.limitMenu)) {')
  })
})
