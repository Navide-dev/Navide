import { describe, it, expect } from 'vitest'
import { channelAccountMenu, type ChannelAccountDeps } from '../channelAccountSwitch'

// Plan telegram_904bcf: a chat's /account menu reads the rows the usage badge
// shows — the name the pane header chip shows (alias, else the email's local
// part, never the whole address), remaining %, stale, signed out — for claude
// only. An API key is offered only when the user lets agents use it.
function deps(over: Partial<ChannelAccountDeps> = {}): ChannelAccountDeps {
  const profiles: Record<string, { agentKey: string; name: string; nameIsCustom?: boolean; authKind?: string; allowAgents?: boolean }> = {
    'p-work': { agentKey: 'claude', name: 'Work', nameIsCustom: true },
    'p-two': { agentKey: 'claude', name: 'Account 2' },
    'p-key': { agentKey: 'claude', name: 'Key', authKind: 'api-key' },
  }
  return {
    accounts: {
      findProfile: (id) => (id ? profiles[id] : undefined),
      defaultProfileId: () => 'p-work',
      aliasFor: (_agentKey, id) => (id && profiles[id]?.nameIsCustom ? profiles[id].name : undefined),
      profilesForAgent: () => Object.entries(profiles).map(([id, p]) => ({ id, authKind: p.authKind, allowAgents: p.allowAgents })),
      orderedSlotIds: () => [null, ...Object.keys(profiles)],
      signedOut: (_agentKey, id) => id === 'p-two',
      email: (_agentKey, id) => (id === 'p-work' ? 'work.person@example.com' : null),
    },
    usage: (_agentKey, id) => (id === 'p-work' ? { remaining: 2, stale: false } : id === null ? { remaining: 80, stale: true } : { remaining: null, stale: false }),
    fixedCount: () => 6,
    ...over,
  }
}

describe('channelAccountMenu', () => {
  it('lists Default and every login account with the badge figures, the active one marked', () => {
    const menu = channelAccountMenu({ agentKey: 'claude' }, deps())
    expect(menu).toEqual({
      status: 'ok',
      agentKey: 'claude',
      activeId: 'p-work',
      fixedCount: 6,
      rows: [
        { id: '__default__', label: 'Default', groupLabel: '', builtin: true, remaining: 80, stale: true, signedOut: false, active: false, apiKey: false, windows: [] },
        { id: 'p-work', label: 'Work', groupLabel: 'Work', builtin: false, remaining: 2, stale: false, signedOut: false, active: true, apiKey: false, windows: [] },
        { id: 'p-two', label: 'Account 2', groupLabel: 'Account 2', builtin: false, remaining: null, stale: false, signedOut: true, active: false, apiKey: false, windows: [] },
      ],
    })
  })

  it('names an account without an alias by its email\'s local part, as the desktop header chip does', () => {
    const d = deps()
    d.accounts.email = (_agentKey, id) => (id === 'p-two' ? 'second.user@example.com' : id === null ? 'home.user@example.com' : null)
    const menu = channelAccountMenu({ agentKey: 'claude' }, d) as {
      rows: { id: string; label: string; groupLabel: string; builtin: boolean }[]
    }
    // A group chat keeps the names it had: the alias, else the given name ('' = the generic Default).
    expect(menu.rows.map((r) => [r.id, r.label, r.groupLabel, r.builtin])).toEqual([
      ['__default__', 'home.user', '', false],
      ['p-work', 'Work', 'Work', false],
      ['p-two', 'second.user', 'Account 2', false],
    ])
    expect(JSON.stringify(menu)).not.toContain('@')
  })

  it('marks the built-in Default active when no account is', () => {
    const d = deps()
    d.accounts.defaultProfileId = () => null
    const menu = channelAccountMenu({ agentKey: 'claude' }, d) as { activeId: string; rows: { id: string; active: boolean }[] }
    expect(menu.activeId).toBe('__default__')
    expect(menu.rows.filter((r) => r.active).map((r) => r.id)).toEqual(['__default__'])
  })

  it('lists the accounts in the user\'s order, as automatic switching tries them', () => {
    const d = deps()
    d.accounts.orderedSlotIds = () => ['p-two', 'p-key', null, 'p-work']
    const menu = channelAccountMenu({ agentKey: 'claude' }, d) as { rows: { id: string }[] }
    expect(menu.rows.map((r) => r.id)).toEqual(['p-two', '__default__', 'p-work'])
  })

  it('offers a key only when the user lets agents use it, with no quota figure', () => {
    const d = deps()
    const allowed = { id: 'p-open', authKind: 'api-key', allowAgents: true }
    d.accounts.profilesForAgent = () => [{ id: 'p-work' }, { id: 'p-two' }, { id: 'p-key', authKind: 'api-key' }, allowed]
    d.accounts.orderedSlotIds = () => [null, 'p-work', 'p-two', 'p-key', 'p-open']
    d.accounts.findProfile = (id) => (id === 'p-open' ? { agentKey: 'claude', name: 'Team key' } : id === 'p-work' ? { agentKey: 'claude', name: 'Work' } : undefined)
    d.accounts.signedOut = () => true
    d.usage = () => ({ remaining: 40, stale: true })
    const menu = channelAccountMenu({ agentKey: 'claude' }, d) as {
      rows: { id: string; label: string; apiKey: boolean; remaining: number | null; stale: boolean; signedOut: boolean }[]
    }
    expect(menu.rows.map((r) => r.id)).toEqual(['__default__', 'p-work', 'p-two', 'p-open'])
    expect(menu.rows.at(-1)).toMatchObject({ id: 'p-open', label: 'Team key', apiKey: true, remaining: null, stale: false, signedOut: false })
    expect(menu.rows.filter((r) => r.apiKey).map((r) => r.id)).toEqual(['p-open'])
  })

  it('lists the accounts of any CLI the shared switch takes, as cli_account_switch does', () => {
    const menu = channelAccountMenu({ agentKey: 'codex' }, deps()) as { status: string; agentKey: string; rows: { id: string }[] }
    expect(menu.status).toBe('ok')
    expect(menu.agentKey).toBe('codex')
    expect(menu.rows.map((r) => r.id)).toEqual(['__default__', 'p-work', 'p-two'])
  })

  it('refuses a request that names no CLI', () => {
    expect(channelAccountMenu({ agentKey: '' }, deps())).toEqual({ status: 'unsupported', agentKey: '' })
  })
})
