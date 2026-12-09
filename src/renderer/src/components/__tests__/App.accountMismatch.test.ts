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
    expect(sync).toContain('tried.count >= ACCOUNT_MISMATCH_MAX_TRIES || Date.now() - tried.at < ACCOUNT_MISMATCH_RETRY_MS')
    expect(sync).toContain('void resolvePaneAccountMismatch(pane.id)')
    const copy = settle.indexOf('if (copyOnAccountMismatch()) {')
    expect(copy).toBeGreaterThan(-1)
    expect(copy).toBeLessThan(settle.indexOf('copySessionToCurrentLogin('))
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

  it('reads as awaiting on the pane whichever way it is drawn', () => {
    expect(poll).toContain('|| !!pane.accountMismatch')
    expect(poll.indexOf('syncPaneAccountMismatch(')).toBeLessThan(poll.indexOf('|| !!pane.accountMismatch'))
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

  it('writes neither the text nor an Enter while it is on screen', () => {
    const check = inject.indexOf('if (accountDialogUp()) {')
    expect(check).toBeGreaterThan(-1)
    expect(check).toBeLessThan(inject.indexOf('const ackPending = await sendChunks()'))
    // Every Enter of the submit loop asks updatePromptInTheWay first.
    const inTheWay = block('const updatePromptInTheWay = async', '\n  }\n')
    expect(inTheWay.indexOf('if (accountDialogUp()) {')).toBeLessThan(inTheWay.indexOf('updatePromptOnScreen(paneId)'))
  })

  it('puts a message it stopped back at the head of the queue', () => {
    expect(deliver).toContain('if (!ok && outcome.accountDialog) {')
    const branch = deliver.slice(deliver.indexOf('if (!ok && outcome.accountDialog) {'))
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
    expect(sendKeys).toContain('startupPromptDeps(pane.agentKey, pane.id), copyOnAccountMismatch())')
  })
})
