// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import UsageBadge from '../UsageBadge.vue'
import { i18n } from '@navide/plugin-ui/foundation'
import type { UsageSnapshot } from '../../composables/useUsage'
import {
  cliAccountDirActionsKey,
  cliAccountSwitchKey,
  type CliAccountDir,
  type CliAccountDirActions,
  type CliProfile,
  type useCliProfiles,
} from '../../composables/useCliProfiles'
import {
  accountFollowKey,
  accountPinKey,
  type AccountFollowActions,
  type AccountPinActions,
} from '../../lib/accountFollowPanes'

// A Claude API key account in the pane header's account list. It has no login
// to swap in, so in every list mode its row chooses it for new panes and its
// side button reopens this pane on it; it never goes through a switch, which
// the backend refuses for a key.

const usage = vi.hoisted(() => ({
  usageFor: vi.fn<(agentKey: string | undefined | null) => UsageSnapshot | undefined>(),
  accountUsageFor:
    vi.fn<(agentKey: string | undefined | null, profileId: string | null) => UsageSnapshot | undefined>(),
  refreshUsage: vi.fn(),
}))
vi.mock('../../composables/useUsage', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../composables/useUsage')>()
  return {
    ...actual,
    usageFor: usage.usageFor,
    accountUsageFor: usage.accountUsageFor,
    refreshUsage: usage.refreshUsage,
  }
})

const notify = vi.hoisted(() => ({ toast: vi.fn(), alert: vi.fn(), confirm: vi.fn(), prompt: vi.fn() }))
const shared = vi.hoisted(() => ({ executeCommand: vi.fn() }))
vi.mock('@navide/plugin-ui/shared', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@navide/plugin-ui/shared')>()),
  executeCommand: shared.executeCommand,
}))

vi.mock('@navide/plugin-ui/foundation', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@navide/plugin-ui/foundation')>()),
  useNotify: () => notify,
}))

function snap(used: number): UsageSnapshot {
  return {
    provider: 'claude',
    status: 'ok',
    planType: 'max',
    windows: [{ kind: 'session', label: 'Session', usedPercent: used, resetsAt: null }],
    fetchedAt: '2026-10-07T00:00:00Z',
    error: null,
  }
}

const A = { id: 'aaaa', agentKey: 'claude', name: 'A', createdAt: '' } as CliProfile
const K = { id: 'kkkk', agentKey: 'claude', name: 'Test key', createdAt: '', authKind: 'api-key' } as CliProfile

function makeProfiles(paneDefault?: string) {
  const paneDefaults = ref<Record<string, string>>(paneDefault ? { claude: paneDefault } : {})
  const setDefault = vi.fn(async () => ({ ok: true }))
  const setPaneDefault = vi.fn(async (_agent: string, id: string | null) => {
    paneDefaults.value = id ? { claude: id } : {}
    return { ok: true }
  })
  const dirs: Record<string, CliAccountDir> = { kkkk: { signedIn: true, email: null } }
  const fake = {
    error: ref(''),
    hasProfiles: () => true,
    profilesForAgent: () => [A, K],
    defaultProfileId: () => 'aaaa',
    findProfile: (id: string | null | undefined) => [A, K].find((p) => p.id === id),
    setDefault,
    setPaneDefault,
    paneDefaults,
    rename: vi.fn(),
    identityFor: (_a: string, id: string | null) =>
      id === 'aaaa' ? { email: 'a@x.com', signedIn: true } : { email: null, signedIn: false },
    aliasFor: () => undefined,
    accountDirFor: (_a: string, id: string | null | undefined) => (id ? dirs[id] ?? null : null),
    newPaneProfileId: () => paneDefaults.value.claude || 'aaaa',
    apiKeyAgents: ref({ claude: { method: 'helper', available: true, readableByOtherPrograms: false, perPane: true } }),
  }
  return { fake, setDefault, setPaneDefault }
}

type Mode = 'live' | 'follow' | 'pane-only' | 'plain'

function mountIn(mode: Mode, paneProfileId = 'aaaa', paneDefault?: string) {
  const profiles = makeProfiles(paneDefault)
  const switchHandler = vi.fn(async () => ({ ok: true }))
  const act = { continueWith: vi.fn(async () => {}), signIn: vi.fn() } as CliAccountDirActions & {
    continueWith: ReturnType<typeof vi.fn>
  }
  const fol = { followingCount: () => 0, plan: vi.fn(async () => []), move: vi.fn(async () => {}) } as AccountFollowActions & {
    move: ReturnType<typeof vi.fn>
  }
  const pin = { fixedCount: () => 0, onKeyCount: () => 0, unpinAll: vi.fn(async () => {}), movePane: vi.fn(async () => {}) } as AccountPinActions & {
    movePane: ReturnType<typeof vi.fn>
  }
  const provide: Record<symbol, unknown> = {
    [cliAccountDirActionsKey as symbol]: act,
    [cliAccountSwitchKey as symbol]: switchHandler,
  }
  if (mode === 'live' || mode === 'pane-only') provide[accountPinKey as symbol] = pin
  if (mode === 'follow') provide[accountFollowKey as symbol] = fol
  const w = mount(UsageBadge, {
    props: {
      agentKey: 'claude',
      cliProfiles: profiles.fake as unknown as ReturnType<typeof useCliProfiles>,
      paneId: 'p1',
      paneProfileId,
      ...(mode === 'pane-only' ? { paneFollow: 'fixed' as const } : {}),
    },
    global: { plugins: [i18n], stubs: { teleport: true }, provide },
  })
  return { w, act, fol, pin, switchHandler, ...profiles }
}

async function open(wrapper: VueWrapper): Promise<void> {
  await wrapper.find('.usage-badge').trigger('mouseenter')
  vi.advanceTimersByTime(200)
  await nextTick()
}

function keyRow(wrapper: VueWrapper) {
  const r = wrapper.findAll('.usage-acct-row').find((el) => el.text().includes('Test key'))
  if (!r) throw new Error('no key row')
  return r
}

beforeEach(() => {
  vi.useFakeTimers()
  usage.usageFor.mockReset().mockReturnValue(snap(50))
  usage.accountUsageFor.mockReset().mockReturnValue(snap(50))
  usage.refreshUsage.mockReset()
  notify.alert.mockReset()
  shared.executeCommand.mockReset()
})

// A codex pane has no follow flag: the account it runs on comes as paneProfileId alone.
describe('UsageBadge – a codex pane', () => {
  it.each([
    ['names the key it runs on', 'codex', 'kkkk', 'Test key'],
    ['keeps its quota on a login', 'codex', 'aaaa', '50%'],
    ['leaves a claude pane to its follow flag', 'claude', 'kkkk', '50%'],
  ])('%s', async (_what, agentKey, paneProfileId, shown) => {
    const { w, fake } = mountIn('plain', paneProfileId)
    // Only claude accounts have a folder in this list.
    const cliProfiles = { ...fake, accountDirFor: () => null } as unknown as ReturnType<typeof useCliProfiles>
    await w.setProps({ agentKey, cliProfiles })
    expect(w.text()).toContain(shown)
    expect(w.find('.on-key').exists()).toBe(shown === 'Test key')
  })
})

describe('UsageBadge – a Claude API key row', () => {
  it.each<Mode>(['live', 'follow', 'pane-only', 'plain'])('chooses the key for new panes in %s mode, never switching', async (mode) => {
    const { w, switchHandler, setDefault, setPaneDefault, fol, pin, act } = mountIn(mode)
    await open(w)
    await keyRow(w).find('.usage-acct').trigger('click')
    await vi.runAllTimersAsync()
    expect(setPaneDefault).toHaveBeenCalledWith('claude', 'kkkk')
    expect(switchHandler).not.toHaveBeenCalled()
    expect(setDefault).not.toHaveBeenCalled()
    expect(fol.move).not.toHaveBeenCalled()
    expect(pin.movePane).not.toHaveBeenCalled()
    expect(act.continueWith).not.toHaveBeenCalled()
  })

  it('reopens this pane on the key from its side button', async () => {
    const { w, act, setPaneDefault } = mountIn('live')
    await open(w)
    await keyRow(w).find('[data-testid="pop-key-reopen"]').trigger('click')
    expect(act.continueWith).toHaveBeenCalledWith('p1', 'kkkk')
    expect(setPaneDefault).not.toHaveBeenCalled()
  })

  it('offers no reopen on a pane already running on the key', async () => {
    const { w } = mountIn('live', 'kkkk')
    await open(w)
    expect(keyRow(w).find('[data-testid="pop-key-reopen"]').exists()).toBe(false)
  })

  it('ticks the key while new panes use it, and still says so when it is pressed: it may not be the user who chose it', async () => {
    const { w, setPaneDefault } = mountIn('live', 'aaaa', 'kkkk')
    await open(w)
    expect(keyRow(w).find('.usage-acct-tick').exists()).toBe(true)
    await keyRow(w).find('.usage-acct').trigger('click')
    await vi.runAllTimersAsync()
    expect(setPaneDefault).toHaveBeenCalledTimes(1)
    expect(setPaneDefault).toHaveBeenCalledWith('claude', 'kkkk')
    expect(keyRow(w).find('.usage-acct-tick').exists()).toBe(true)
  })
})
