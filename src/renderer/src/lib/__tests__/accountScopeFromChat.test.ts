import { describe, it, expect, vi } from 'vitest'
import { channelAccountMenu, type ChannelAccountDeps } from '../channelAccountSwitch'
import { runAgentPaneAccountSwitch, type AgentPaneAccountSwitchDeps, type AgentPaneAccountTarget } from '../agentPaneAccountSwitch'
import { createAccountSwitchQueue } from '../accountSwitchQueue'

// Plan tg_6e9f17 (option C): a chat's /account can switch only the pane the chat
// is bound to. The menu read says how that pane runs, and a fixed pane can be put
// back on the live login ("follow again") instead of being pinned to Default.

function menuDeps(over: Partial<ChannelAccountDeps> = {}): ChannelAccountDeps {
  return {
    accounts: {
      findProfile: (id) => (id === 'p-work' ? { agentKey: 'claude', name: 'Work' } : undefined),
      defaultProfileId: () => null,
      aliasFor: () => undefined,
      profilesForAgent: () => [{ id: 'p-work' }],
      orderedSlotIds: () => [null, 'p-work'],
      signedOut: () => false,
      email: () => null,
    },
    usage: () => ({ remaining: 50, stale: false }),
    fixedCount: () => 0,
    pane: (id) => (id === 'pane-1' ? { name: 'Navide指揮', fixed: true, profileId: 'p-work' } : undefined),
    ...over,
  }
}

describe('channelAccountMenu with the bound pane', () => {
  it('says how the named pane runs', () => {
    const menu = channelAccountMenu({ agentKey: 'claude', paneId: 'pane-1' }, menuDeps())
    expect(menu).toMatchObject({ status: 'ok', pane: { name: 'Navide指揮', fixed: true, profileId: 'p-work' } })
  })

  it('offers "switch only this pane" for claude only', () => {
    expect(channelAccountMenu({ agentKey: 'codex', paneId: 'pane-1' }, menuDeps())).not.toHaveProperty('pane')
  })

  it('adds nothing for a pane the window does not hold, or when no pane is named', () => {
    expect(channelAccountMenu({ agentKey: 'claude', paneId: 'gone' }, menuDeps())).not.toHaveProperty('pane')
    expect(channelAccountMenu({ agentKey: 'claude' }, menuDeps())).not.toHaveProperty('pane')
  })
})

const panes: Record<string, AgentPaneAccountTarget> = {
  fixed: { agentKey: 'claude', name: 'fixed', isLogin: false, fixed: true, profileId: 'a14' },
  follower: { agentKey: 'claude', name: 'follower', isLogin: false, fixed: false, profileId: 'a13' },
}

function switchDeps(over: Partial<AgentPaneAccountSwitchDeps> = {}): AgentPaneAccountSwitchDeps {
  return {
    accounts: {
      findProfile: (id) => (id === 'a13' || id === 'a14' ? { agentKey: 'claude', name: `Account ${id.slice(1)}` } : undefined),
      defaultProfileId: () => 'a13',
      aliasFor: () => undefined,
    },
    folderAgent: 'claude',
    pane: (id) => panes[id],
    dirSignedIn: () => true,
    paneBusy: () => false,
    movePane: vi.fn(async () => undefined),
    followPane: vi.fn(async () => undefined),
    queue: createAccountSwitchQueue({ setTimer: () => 0, clearTimer: () => undefined }),
    onSettled: vi.fn(),
    ...over,
  }
}

describe('follow again: a fixed pane back on the live login', () => {
  it('unfixes the pane, never moving it into an account folder', async () => {
    const d = switchDeps()
    const out = await runAgentPaneAccountSwitch({ agentKey: 'claude', profileId: 'a13', paneId: 'fixed', follow: true }, d)
    expect(out).toMatchObject({ status: 'switched-pane', paneName: 'fixed', fromProfileId: 'a14' })
    expect(d.followPane).toHaveBeenCalledWith('fixed')
    expect(d.movePane).not.toHaveBeenCalled()
  })

  it('does nothing for a pane that already follows', async () => {
    const d = switchDeps()
    const out = await runAgentPaneAccountSwitch({ agentKey: 'claude', profileId: 'a13', paneId: 'follower', follow: true }, d)
    expect(out).toMatchObject({ status: 'already-active' })
    expect(d.followPane).not.toHaveBeenCalled()
  })

  it('waits for a working pane, as a move does', async () => {
    const d = switchDeps({ paneBusy: () => true })
    const out = await runAgentPaneAccountSwitch({ agentKey: 'claude', profileId: 'a13', paneId: 'fixed', follow: true }, d)
    expect(out).toMatchObject({ status: 'queued', paneName: 'fixed' })
    expect(d.followPane).not.toHaveBeenCalled()
  })
})
