// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// 0.2.55 VM #30: switched to an account that is not signed in, then back to
// the built-in default. The backend ran B22 in the other account's dir (its
// pin had no signed-in dir), the window kept "__default__" on the pane, and
// the pane check compared "__default__" with "__default__". Source-read like
// the other App.*.test.ts files; the notice rule is pinned in
// lib/__tests__/accountFollowPanes.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(start: string, end: string): string {
  const at = appSource.indexOf(start)
  expect(at, start).toBeGreaterThan(-1)
  return appSource.slice(at, appSource.indexOf(end, at))
}

describe('the account a claude pane really runs on', () => {
  const resolved = block("backend.on('pane.account_resolved'", '\n})\n')

  it('is read back onto the pane from the terminal, on every spawn and rebuild', () => {
    expect(resolved).toContain('pane.profileId = ev.profile_id')
    expect(resolved).toContain('accountResolvedPanes.add(pane.id)')
  })

  it('is not overwritten by the record of a fresh spawn', () => {
    expect(appSource).toContain(
      'if (spawnedPane && recordedPin && !accountResolvedPanes.has(paneId)) spawnedPane.profileId = recordedPin')
  })

  it('is what the pane check (#30) compares with the live account', () => {
    const input = block('function paneRecoveryInput(', '\n}\n')
    expect(input).toContain('pane.profileId !== live')
  })

  it('is told to the user when it is not the account asked for', () => {
    expect(resolved).toContain('accountSubstitutionNotice({ picked, requested, resolved: ev.profile_id, live })')
    expect(block('function accountSubstitutedToast(', '\n}\n')).toContain("i18n.global.t('account-follow.account-substituted'")
  })

  it('knows a chosen account from one a following pane carries along', () => {
    expect(block('async function onManualSpawn(', '\n}\n')).toContain(
      'if (paneId && payload.profileId && payload.agentKey === FOLLOW_SWITCH_AGENT) noteAccountPicked(paneId)')
    expect(block('async function rebuildPaneViaResume(', '\n}\n')).toContain(
      'if (newId && explicitPin && snap.agentKey === FOLLOW_SWITCH_AGENT) noteAccountPicked(newId)')
    // Whichever comes first, the report or the caller's word.
    const note = block('function noteAccountPicked(', '\n}\n')
    expect(note).toContain('accountResolvedLate.get(paneId)')
    expect(note).toContain('accountPickedSpawns.add(paneId)')
    expect(resolved).toContain('accountResolvedLate.set(pane.id, { requested, resolved: ev.profile_id })')
  })
})
