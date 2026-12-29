// ui.pane.getStatus and ui.pane.sendKeys read a pane's prompt by the CLI
// whose screen it shows: a remote or SSH pane runs its CLI elsewhere, and
// its own agentKey would make sendKeys refuse a box getStatus just reported.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const app = readFileSync(resolve(__dirname, '../../App.vue'), 'utf8')

function block(start: string, end: string): string {
  const from = app.indexOf(start)
  expect(from, start).toBeGreaterThan(-1)
  return app.slice(from, app.indexOf(end, from))
}

describe('the relay reads and answers a pane by its screen CLI', () => {
  const getStatus = block("registerCommand('ui.pane.getStatus'", '\n})\n')
  const sendKeys = block("registerCommand('ui.pane.sendKeys'", '\n})\n')

  it('keys every screen reading on paneScreenAgentKey', () => {
    for (const body of [getStatus, sendKeys]) {
      const keyed = body.match(/\b(?:readAccountMismatch|awaitingCommandText|optionScopesFor|resolveAnswerKeys)\(/g) ?? []
      expect(keyed.length).toBeGreaterThan(0)
      expect(body).not.toMatch(/agentKey: pane\.agentKey,/)
      expect(body).not.toMatch(/\((?:readAccountMismatch|awaitingCommandText|optionScopesFor)\(pane\.agentKey/)
    }
    expect(sendKeys).toContain('agentKey: paneScreenAgentKey(pane) ?? pane.agentKey,')
  })

  it('tells the pane which box was answered, as it was before the keys went in', () => {
    const read = sendKeys.indexOf('const answeredBox = screenTail()')
    expect(read).toBeGreaterThan(-1)
    expect(read).toBeLessThan(sendKeys.indexOf('await writeAnswerSteps('))
    expect(sendKeys).toContain("ref.noteAnswerKeys?.(resolved.keys, matchAwaitingInput(paneScreenAgentKey(pane) ?? pane.agentKey, answeredBox) ? answeredBox : undefined)")
    expect(app).toContain('markNeedsInput?.(ev.notification_type)')
  })

  it('counts the keys before the first one goes in, as they can stop half way', () => {
    const counted = sendKeys.indexOf('relayedKeysAt.set(ref.sessionId as string, Date.now())')
    expect(counted).toBeGreaterThan(-1)
    expect(counted).toBeLessThan(sendKeys.indexOf('await writeAnswerSteps('))
  })

  it('names the process that asked, and presses nothing for one that has been replaced', () => {
    expect(getStatus).toContain('awaitingRun: ref.sessionId as string')
    const check = sendKeys.indexOf('if (askedByFormerRun(a.expected, ref.sessionId as string)) {')
    expect(check).toBeGreaterThan(-1)
    // Before every way in: the account dialog's rows and the CLI's own keys.
    expect(check).toBeLessThan(sendKeys.indexOf('answerAccountMismatch('))
    expect(check).toBeLessThan(sendKeys.indexOf('writeAnswerSteps('))
  })
})
