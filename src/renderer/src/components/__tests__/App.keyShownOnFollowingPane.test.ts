// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { mount } from '@vue/test-utils'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import { accountPinKey, accountSpawnPin } from '../../lib/accountFollowPanes'
import type { UsageSnapshot } from '../../composables/useUsage'
import { cliAccountDirActionsKey, cliAccountSwitchKey, type CliProfile } from '../../composables/useCliProfiles'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'
import TerminalPane from '../TerminalPane.vue'
import { appFunctions } from './followLoginHarness'

// A claude pane that follows the account names none when it starts, so the key
// chosen for new panes can take it. Its header says so then: the App's own
// report handler and the props its template gives the pane, on the real header.

const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

const login: UsageSnapshot = {
  provider: 'claude', status: 'ok', planType: 'max', fetchedAt: '2026-10-07T00:00:00Z', error: null,
  windows: [{ kind: 'session', label: 'Session', usedPercent: 30, resetsAt: null }],
}
vi.mock('../../composables/useUsage', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../composables/useUsage')>()),
  usageFor: () => login,
  accountUsageFor: (_agent: string, id: string) => (id === 'other' ? login : undefined),
}))
// What a window reload finds a live CLI on; '' for one this window started.
const reattach = vi.hoisted(() => ({ account: '' }))
vi.mock('@navide/terminal', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@navide/terminal')>()),
  useTerminal: () => ({
    mount: vi.fn(), stopIneffective: { value: false }, pasteText: vi.fn(), updateXtermTheme: vi.fn(),
    setDisableStdin: vi.fn(), displayStatus: ref('idle'), sessionId: { value: '' }, isAltBuffer: ref(false),
    attachedProfileId: ref(reattach.account),
  }),
}))

const PROFILES = [
  { id: 'login', agentKey: 'claude', name: 'Work', createdAt: '' },
  { id: 'other', agentKey: 'claude', name: 'Second', createdAt: '' },
  { id: 'key', agentKey: 'claude', name: 'My key', createdAt: '', authKind: 'api-key', last4: 'Zq9x' },
  { id: 'unnamed', agentKey: 'claude', name: '', createdAt: '', authKind: 'api-key', last4: 'Zq9x' },
] as CliProfile[]

const cliProfiles = {
  error: ref(''), paneDefaults: ref({ claude: 'key' }), hasProfiles: () => true, profilesForAgent: () => PROFILES,
  defaultProfileId: () => 'login', newPaneProfileId: () => 'key', aliasFor: () => undefined,
  findProfile: (id: string | null | undefined) => PROFILES.find((p) => p.id === id),
  identityFor: (_agent: string, id: string | null) => ({ email: id === 'login' ? 'work@x.test' : null, signedIn: true }),
  accountDirFor: (_agent: string, id: string | null | undefined) => (id ? { signedIn: true, email: null } : null),
}

/** What the App does with the backend's report of the account a pane got. */
function report(pane: Record<string, unknown>, following: Set<string>, requested: string, got: string): void {
  const at = app.indexOf("backend.on('pane.account_resolved'")
  const js = ts.transpile(app.slice(at, app.indexOf('\n})\n', at) + 4), { target: ts.ScriptTarget.ES2022 })
  const scope = {
    backend: { on: (_type: string, handler: (raw: unknown) => void) => handler({
      pane_id: 'p', profile_id: got, requested_profile_id: requested, fixed: got !== 'login',
      on_key: got === 'key' || got === 'unnamed',
    }) },
    panes: ref([pane]), accountPickedSpawns: new Set(), accountResolvedPanes: new Set(), keyAccounts: new Set(),
    keyNoticesDue: new Map(), tellReopenedOnKey: vi.fn(), cliProfilesApi: cliProfiles, DEFAULT_SLOT_ID: '__default__',
    accountFollow: { remove: (id: string) => following.delete(id) }, panesFixedOffLogin: new Set(),
    accountSubstitutionNotice: () => false, accountSubstitutedToast: vi.fn(), accountResolvedLate: new Map(), ACCOUNT_PICK_LATE_MS: 1,
  }
  new Function(...Object.keys(scope), js)(...Object.values(scope))
}

/** The header of a pane that asked for `requested` and got `got`. */
function header(opts: { was?: string; following: boolean; requested?: string; got?: string; attached?: string; provide?: Record<symbol, unknown> }) {
  const p = { id: 'p', agentKey: 'claude', profileId: opts.was }
  const following = new Set(opts.following ? ['p'] : [])
  if (opts.got) report(p, following, opts.requested ?? '', opts.got)
  reattach.account = opts.attached ?? ''
  const { paneRunPin } = appFunctions(['paneRunPin'], {
    accountSpawnPin, accountFollow: following, followDirSignedIn: () => true,
  })
  const tag = app.slice(app.indexOf('<TerminalPane\n'))
  const bound = (name: string) => {
    const expression = tag.slice(0, tag.indexOf('\n        />')).match(new RegExp(`\\n\\s+:${name}="([^"]+)"`))?.[1]
    return expression && new Function('p', 'paneRunPin', `return ${expression}`)(p, paneRunPin)
  }
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const wrapper = mount(TerminalPane as any, {
    props: {
      paneId: 'p', title: 'Claude', agentKey: 'claude', terminalPort: createTerminalDockStub(), cliProfiles,
      profileId: bound('profile-id'), accountId: bound('account-id'), accountFollow: following.has('p') ? 'follow' : 'fixed',
    },
    global: { plugins: [i18n], stubs: { teleport: true }, provide: opts.provide },
  })
  const text = (selector: string) => (wrapper.find(selector).exists() ? wrapper.get(selector).text() : null)
  return {
    wrapper,
    chip: text('[data-testid="api-key-pane-chip"]'),
    pin: text('[data-testid="account-pin-indicator"]'),
    account: text('.usage-badge-name-text'),
    quota: text('.usage-badge-num'),
  }
}

const CHIP = i18n.global.t('usage.api-key-chip')

describe('the header of a claude pane that follows the account and runs on an API key', () => {
  it.each([
    ['opened after the user chose the key for new panes', { was: undefined, got: 'key' }],
    ['opened after the automatic switch chose the key', { was: 'login', got: 'key' }],
    ['reopened after the automatic switch chose the key', { was: 'other', got: 'key' }],
  ])('%s: says so, and names no subscription', (_case, pane) => {
    const { chip, pin, account, quota } = header({ ...pane, following: true })
    expect({ chip, pin, account, quota }).toEqual({ chip: CHIP, pin: null, account: 'My key', quota: null })
  })

  // A narrow pane shows the initial alone.
  it('keeps the whole name for screen readers, on a key only', () => {
    const name = header({ following: true, got: 'key' }).wrapper.get('.usage-badge-name')
    expect(name.classes()).toContain('on-key')
    expect(name.attributes()).toMatchObject({ role: 'img', 'aria-label': 'My key' })
    const onLogin = header({ following: true, got: 'login' }).wrapper.get('.usage-badge-name')
    expect(onLogin.classes()).not.toContain('on-key')
    expect(onLogin.attributes('aria-label')).toBeUndefined()
  })

  // The backend reports the account only when it starts a CLI.
  it.each([
    ['restored without an account', undefined],
    ['restored with the login it had before', 'login'],
    ['restored with the key', 'key'],
  ])('says so after a window reload took its running CLI back, %s', (_case, was) => {
    const { chip, pin, account, quota } = header({ was, following: true, attached: 'key' })
    expect({ chip, pin, account, quota }).toEqual({ chip: CHIP, pin: null, account: 'My key', quota: null })
  })

  it('keeps its follow switch, next to no quota of a subscription', async () => {
    vi.useFakeTimers()
    const { wrapper } = header({ following: true, got: 'key' })
    await wrapper.get('.usage-badge').trigger('mouseenter')
    await vi.advanceTimersByTimeAsync(200)
    vi.useRealTimers()
    const popover = wrapper.get('.usage-pop')
    expect(popover.find('[data-testid="pane-follow-switch"]').attributes('aria-checked')).toBe('true')
    expect(popover.get('.usage-pop-account').text()).toContain('My key')
    expect(popover.find('.usage-row').exists()).toBe(false)
    expect(popover.find('.usage-pop-plan').exists()).toBe(false)
    expect(popover.find('.usage-pop-updated').exists()).toBe(false)
  })

  it('shows no part of a key that has no name', () => {
    const { wrapper, account } = header({ following: true, got: 'unnamed' })
    expect(account).toBe(CHIP)
    expect(wrapper.html()).not.toContain('Zq9x')
  })
})

describe('every other claude pane keeps its header', () => {
  it.each([
    ['following, on the live login', { was: 'login', following: true, got: 'login' }, { chip: null, pin: null, account: 'work', quota: '70%' }],
    ['following, taken back on the login after a reload', { was: 'login', following: true, attached: 'login' }, { chip: null, pin: null, account: 'work', quota: '70%' }],
    ['restored with the key, its running CLI on the login', { was: 'key', following: true, attached: 'login' }, { chip: null, pin: null, account: 'work', quota: '70%' }],
    ['reopened from the key on the login', { was: 'key', following: true, got: 'login' }, { chip: null, pin: null, account: 'work', quota: '70%' }],
    ['fixed to a subscription', { was: 'other', following: false, requested: 'other', got: 'other' }, { chip: null, pin: '📌', account: 'Second', quota: '70%' }],
    ['fixed to the key', { was: 'key', following: false, requested: 'key', got: 'key' }, { chip: CHIP, pin: '📌', account: 'My key', quota: null }],
  ])('%s', (_case, pane, shown) => {
    const { chip, pin, account, quota } = header(pane)
    expect({ chip, pin, account, quota }).toEqual(shown)
  })
})

describe('the way back to a subscription for a claude pane fixed to an API key', () => {
  async function opened() {
    const pane = { id: 'p', agentKey: 'claude', profileId: 'key' }
    const reopen = vi.fn(async (_id: string, _opts: Record<string, unknown>) => undefined)
    const { moveFixedAccountPane } = appFunctions(['moveFixedAccountPane'], {
      panes: ref([pane]), paneAccountFixed: () => true, followDirSignedIn: () => true, reopenForUser: reopen,
    })
    const everyPane = vi.fn()
    const unpinAll = vi.fn()
    const { wrapper } = header({
      was: 'key', following: false, got: 'key',
      provide: {
        [accountPinKey as symbol]: { fixedCount: () => 1, onKeyCount: () => 0, unpinAll, movePane: moveFixedAccountPane },
        [cliAccountDirActionsKey as symbol]: { continueWith: vi.fn(), signIn: vi.fn() },
        [cliAccountSwitchKey as symbol]: everyPane,
      },
    })
    // The clock stays real: Vue drops a click older than its listener.
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    await wrapper.get('.usage-badge').trigger('mouseenter')
    await vi.advanceTimersByTimeAsync(200)
    vi.useRealTimers()
    return { wrapper, reopen, everyPane, unpinAll }
  }

  it('its account list reopens only this pane, on the subscription picked', async () => {
    const { wrapper, reopen, everyPane, unpinAll } = await opened()
    expect(wrapper.get('.usage-pop').findAll('.usage-row')).toHaveLength(0)
    await wrapper.findAll('.usage-acct').find((row) => row.text().includes('Second'))!.trigger('click')
    expect(reopen.mock.calls).toEqual([['p', { profileId: 'other', freshWhenNoTranscript: true }]])
    expect(everyPane).not.toHaveBeenCalled()
    expect(unpinAll).not.toHaveBeenCalled()
  })

  it('its follow switch is off, and pressing it asks for this pane only', async () => {
    const { wrapper, everyPane, unpinAll } = await opened()
    const follow = wrapper.get('[data-testid="pane-follow-switch"]')
    expect(follow.attributes('aria-checked')).toBe('false')
    await follow.trigger('click')
    expect(wrapper.emitted('toggle-account-follow')).toHaveLength(1)
    expect(everyPane).not.toHaveBeenCalled()
    expect(unpinAll).not.toHaveBeenCalled()
  })
})
