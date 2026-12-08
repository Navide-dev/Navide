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

describe('a session that belongs to another account', () => {
  it('is read off every awaiting poll and kept on the pane', () => {
    expect(poll).toContain('syncPaneAccountMismatch(pane, screenKey, screen)')
    expect(sync).toContain('pane.accountMismatch = { startedAs: read.startedAs, loggedInAs: read.loggedInAs, since: Date.now() }')
    // Gone from the screen clears it, unless an answer is still being typed.
    expect(sync).toContain('if (pane.accountMismatch && !accountMismatchInFlight.has(pane.id)) pane.accountMismatch = undefined')
  })

  it('is answered on its own only when copying is allowed', () => {
    expect(sync).toContain('if (copyOnAccountMismatch()) void resolvePaneAccountMismatch(pane.id)')
    const copy = settle.indexOf('if (copyOnAccountMismatch()) {')
    expect(copy).toBeGreaterThan(-1)
    expect(copy).toBeLessThan(settle.indexOf('copySessionToCurrentLogin('))
  })

  it('remembers the session it copied from, so the copy\'s id is adopted', () => {
    expect(settle).toContain('if (from) pane.accountCopiedFrom = from')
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
    expect(settle).toContain('const slot = accountWithLogin(pane.agentKey, loggedInAs)')
    expect(settle).toContain("markAccountCopied(paneId, slot === undefined ? '' : accountDisplayName(")
  })

  it('plugs into cli_rebuild_pane', () => {
    expect(appSource).toContain('} = { is: paneAccountMismatch, resolve: resolvePaneAccountMismatch }')
  })
})
