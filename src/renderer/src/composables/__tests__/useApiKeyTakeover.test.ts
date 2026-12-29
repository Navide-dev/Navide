import { readdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { effectScope, nextTick, ref } from 'vue'
import { loginSpent, reopenOnKey, useApiKeyTakeover, useLoginResetNotice } from '../useApiKeyTakeover'
import type { UsageSnapshot, UsageWindow } from '../useUsage'

function harness() {
  let listener: ((raw: unknown) => void) | undefined
  const unsubscribe = vi.fn()
  const backend = {
    on: (type: string, cb: (raw: unknown) => void) => {
      expect(type).toBe('quota_failover.api_key_takeover')
      listener = cb
      return unsubscribe
    },
  }
  const deps = {
    ownsPane: (id: string) => id !== 'other-window',
    reopen: vi.fn(async (_paneId: string, _profileId: string, _offLimitMenu?: boolean): Promise<unknown> => undefined),
    announce: vi.fn(),
    announceFolderLogin: vi.fn(),
  }
  const scope = effectScope()
  scope.run(() => useApiKeyTakeover(backend as never, deps))
  return { fire: (raw: unknown) => listener!(raw), deps, scope, unsubscribe }
}

describe('useApiKeyTakeover', () => {
  it('reopens only the panes this window owns', async () => {
    const { fire, deps } = harness()
    fire({ profileId: 'k1', name: 'Project', paneIds: ['p1', 'other-window', 'p2'] })
    await vi.waitFor(() => expect(deps.announce).toHaveBeenCalledWith('Project', 0))
    expect(deps.reopen.mock.calls).toEqual([['p1', 'k1'], ['p2', 'k1']])
  })

  it('reopens on a folder login the same way, and does not call it paid', async () => {
    const { fire, deps } = harness()
    deps.reopen.mockImplementation(async (paneId: string) => (paneId === 'p2' ? 'busy' : undefined))
    fire({ profileId: 'w1', name: 'Work', paneIds: ['p1', 'p2'], paid: false })
    await vi.waitFor(() => expect(deps.announceFolderLogin).toHaveBeenCalledWith('Work', 1))
    expect(deps.reopen.mock.calls).toEqual([['p1', 'w1'], ['p2', 'w1']])
    expect(deps.announce).not.toHaveBeenCalled()
  })

  it('reopens following the active account when the panes join it', async () => {
    const { fire, deps } = harness()
    fire({ profileId: 'c1', name: 'Active', paneIds: ['p1'], paid: false, follow: true })
    await vi.waitFor(() => expect(deps.announceFolderLogin).toHaveBeenCalledWith('Active', 0))
    expect(deps.reopen.mock.calls).toEqual([['p1', '']])
  })

  it('says which panes stay when those on the limit menu are to', async () => {
    const { fire, deps } = harness()
    fire({ profileId: 'k1', name: 'Project', paneIds: ['p1'], paid: true, offLimitMenu: false })
    fire({ profileId: 'k1', name: 'Project', paneIds: ['p2'], paid: true, offLimitMenu: true })
    await vi.waitFor(() => expect(deps.announce).toHaveBeenCalledTimes(2))
    expect(deps.reopen.mock.calls).toEqual([['p1', 'k1', false], ['p2', 'k1']])
  })

  it('passes on that the user had chosen this key for new panes, and nothing otherwise', async () => {
    const { fire, deps } = harness()
    fire({ profileId: 'k1', name: 'Project', paneIds: ['p1'], paid: true, usersChoice: true })
    fire({ profileId: 'k1', name: 'Other', paneIds: ['p1'], paid: true, usersChoice: false })
    await vi.waitFor(() => expect(deps.announce).toHaveBeenCalledTimes(2))
    expect(deps.announce.mock.calls).toEqual([['Project', 0, 'chosen'], ['Other', 0]])
  })

  it('passes on that the key is the active account the panes follow', async () => {
    const { fire, deps } = harness()
    fire({ profileId: 'k1', name: 'Project', paneIds: ['p1'], paid: true, follow: true })
    await vi.waitFor(() => expect(deps.announce).toHaveBeenCalledOnce())
    expect(deps.announce.mock.calls).toEqual([['Project', 0, 'active']])
  })

  it('says nothing of a key when the panes follow a login', async () => {
    const { fire, deps } = harness()
    fire({ profileId: 'b', name: 'B', paneIds: ['p1'], paid: false, follow: true })
    await vi.waitFor(() => expect(deps.announceFolderLogin).toHaveBeenCalledOnce())
    expect(deps.announceFolderLogin.mock.calls).toEqual([['B', 0]])
    expect(deps.announce).not.toHaveBeenCalled()
  })

  it('counts a busy pane that stayed', async () => {
    const { fire, deps } = harness()
    deps.reopen.mockImplementation(async (paneId: string) => (paneId === 'p2' ? 'busy' : undefined))
    fire({ profileId: 'k1', name: 'Project', paneIds: ['p1', 'p2'] })
    await vi.waitFor(() => expect(deps.announce).toHaveBeenCalledWith('Project', 1))
  })

  it('counts a reopen that threw', async () => {
    const { fire, deps } = harness()
    deps.reopen.mockImplementation(async () => {
      throw new Error('gone')
    })
    fire({ profileId: 'k1', name: 'Project', paneIds: ['p1'] })
    await vi.waitFor(() => expect(deps.announce).toHaveBeenCalledWith('Project', 1))
  })

  it('says nothing when panes left behind were asked again and none moved', async () => {
    const { fire, deps } = harness()
    deps.reopen.mockImplementation(async () => 'busy')
    fire({ profileId: 'k1', name: 'Project', paneIds: ['p1', 'p2'], again: true })
    await vi.waitFor(() => expect(deps.reopen).toHaveBeenCalledTimes(2))
    await new Promise((done) => setTimeout(done, 0))
    expect(deps.announce).not.toHaveBeenCalled()
  })

  it('says so when a pane left behind did move to the key', async () => {
    const { fire, deps } = harness()
    deps.reopen.mockImplementation(async (paneId: string) => (paneId === 'p2' ? 'busy' : undefined))
    fire({ profileId: 'k1', name: 'Project', paneIds: ['p1', 'p2'], again: true })
    await vi.waitFor(() => expect(deps.announce).toHaveBeenCalledWith('Project', 1))
  })

  it('leaves the telling to the window that owns the panes', async () => {
    const { fire, deps } = harness()
    fire({ profileId: 'k1', paneIds: ['other-window'] })
    await Promise.resolve()
    expect(deps.reopen).not.toHaveBeenCalled()
    expect(deps.announce).not.toHaveBeenCalled()
  })

  it('still says so when no pane moved anywhere', async () => {
    const { fire, deps } = harness()
    fire({ profileId: 'k1', name: 'Project', paneIds: [] })
    await vi.waitFor(() => expect(deps.announce).toHaveBeenCalledWith('Project', 0))
  })

  it('stops listening when its scope ends', () => {
    const { scope, unsubscribe } = harness()
    scope.stop()
    expect(unsubscribe).toHaveBeenCalledOnce()
  })
})

describe('useLoginResetNotice', () => {
  async function run(readings: (boolean | null)[], spendingKey = true) {
    const version = ref(0)
    const announce = vi.fn()
    let current: boolean | null = null
    const scope = effectScope()
    scope.run(() =>
      useLoginResetNotice(version, {
        agents: ['claude'],
        spendingKey: () => spendingKey,
        logins: () => [null],
        isSpent: () => current,
        announce,
      }),
    )
    for (const reading of readings) {
      current = reading
      version.value += 1
      await nextTick()
    }
    return announce
  }

  it('speaks once when a spent login comes back', async () => {
    expect(await run([true, false, false])).toHaveBeenCalledTimes(1)
  })

  it('stays quiet at start, when the login was never spent', async () => {
    expect(await run([false, false])).not.toHaveBeenCalled()
  })

  it('does not read a missing reading as a reset', async () => {
    expect(await run([true, null])).not.toHaveBeenCalled()
  })

  // Logins a, b and c are out and a key took over. The backend takes new panes
  // off the key when the active one, a, is back, which can reach the window
  // before the reading or after it.
  type Step = 'quota-back' | 'user-leaves' | 'takeover' | `${'a' | 'b' | 'c'}-${'back' | 'spent'}`
  async function follow(steps: Step[], takenOver = true) {
    const version = ref(0)
    const announce = vi.fn()
    const spent: Record<string, boolean> = { a: true, b: true, c: true }
    let newPanesOnKey = false
    const scope = effectScope()
    const notice = scope.run(() =>
      useLoginResetNotice(version, {
        agents: ['claude'],
        spendingKey: () => newPanesOnKey,
        logins: () => ['a', 'b', 'c'],
        isSpent: (_agent, id) => spent[id!],
        announce,
      }),
    )!
    const read = async () => { version.value += 1; await nextTick() }
    const takeOver = () => { newPanesOnKey = true; notice.tookOver('claude') }
    if (takenOver) takeOver()
    newPanesOnKey = true
    await read()
    for (const step of steps) {
      if (step === 'quota-back') { newPanesOnKey = false; notice.quotaBack('claude') }
      else if (step === 'user-leaves') newPanesOnKey = false
      else if (step === 'takeover') takeOver()
      else spent[step[0]] = step.endsWith('spent')
      await read()
      await read()
    }
    scope.stop()
    return announce.mock.calls.length
  }

  it.each<[string, Step[], number]>([
    ['the change comes before the reading', ['quota-back', 'a-back'], 1],
    ['the reading comes before the change', ['a-back', 'quota-back'], 1],
    ['the others come back later, change first', ['quota-back', 'a-back', 'b-back', 'c-back'], 1],
    ['the others come back later, reading first', ['a-back', 'quota-back', 'b-back', 'c-back'], 1],
    ['the others come back first', ['b-back', 'c-back', 'a-back', 'quota-back'], 1],
    ['another runs out again meanwhile', ['b-back', 'b-spent', 'b-back', 'quota-back', 'a-back'], 1],
    ['a runs out and is back with no key used, change first', ['quota-back', 'a-back', 'a-spent', 'a-back'], 1],
    ['a runs out and is back with no key used, reading first', ['a-back', 'quota-back', 'a-spent', 'a-back'], 1],
    ['the user took new panes off the key before any was back', ['user-leaves', 'b-back', 'a-back'], 0],
    ['a key takes over a second time', ['quota-back', 'a-back', 'a-spent', 'b-spent', 'takeover', 'a-back', 'quota-back'], 2],
  ])('speaks once for one takeover: %s', async (_when, steps, times) => {
    expect(await follow(steps)).toBe(times)
  })

  it('speaks each time for a key the user chose for new panes, as before', async () => {
    expect(await follow(['a-back', 'a-spent', 'a-back'], false)).toBe(2)
  })

  it('stays quiet when new panes were not on a key', async () => {
    expect(await run([true, false], false)).not.toHaveBeenCalled()
  })

  it('notices a reset by the clock when no new reading arrives', () => {
    vi.useFakeTimers()
    try {
      const version = ref(0)
      const announce = vi.fn()
      let spent = true
      const scope = effectScope()
      scope.run(() =>
        useLoginResetNotice(version, {
          agents: ['codex'],
          spendingKey: () => true,
          logins: () => [null],
          isSpent: () => spent,
          announce,
        }, 1000),
      )
      vi.advanceTimersByTime(1000)
      spent = false
      vi.advanceTimersByTime(1000)
      expect(announce).toHaveBeenCalledWith('codex')
      scope.stop()
    } finally {
      vi.useRealTimers()
    }
  })

  it('stays quiet when the CLI is not spending a key', async () => {
    expect(await run([true, false], false)).not.toHaveBeenCalled()
  })
})

describe('reopenOnKey', () => {
  function run(readiness: { ready: boolean; reason?: string }) {
    const rebuild = vi.fn(async () => undefined)
    return { rebuild, result: reopenOnKey('p1', 'k1', { readiness: async () => readiness, rebuild }) }
  }

  it.each(['permission-pending', 'input-pending', 'busy'])('leaves a pane that is %s alone', async (reason) => {
    const { rebuild, result } = run({ ready: false, reason })
    expect(await result).toBe(reason)
    expect(rebuild).not.toHaveBeenCalled()
  })

  it('reopens a pane that is ready', async () => {
    const { rebuild, result } = run({ ready: true })
    expect(await result).toBeUndefined()
    expect(rebuild).toHaveBeenCalledWith('p1', 'k1')
  })
})

describe('loginSpent', () => {
  const now = Date.parse('2026-11-01T12:00:00Z')
  const past = '2026-11-01T11:00:00Z'
  const future = '2026-11-03T00:00:00Z'

  function snap(windows: Partial<UsageWindow>[], status = 'ok'): UsageSnapshot {
    return { status, windows } as unknown as UsageSnapshot
  }
  const spent = (kind: string, resetsAt: string | null) => ({ kind, usedPercent: 100, resetsAt, expired: false })

  it('has no answer without a reading', () => {
    expect(loginSpent(undefined, now)).toBeNull()
  })

  it('has no answer for a failed reading, which says nothing about a reset', () => {
    expect(loginSpent(snap([spent('session', past)], 'error'), now)).toBeNull()
  })

  it('stays spent while the weekly window is out, though the session one has reset', () => {
    expect(loginSpent(snap([spent('session', past), spent('weekly', future)]), now)).toBe(true)
  })

  it('stays spent when a reset time is unknown', () => {
    expect(loginSpent(snap([spent('session', null)]), now)).toBe(true)
  })

  it('is back when every spent window has reset', () => {
    expect(loginSpent(snap([spent('session', past), spent('weekly', past)]), now)).toBe(false)
  })

  it('is back when nothing is spent', () => {
    expect(loginSpent(snap([{ kind: 'session', usedPercent: 40, resetsAt: future, expired: false }]), now)).toBe(false)
  })
})

describe('the takeover in App.vue', () => {
  const app = readFileSync(resolve('src/renderer/src/App.vue'), 'latin1')
  const start = app.indexOf('useApiKeyTakeover(backend, {')
  const block = app.slice(start, app.indexOf('useLoginResetNotice(usageVersion', start))

  it('asks the same readiness a quota switch asks, and never forces', () => {
    expect(block).toContain('quotaPaneReadiness(id, { needsResume: false })')
    expect(block).toContain('preserveScrollback: true')
    expect(block).not.toContain('forceWhenRunning')
  })

  it('reads a limit the poll has not lit yet before it asks, as it asks once', () => {
    expect(block).toMatch(/checkUsageLimitOnce\(id\)\s+const kept/)
    expect(block).toMatch(/checkUsageLimitOnce\(id\)[\s\S]+quotaPaneReadiness\(id, \{ needsResume: false \}\)/)
  })

  it('offers continue, since nobody asked for this reopen', () => {
    expect(block).toContain('offerContinue: true')
  })

  it('leaves sign-in panes alone', () => {
    expect(block).toContain('!p.isLogin')
  })
})

describe('what App.vue says after a takeover', () => {
  const app = readFileSync(resolve('src/renderer/src/App.vue'), 'utf8')
  const start = app.indexOf('useApiKeyTakeover(backend, {')
  const source = app.slice(app.indexOf('  announce: (', start), app.indexOf('  announceFolderLogin: (', start))
  const js = ts.transpile(`const deps = {${source}}`, { target: ts.ScriptTarget.ES2022 })
  function said(stayed: number, stays?: string): string {
    const toast = vi.fn()
    const scope = { notifyRestore: { toast }, i18n: { global: { t: (key: string, args: object) => `${key} ${JSON.stringify(args)}` } } }
    new Function(...Object.keys(scope), `${js}\nreturn deps`)(...Object.values(scope)).announce('Project', stayed, stays)
    return toast.mock.calls[0][0]
  }

  it.each<[number, string | undefined, string]>([
    [0, undefined, 'cli-account.api-key-takeover {"name":"Project"}'],
    [2, undefined, 'cli-account.api-key-takeover-partial {"name":"Project","count":2}'],
    [0, 'chosen', 'cli-account.api-key-takeover-chosen {"name":"Project"}'],
    [2, 'chosen', 'cli-account.api-key-takeover-chosen-partial {"name":"Project","count":2}'],
    [0, 'active', 'cli-account.api-key-takeover-active {"name":"Project"}'],
    [2, 'active', 'cli-account.api-key-takeover-active-partial {"name":"Project","count":2}'],
  ])('%i stayed, the key stays because %s: %s', (stayed, stays, words) => {
    expect(said(stayed, stays)).toBe(words)
  })
})

describe('where the texts send the user', () => {
  const dir = resolve('src/renderer/src/i18n/locales')
  it.each(readdirSync(dir).filter((f) => f.endsWith('.json')))('%s names controls that are there', (file) => {
    const texts = JSON.parse(readFileSync(resolve(dir, file), 'utf8'))
    const account = texts['cli-account']
    const follow = texts['account-follow']['follow-switch-label']
    for (const key of ['api-key-takeover-active', 'api-key-takeover-active-partial', 'api-key-login-back-active']) {
      expect(account[key], key).toContain(follow)
    }
    expect(account['api-key-login-back-codex']).toContain(texts.settings.accounts['api-keys'].detail['stop-using'])
    for (const key of ['api-key-login-back-codex', 'api-key-login-back-codex-active']) {
      expect(account[key], key).toContain('Codex')
      expect(account[key], key).not.toContain(texts.usage['unpin-all'])
      expect(account[key], key).not.toContain(follow)
    }
  })
})

describe('the reset notice in App.vue', () => {
  const app = readFileSync(resolve('src/renderer/src/App.vue'), 'latin1')

  it('hears of the takeover and of new panes leaving the key', () => {
    expect(app).toContain('const loginResetNotice = useLoginResetNotice(usageVersion, {')
    expect(app).toMatch(/reason === 'quota-back'\) loginResetNotice\.quotaBack\(FOLLOW_SWITCH_AGENT\)/)
    expect(app).toMatch(/paid !== false\) loginResetNotice\.tookOver\(FOLLOW_SWITCH_AGENT\)/)
  })

  // A new pane runs on the key chosen for new panes, else on the active account.
  it.each([
    ['claude', 'k1', 'a', true],
    ['claude', null, 'k1', true],
    ['claude', null, 'a', false],
    ['codex', 'k1', 'a', true],
    ['codex', null, 'k1', true],
    ['codex', null, 'a', false],
  ])('%s, for new panes %s, active %s: watches for the quota %s', (agentKey, paneDefault, active, watches) => {
    const from = app.indexOf('  spendingKey: (', app.indexOf('useLoginResetNotice(usageVersion, {'))
    const js = ts.transpile(`const deps = {${app.slice(from, app.indexOf('  logins: (', from))}}`, { target: ts.ScriptTarget.ES2022 })
    const scope = {
      cliProfilesApi: {
        newPaneProfileId: () => paneDefault ?? active,
        defaultProfileId: () => active,
        findProfile: (id: string) => ({ authKind: id === 'k1' ? 'api-key' : undefined }),
      },
    }
    const deps = new Function(...Object.keys(scope), `${js}\nreturn deps`)(...Object.values(scope))
    expect(deps.spendingKey(agentKey)).toBe(watches)
  })

  // The button moves claude panes off a key while a login is the active
  // account; with a key as the active account a login has to be chosen. Codex
  // panes have neither that button nor the follow switch.
  it.each([
    ['claude', 'a login', 'cli-account.api-key-login-back'],
    ['claude', 'the key', 'cli-account.api-key-login-back-active'],
    ['codex', 'a login', 'cli-account.api-key-login-back-codex'],
    ['codex', 'the key', 'cli-account.api-key-login-back-codex-active'],
  ])('%s with %s active: %s', (agentKey, active, words) => {
    const from = app.indexOf('  announce: (', app.indexOf('useLoginResetNotice(usageVersion, {'))
    const js = ts.transpile(`const deps = {${app.slice(from, app.indexOf('\n})', from))}}`, { target: ts.ScriptTarget.ES2022 })
    const toast = vi.fn()
    const scope = {
      notifyRestore: { toast }, i18n: { global: { t: (key: string) => key } },
      cliProfilesApi: {
        defaultProfileId: () => (active === 'the key' ? 'k1' : 'a'),
        findProfile: (id: string) => ({ authKind: id === 'k1' ? 'api-key' : undefined }),
      },
    }
    new Function(...Object.keys(scope), `${js}\nreturn deps`)(...Object.values(scope)).announce(agentKey)
    expect(toast.mock.calls[0][0]).toBe(words)
  })
})
