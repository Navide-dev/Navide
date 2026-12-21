import { describe, it, expect } from 'vitest'
import { channelAccountMenu, type ChannelAccountDeps } from '../channelAccountSwitch'

// 12-21: right after a restart the window had not read its account list yet,
// so the menu held only the Default row and the chat was told "only one
// account". Until the list is read the answer is "loading".
function deps(loaded: boolean): ChannelAccountDeps {
  return {
    accounts: {
      findProfile: () => undefined,
      defaultProfileId: () => null,
      aliasFor: () => undefined,
      profilesForAgent: () => [],
      orderedSlotIds: () => [null],
      signedOut: () => false,
      email: () => null,
      loaded: () => loaded,
    },
    usage: () => ({ remaining: null, stale: false }),
    fixedCount: () => 0,
  }
}

describe('channelAccountMenu before the account list is read', () => {
  it('answers loading, with no rows that would read as one account', () => {
    expect(channelAccountMenu({ agentKey: 'claude' }, deps(false))).toEqual({ status: 'loading', agentKey: 'claude' })
  })

  it('lists the rows once the list is read', () => {
    const menu = channelAccountMenu({ agentKey: 'claude' }, deps(true)) as { status: string; rows: unknown[] }
    expect(menu.status).toBe('ok')
    expect(menu.rows).toHaveLength(1)
  })
})
