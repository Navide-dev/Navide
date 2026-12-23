import { describe, it, expect } from 'vitest'
import { channelAccountMenu, channelQuotaWindows, type ChannelAccountDeps } from '../channelAccountSwitch'
import type { UsageSnapshot } from '../../composables/useUsage'

// 12-14 /account in a chat: every account, the current one included, carries the
// windows the usage card shows (five-hour, weekly, per-model weekly), read from the
// same snapshot the badge reads; an API key carries none.
function snap(over: Partial<UsageSnapshot> = {}): UsageSnapshot {
  return {
    provider: 'claude',
    status: 'ok',
    planType: null,
    fetchedAt: '2026-12-14T00:00:00.000Z',
    error: null,
    windows: [
      { kind: 'session', label: 'Session (5h)', usedPercent: 28, resetsAt: '2026-12-14T02:10:00.000Z' },
      { kind: 'weekly', label: 'Weekly (all models)', usedPercent: 60, resetsAt: '2026-12-18T01:00:00.000Z' },
      { kind: 'weekly-model', label: 'Weekly (Fable)', usedPercent: 70, resetsAt: null },
    ],
    ...over,
  }
}

function deps(): ChannelAccountDeps {
  const profiles: Record<string, { agentKey: string; name: string; authKind?: string; allowAgents?: boolean }> = {
    'p-work': { agentKey: 'claude', name: 'Work' },
    'p-key': { agentKey: 'claude', name: 'Key', authKind: 'api-key', allowAgents: true },
  }
  return {
    accounts: {
      findProfile: (id) => (id ? profiles[id] : undefined),
      defaultProfileId: () => 'p-work',
      aliasFor: () => undefined,
      profilesForAgent: () => Object.entries(profiles).map(([id, p]) => ({ id, authKind: p.authKind, allowAgents: p.allowAgents })),
      orderedSlotIds: () => [null, 'p-work', 'p-key'],
      signedOut: () => false,
      email: () => null,
    },
    usage: (_agentKey, id) => {
      const s = id === 'p-work' ? snap() : undefined
      return { remaining: id === 'p-work' ? 72 : null, stale: false, windows: channelQuotaWindows(s) }
    },
    fixedCount: () => 0,
  }
}

describe('channelQuotaWindows', () => {
  it('reads the five-hour, weekly and per-model windows with remaining % and reset time', () => {
    expect(channelQuotaWindows(snap())).toEqual([
      { kind: 'session', remaining: 72, resetsAt: '2026-12-14T02:10:00.000Z' },
      { kind: 'weekly', remaining: 40, resetsAt: '2026-12-18T01:00:00.000Z' },
      { kind: 'weekly-model', remaining: 30, resetsAt: null, label: 'Fable' },
    ])
  })

  it('has nothing for no reading, a failed reading, or a window whose reset has passed', () => {
    expect(channelQuotaWindows(undefined)).toEqual([])
    expect(channelQuotaWindows(snap({ status: 'error' }))).toEqual([])
    const s = snap()
    s.windows = s.windows.map((w) => (w.kind === 'session' ? { ...w, expired: true } : w))
    expect(channelQuotaWindows(s).map((w) => w.kind)).toEqual(['weekly', 'weekly-model'])
  })

  it('keeps a per-model label the card does not reword as sent', () => {
    const s = snap({ windows: [{ kind: 'weekly-model', label: 'Opus only', usedPercent: 10, resetsAt: null }] })
    expect(channelQuotaWindows(s)).toEqual([{ kind: 'weekly-model', remaining: 90, resetsAt: null, label: 'Opus only' }])
  })
})

describe('channelAccountMenu quota windows', () => {
  it('gives the current account its windows and an API key none', () => {
    const menu = channelAccountMenu({ agentKey: 'claude' }, deps()) as {
      rows: { id: string; active: boolean; windows: unknown[] }[]
    }
    const work = menu.rows.find((r) => r.id === 'p-work')
    expect(work?.active).toBe(true)
    expect(work?.windows).toHaveLength(3)
    expect(menu.rows.find((r) => r.id === '__default__')?.windows).toEqual([])
    expect(menu.rows.find((r) => r.id === 'p-key')?.windows).toEqual([])
  })
})
