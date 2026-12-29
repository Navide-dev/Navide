// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { ref, watch } from 'vue'
import { parse } from 'vue/compiler-sfc'
import { isAccountFixed, releasesPinOnLimit } from '../../lib/accountFollowPanes'
import { runFollowSwitchBatch } from '../../lib/accountFollowSwitch'
import { appFunctions, harness, resolved, runWatch, text } from './followLoginHarness'

const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

// A claude pane put back on the live login is no new pane: the start says so,
// or the backend gives it the API key chosen for new panes. Runs the real App
// functions with IO replaced at their boundaries.
describe('what the user is told when a pane goes back to the live login', () => {
  it('a pane out of quota keeps the sentence it had when it runs on the login', async () => {
    const h = harness('login')
    await h.fns.releaseExhaustedPin(h.panes.value[0])
    expect(h.rebuild).toHaveBeenCalledWith('p1', expect.objectContaining({ profileId: '' }))
    expect(h.said()).toEqual(['account-follow.pin-released'])
  })

  it('names the account that ran out only when that is why the pane moves, not when the user asked', async () => {
    const ranOut = harness('login')
    await ranOut.fns.releaseExhaustedPin(ranOut.panes.value[0])
    expect(ranOut.rebuild.mock.calls[0][1]?.spentAccount).toBe('spent')
    const all = harness('login')
    await all.fns.unpinAllAccountPanes()
    expect(all.rebuild.mock.calls[0][1]?.spentAccount).toBeUndefined()
    const one = harness('login')
    await one.fns.toggleAccountPin('p1')
    expect(one.rebuild.mock.calls[0][1]?.spentAccount).toBeUndefined()
  })

  it('a pane out of quota that runs on a key is not said to be on the login', async () => {
    const h = harness('key')
    await h.fns.releaseExhaustedPin(h.panes.value[0])
    expect(h.said()).not.toContain('account-follow.pin-released')
  })

  it('a pane out of quota that stays on its account is not said to have moved', async () => {
    const h = harness('spent')
    await h.fns.releaseExhaustedPin(h.panes.value[0])
    expect(h.rebuild).toHaveBeenCalled()
    expect(h.said()).toEqual([])
  })

  it('a pane out of quota that runs on another subscription says which', async () => {
    const h = harness('other')
    await h.fns.releaseExhaustedPin(h.panes.value[0])
    expect(h.said()).toEqual(['cli-account.folder-login-takeover:other'])
  })

  it('a pane the user made follow is told which other subscription it runs on, once', async () => {
    const one = harness('other')
    await one.fns.toggleAccountPin('p1')
    expect(one.said()).toEqual([expect.stringMatching(/:other$/)])
    const all = harness('other', 3)
    await all.fns.unpinAllAccountPanes()
    expect(all.said()).toEqual([expect.stringMatching(/:other$/)])
  })

  it('a pane that did not move is not said to have', async () => {
    const h = harness(undefined)
    await h.fns.releaseExhaustedPin(h.panes.value[0])
    expect(h.said()).toEqual([])
  })

  it('"make all follow" reopens every pane on the login', async () => {
    const onLogin = harness('login', 3)
    await onLogin.fns.unpinAllAccountPanes()
    expect(onLogin.rebuild.mock.calls.map(([id, opts]) => [id, opts?.profileId])).toEqual([['p1', ''], ['p2', ''], ['p3', '']])
    expect(onLogin.said()).toEqual([])
  })

  // Opened while a key stood in for the spent login: it follows, on the key.
  it('"make all follow" takes along the panes that follow but run on a key, and no other following one', async () => {
    const h = harness('login', 4, { following: ['p2', 'p3', 'p4'] })
    h.panes.value[1].profileId = 'key'
    h.panes.value[2].profileId = 'login'
    Object.assign(h.panes.value[3], { profileId: 'key', isLogin: true })
    await h.fns.unpinAllAccountPanes()
    expect(h.rebuild.mock.calls.map(([id, opts]) => [id, opts?.profileId])).toEqual([['p1', ''], ['p2', '']])
    expect(h.said()).toEqual([])
  })

  it('"make all follow" leaves them while the active account is that key', async () => {
    const h = harness('key', 1, { following: ['p1'], active: 'key' })
    h.panes.value[0].profileId = 'key'
    await h.fns.unpinAllAccountPanes()
    expect(h.rebuild).not.toHaveBeenCalled()
  })

  it('counts them by the account their running CLI is on, for the badge', () => {
    const at = app.indexOf('provide(accountPinKey, {')
    expect(app.slice(at, app.indexOf('\n})\n', at))).toContain('onKeyCount: () => panes.value.filter(paneFollowsOnKey).length,')
    const panes: any[] = [
      { id: 'p1', agentKey: 'claude', realized: true, profileId: 'login' },
      { id: 'p2', agentKey: 'claude', realized: true, profileId: 'key' },
      { id: 'p3', agentKey: 'claude', realized: false, profileId: 'key' },
      { id: 'p4', agentKey: 'codex', realized: true, profileId: 'key' },
    ]
    const { paneFollowsOnKey } = appFunctions(['paneFollowsOnKey'], {
      accountFollow: { has: () => true }, FOLLOW_SWITCH_AGENT: 'claude', paneRefs: { p1: { runsOnAccount: 'key' } },
      cliProfilesApi: { defaultProfileId: () => 'login', profilesForAgent: () => [{ id: 'login' }, { id: 'key', authKind: 'api-key' }] },
    })
    expect(panes.filter(paneFollowsOnKey).map((p) => p.id)).toEqual(['p1', 'p2'])
  })

  it('"make all follow" says nothing for a pane still fixed to a key because it could not reopen', async () => {
    const h = harness(undefined)
    h.panes.value[0].profileId = 'key'
    await h.fns.unpinAllAccountPanes()
    expect(h.said()).toEqual([])
  })

  it('the follow switch of one pane reopens it on the login', async () => {
    const onLogin = harness('login')
    await onLogin.fns.toggleAccountPin('p1')
    expect(onLogin.rebuild).toHaveBeenCalledWith('p1', expect.objectContaining({ profileId: '', freshWhenNoTranscript: true }))
    expect(onLogin.said()).toEqual([])
  })
})

describe('a pane that waits to leave its spent account', () => {
  function waiting() {
    const panes = ref<any[]>([{ id: 'p1', agentKey: 'claude', realized: true, profileId: 'spent' }])
    const active = ref('login')
    const busy = ref(true)
    const following = new Set<string>()
    const accountFollow = {
      has: (id: string) => following.has(id), add: (id: string) => following.add(id), remove: (id: string) => following.delete(id),
    }
    const outcome: { failure?: string } = {}
    const rebuild = vi.fn(async (id: string, _opts?: Record<string, any>) => {
      // The backend is asked on behalf of a pane that follows from now on.
      expect(following.has(id)).toBe(true)
      if (outcome.failure) return outcome.failure
      panes.value = panes.value.map((p) => (p.id === id ? { ...p, id: `${id}-new`, profileId: 'other' } : p))
      return undefined
    })
    const leavingSpent = new Map<string, string>()
    const cliProfilesApi = {
      loaded: { value: true }, defaultProfileId: () => active.value, newPaneProfileId: () => active.value,
      profilesForAgent: () => [{ id: 'login' }, { id: 'other' }, { id: 'key', authKind: 'api-key' }],
    }
    const fns = appFunctions(['releaseExhaustedPin', 'pinReleasable', 'claudeKeyActive', 'moveFollowPanes', 'paneAccountFixed', 'switchLeftBehind', 'newPanesStartOnKey', 'onKeyForNewPanes'], {
      panes, accountFollow, leavingSpent, cliProfilesApi, isAccountFixed, releasesPinOnLimit, runFollowSwitchBatch,
      rebuildTakingDraft: rebuild, followPaneBusy: () => busy.value, limitLeftIdle: () => false, noteLimitStopped: () => {}, followDirSignedIn: () => true,
      quotaFailover: { state: { value: { policy: { mode: 'auto' } } } }, paneCanRebuild: () => true, paneIsDead: () => false,
      switchPending: { follows: () => false }, accountFollowOffered: { value: true },
      followPaneInput: (p: any) => ({ name: p.id }), followAccountLabel: (id: string) => id, followSessions: () => new Map(),
      followPaneNow: (id: string) => panes.value.find((p) => p.id === id || p.id === `${id}-new`)?.id ?? null,
      tellPanesOffLogin: () => true, notifyRestore: { toast: vi.fn() }, i18n: { global: { t: (key: string) => key } },
      pipelineLog: vi.fn(), FOLLOW_SWITCH_AGENT: 'claude', DEFAULT_SLOT_ID: '__default__',
      switchHoldsDraft: () => false, sendUnreadReplies: async () => {},
    })
    runWatch('claudeKeyActive', { watch, claudeKeyActive: fns.claudeKeyActive, panes, leavingSpent, accountFollow })
    return { panes, active, busy, following, rebuild, outcome, fns, pane: () => panes.value[0] }
  }

  it('is not taken along by the check after a switch to a key, and leaves with its account named once it is free', async () => {
    vi.useFakeTimers()
    try {
      const w = waiting()
      const moved = w.fns.releaseExhaustedPin(w.pane())
      await vi.advanceTimersByTimeAsync(4_000)
      w.active.value = 'key'
      expect(w.fns.switchLeftBehind(w.pane())).toBe(false)
      expect(w.fns.paneAccountFixed(w.pane())).toBe(true)
      expect(w.rebuild).not.toHaveBeenCalled()

      w.busy.value = false
      await vi.advanceTimersByTimeAsync(4_000)
      await moved
      expect(w.rebuild.mock.calls).toEqual([['p1', { profileId: '', reopenReason: 'account-move', suppressBusyToast: true, spentAccount: 'spent', tellStopped: true, forceWhenRunning: false, heldBeforeKill: expect.any(Function), switchCause: 'spent-pin' }]])
    } finally { vi.useRealTimers() }
  })

  it('is taken along by a switch to another subscription, also after a key was active', async () => {
    const w = waiting()
    void w.fns.releaseExhaustedPin(w.pane())
    w.active.value = 'other'
    expect(w.fns.switchLeftBehind(w.pane())).toBe(true)
    w.active.value = 'key'
    expect(w.fns.switchLeftBehind(w.pane())).toBe(false)
    w.active.value = 'login'
    expect(w.fns.switchLeftBehind(w.pane())).toBe(true)
    w.panes.value = []
  })

  it('stays fixed when it could not be reopened, whichever came first, the key or the failure', async () => {
    const keyFirst = waiting()
    keyFirst.busy.value = false
    keyFirst.outcome.failure = 'not-resumable'
    const first = keyFirst.fns.releaseExhaustedPin(keyFirst.pane())
    keyFirst.active.value = 'key'
    await first
    expect(keyFirst.fns.paneAccountFixed(keyFirst.pane())).toBe(true)

    const keyLater = waiting()
    keyLater.busy.value = false
    keyLater.outcome.failure = 'not-resumable'
    await keyLater.fns.releaseExhaustedPin(keyLater.pane())
    keyLater.active.value = 'key'
    expect(keyLater.fns.paneAccountFixed(keyLater.pane())).toBe(true)
  })

  it('is waited for once, however often it is seen to be out of quota', async () => {
    vi.useFakeTimers()
    try {
      const w = waiting()
      const moved = w.fns.releaseExhaustedPin(w.pane())
      await w.fns.releaseExhaustedPin(w.pane())
      w.active.value = 'key'
      await w.fns.releaseExhaustedPin(w.pane())
      w.active.value = 'login'
      await w.fns.releaseExhaustedPin(w.pane())
      w.busy.value = false
      await vi.advanceTimersByTimeAsync(4_000)
      await moved
      expect(w.rebuild).toHaveBeenCalledTimes(1)
    } finally { vi.useRealTimers() }
  })
})

describe('the start says that the pane goes back to the live login', () => {
  it('only a rebuild that names the live login does, not an ordinary one', () => {
    // '' is "the live login"; no account at all is an ordinary rebuild.
    expect(text('rebuildPaneViaResume')).toContain("followLogin: opts?.profileId === '',")
  })

  it('spawnPane passes it to the backend, and sends nothing for every other start', () => {
    expect(text('spawnPane')).toContain('...(opts.followLogin ? { follow_login: true } : {}),')
    expect(text('spawnPane')).toContain('...(opts.spentAccount ? { spent_account: opts.spentAccount } : {}),')
    expect(text('rebuildPaneViaResume')).toContain('spentAccount: opts?.spentAccount,')
  })

  it('a restore that let go of a spent pin says it, and says when the pane runs on a key', () => {
    const body = text('performRealizeRestoredPane')
    expect(body).toContain('followLogin: pinReleased,')
    expect(text('spawnRestoredPane')).toContain('followLogin: opts.followLogin,')
    expect(body).toContain('spentAccount: pinReleased ? saved.profile_id || undefined : undefined,')
    expect(text('spawnRestoredPane')).toContain('spentAccount: opts.spentAccount,')
    const released = body.slice(body.indexOf('if (launched && pinReleased) {'))
    expect(released.slice(0, released.indexOf('\n    }'))).toContain('tellPanesOffLogin([newId])')
  })
})

/** What else rekeyLineage hands on, none of it looked at here. */
const otherRekeys = () => ({
  carriedDrafts: { rekey: vi.fn() }, switchConversations: { rekey: vi.fn() }, unreadReplies: { rekey: vi.fn() },
  turnTextGate: { rekey: vi.fn() }, switchCutBackground: new Map<string, string[]>(), resumeOpenSwitch: vi.fn(),
})

describe('a pane that named no account and does not run on the live login', () => {
  it('is fixed to the subscription it was put on, so that nothing takes it back to the spent login', () => {
    expect(resolved('other', true)).toHaveBeenCalledWith('p')
  })

  it('is not made to follow again by the flag of the pane it replaces', () => {
    const following = new Set(['old', 'old-2'])
    const fns = appFunctions(['rekeyLineage', 'paneContinueState'], {
      paneContinueTold: new Map(), runSlots: { rekey: vi.fn() }, paneContinues: { rekey: vi.fn() }, panes: ref([]), spawnHistory: ref([]), ...otherRekeys(),
      rekeyChildren: () => false, panesFixedOffLogin: new Set(['new']),
      accountFollow: {
        rekey: (from: string, to: string) => { if (following.delete(from)) following.add(to) },
        remove: (id: string) => following.delete(id),
      },
    })
    fns.rekeyLineage('old', 'new')
    fns.rekeyLineage('old-2', 'new-2')
    expect([...following]).toEqual(['new-2'])
  })

  it('shows its follow switch off once it is fixed there, so that it can be turned on again', () => {
    const following = new Set(['old'])
    const panesFixedOffLogin = new Set<string>()
    const accountFollow = {
      has: (id: string) => following.has(id), remove: (id: string) => following.delete(id),
      rekey: (from: string, to: string) => { if (following.delete(from)) following.add(to) },
    }
    const pane = { id: 'new', agentKey: 'claude', profileId: 'other' }
    const fns = appFunctions(['rekeyLineage', 'paneContinueState', 'paneAccountFollow', 'paneAccountFixed'], {
      paneContinueTold: new Map(), runSlots: { rekey: vi.fn() }, paneContinues: { rekey: vi.fn() }, panes: ref([]), spawnHistory: ref([]), ...otherRekeys(),
      rekeyChildren: () => false, panesFixedOffLogin, accountFollow, isAccountFixed,
      accountFollowOffered: { value: true }, FOLLOW_SWITCH_AGENT: 'claude', followDirSignedIn: () => true,
    })
    // A new pane without an account starts out following; then its report comes.
    following.add('new')
    expect(fns.paneAccountFollow(pane)).toBe('follow')
    accountFollow.remove('new')
    panesFixedOffLogin.add('new')
    fns.rekeyLineage('old', 'new')
    expect(fns.paneAccountFollow(pane)).toBe('fixed')
  })

  it('keeps following in every other case', () => {
    expect(resolved('login', false)).not.toHaveBeenCalled()
    // A switch that landed between the start and this report.
    expect(resolved('other', false)).not.toHaveBeenCalled()
    expect(resolved('key', true)).not.toHaveBeenCalled()
    expect(resolved('other', true, 'other')).not.toHaveBeenCalled()
  })
})

// Only a new pane the user opens may start on the API key chosen for new panes:
// one that is rebuilt, by their own hand too, stays on the account it had. The backend's half is in
// backend/tests/test_claude_follow_login.py.
describe('a pane that is reopened says so, whoever asked', () => {
  const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

  it('the shared rebuild says it by itself, and spawnPane passes it on', () => {
    expect(text('rebuildPaneViaResume')).toContain("reopenedFrom: snap.profileId ?? '',")
    expect(text('rebuildPaneClean')).toContain("reopenedFrom: snap.profileId ?? '',")
    expect(text('spawnRestoredPane')).toContain("reopenedFrom: saved.profile_id ?? '',")
    expect(text('spawnPane')).toContain('...(opts.reopenedFrom !== undefined ? { reopened_from: opts.reopenedFrom, reopen_reason: opts.reopenReason ?? \'\' } : {}),')
  })

  it('these are the only rebuilds the user presses for', () => {
    // The press decides what a rebuild may interrupt, not the account.
    const pressed = app.split('\n').filter((line) => /rebuildPaneViaResume\(.*byUser: true/.test(line)).map((line) => line.trim())
    expect(pressed).toEqual([
      'await rebuildPaneViaResume(action.paneId, { byUser: true })', // the backend-restart notice's Rebuild
      'if (await rebuildPaneViaResume(paneId, { freshWhenNoTranscript: true, byUser: true }) === undefined) mcpReconnected(paneId)', // Reconnect
      'rebuild: (paneId: string) => { void rebuildPaneViaResume(paneId, { byUser: true, tellStopped: true }) },', // the changed-settings notice
      'const failure = await rebuildPaneViaResume(id, { suppressBusyToast: true, byUser: true, tellStopped: true, forceWhenRunning })', // rebuild all of a tab or project
      'if (resumes) await rebuildPaneViaResume(paneId, { byUser: true, openedByHand: true, tellStopped: true, freshWhenGone: refused })', // Restart on a pane that did not start
      "if ((await rebuildPaneViaResume(id, { suppressBusyToast: true, byUser: true, tellStopped: true, forceWhenRunning })) === 'busy') busyCount++", // the selected panes
      'void rebuildPaneViaResume(pane.id, { suppressBusyToast: true, forceWhenRunning: true, byUser: true })', // after the CLI install dialog
      '@rebuild="(id) => rebuildPaneViaResume(id, { byUser: true })"', // a pane's button in the sidebar
      '@rebuild="rebuildPaneViaResume(p.id, { byUser: true, tellStopped: true })"', // the pane's own button
    ])
  })

  // The other way round: from everything a press can reach, so that a new
  // button that forgets to say so is found too.
  it('no press reaches a rebuild that does not say it is one', () => {
    const { template, scriptSetup } = parse(app).descriptor
    const handlers = [...template!.content.matchAll(/[@:][\w:.-]+="([^"]*\brebuildPaneViaResume\b[^"]*)"/g)].map((m) => m[1])
    expect(handlers).toHaveLength(2)
    for (const handler of handlers) expect(handler).toMatch(/rebuildPaneViaResume\(\w+(\.\w+)?, \{ byUser: true(, tellStopped: true)? \}\)/)

    // A function that rebuilds without saying who asked, nor on which account,
    // is for Navide itself: the template must not call it.
    const ast = ts.createSourceFile('App.ts', scriptSetup!.content, ts.ScriptTarget.Latest, true)
    const silent = ast.statements.filter(ts.isFunctionDeclaration).filter((fn) => {
      let found = false
      const visit = (node: ts.Node): void => {
        if (ts.isCallExpression(node) && node.expression.getText(ast) === 'rebuildPaneViaResume'
          && !/\b(byUser|profileId)\b/.test(node.getText(ast))) found = true
        ts.forEachChild(node, visit)
      }
      visit(fn)
      return found
    }).map((fn) => fn.name!.text)
    expect(silent).toContain('flushPtyLostResumes')
    // It names the account only when the check is about one.
    for (const name of [...silent, 'remedyPane']) expect(template!.content, name).not.toMatch(new RegExp(`\\b${name}\\b`))
  })

  it('the shortcut counts only as a key press: an agent can run the command too', () => {
    const at = app.indexOf("registerCommand('workbench.action.rebuildFocusedPane'")
    const body = app.slice(at, app.indexOf('\n})\n', at))
    expect(body).toContain('async (_args, event) =>')
    expect(body).toContain('{ byUser: !!event, reopenReason: \'agent-rebuild\', tellStopped: true }')
  })

  it('a rescue counts when the user asked for it, not the sweep nor an agent', () => {
    expect(text('rescuePane')).toContain("byUser: trigger === 'manual' })")
    expect(text('resumePaneInPlace')).toContain('byUser: opts.byUser,')
  })

  it('a pane the user opens says nothing', () => {
    // The one mark is for the conversation that goes on after a quota switch: the
    // user agreed to that account. It is absent from every other pane they open.
    expect(text('onManualSpawn').match(/reopenedFrom.*?,/g)).toEqual(["reopenedFrom: quota ? '' : undefined,"])
  })
})
