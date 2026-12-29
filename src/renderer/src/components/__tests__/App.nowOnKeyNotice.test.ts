// @vitest-environment happy-dom
import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { appFunctions, harness, resolved, text } from './followLoginHarness'

// When a pane goes on by an API key, the user is told that it charges.
describe('a pane that goes back to the live login and runs on an API key', () => {
  it('a pane out of quota that runs on a key says it charges, not that it is on the login', async () => {
    const h = harness('key')
    await h.fns.releaseExhaustedPin(h.panes.value[0])
    expect(h.said()).toEqual(['account-follow.now-on-key:Work key'])
  })

  it('"make all follow" and the follow switch of one pane name the key once', async () => {
    const all = harness('key', 3)
    await all.fns.unpinAllAccountPanes()
    expect(all.said()).toEqual(['account-follow.now-on-key:Work key'])
    const one = harness('key')
    await one.fns.toggleAccountPin('p1')
    expect(one.said()).toEqual(['account-follow.now-on-key:Work key'])
  })
})

describe('a pane that is reopened without naming an account and gets an API key', () => {
  function reopened(now: string[], agentKey = 'claude', started = true) {
    const toast = vi.fn()
    const keyNoticesDue = new Map<string, string | undefined>()
    const accountResolvedPanes = { has: () => started }
    const fns = appFunctions(['tellReopenedOnKey', 'tellPanesOffLogin'], {
      panes: ref(now.map((profileId, i) => ({ id: `p${i}`, agentKey, profileId }))),
      keyAccounts: new Set(['key', 'key-2']), keysTold: new Set(), keyNoticesDue, accountResolvedPanes, FOLLOW_SWITCH_AGENT: 'claude', DEFAULT_SLOT_ID: '__default__',
      cliProfilesApi: { defaultProfileId: () => 'login' }, followAccountLabel: (id: string) => id, notifyRestore: { toast },
      i18n: { global: { t: (key: string, args?: { name: string }) => (args ? `${key}:${args.name}` : key) } },
    })
    return { fns, keyNoticesDue, said: () => toast.mock.calls.map(([message]) => message) }
  }

  it('waits for the report of a pane whose CLI has not started, on a reopen and on a move', () => {
    const h = reopened(['login', 'login'], 'claude', false)
    h.fns.tellReopenedOnKey('p0', 'login')
    h.fns.tellPanesOffLogin(['p1'])
    expect(h.said()).toEqual([])
    expect([...h.keyNoticesDue]).toEqual([['p0', 'login'], ['p1', undefined]])
  })

  it('is told that it charges, once per key however many panes come back', () => {
    const h = reopened(['key', 'key', 'key-2'])
    for (const id of ['p0', 'p1', 'p2']) h.fns.tellReopenedOnKey(id, 'login')
    expect(h.said()).toEqual(['account-follow.now-on-key:key', 'account-follow.now-on-key:key-2'])
  })

  it('is not told again right after a move that said it', () => {
    const h = reopened(['key', 'key'])
    h.fns.tellPanesOffLogin(['p0'])
    h.fns.tellReopenedOnKey('p1', 'login')
    expect(h.said()).toEqual(['account-follow.now-on-key:key'])
  })

  it('says nothing for a pane that was on that key, or runs on a subscription', () => {
    const h = reopened(['key', 'login', 'other'])
    h.fns.tellReopenedOnKey('p0', 'key')
    h.fns.tellReopenedOnKey('p1', 'other')
    h.fns.tellReopenedOnKey('p2', 'login')
    h.fns.tellReopenedOnKey('gone', 'login')
    expect(h.said()).toEqual([])
    const codex = reopened(['key'], 'codex')
    codex.fns.tellReopenedOnKey('p0', '')
    expect(codex.said()).toEqual([])
  })

  it('is asked on every way back: a restore, a rebuild and a clean rebuild', () => {
    expect(text('spawnRestoredPane')).toContain('if (!opts.followLogin) tellReopenedOnKey(paneId, saved.profile_id)')
    expect(text('rebuildPaneViaResume')).toContain('if (opts?.profileId === undefined || (opts.profileId === \'\' && opts.forAccount)) tellReopenedOnKey(newId, snap.profileId)')
    expect(text('rebuildPaneClean')).toContain('tellReopenedOnKey(newId, snap.profileId)')
  })

  it('gives the notice that waited for its report, once', () => {
    const due = new Map<string, string | undefined>([['p', 'login'], ['q', 'login']])
    const told = vi.fn()
    resolved('key', true, '', due, told)
    expect(told.mock.calls).toEqual([['p', 'login']])
    expect([...due.keys()]).toEqual(['q'])
    const none = vi.fn()
    resolved('key', true, '', new Map(), none)
    expect(none).not.toHaveBeenCalled()
  })
})
