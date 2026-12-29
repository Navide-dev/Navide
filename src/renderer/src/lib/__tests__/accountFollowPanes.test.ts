// @vitest-environment happy-dom
import { beforeEach, describe, expect, it } from 'vitest'

import {
  ACCOUNT_FOLLOW_PANES_KEY,
  ACCOUNT_FOLLOW_PANES_CAP,
  createAccountFollowStore,
  followingPaneRows,
  releasesPinOnLimit,
  accountSubstitutionNotice,
} from '../accountFollowPanes'
import { DEFAULT_SLOT_ID, type FollowPaneInput } from '../accountFollowSwitch'

function pane(over: Partial<FollowPaneInput> & { id: string }): FollowPaneInput {
  return {
    name: over.id,
    agentKey: 'claude',
    realized: true,
    usageLimited: false,
    busy: false,
    canRebuild: true,
    ...over,
  }
}

/** Stored at once: adding this many one by one takes seconds. */
function storeMarks(count: number): void {
  localStorage.setItem(ACCOUNT_FOLLOW_PANES_KEY, JSON.stringify(Array.from({ length: count }, (_, i) => `p${i}`)))
}

describe('account follow store', () => {
  beforeEach(() => localStorage.clear())

  it('starts with no pane following', () => {
    const store = createAccountFollowStore()
    expect(store.has('p1')).toBe(false)
    expect(store.ids.value.size).toBe(0)
  })

  it('toggles a pane and persists it across a new store (restart)', () => {
    createAccountFollowStore().toggle('p1')
    const reloaded = createAccountFollowStore()
    expect(reloaded.has('p1')).toBe(true)
    reloaded.toggle('p1')
    expect(createAccountFollowStore().has('p1')).toBe(false)
  })

  it('moves the flag to the new id when a pane is rebuilt or restored', () => {
    const store = createAccountFollowStore()
    store.toggle('old')
    store.rekey('old', 'new')
    expect(store.has('old')).toBe(false)
    expect(store.has('new')).toBe(true)
    expect(createAccountFollowStore().has('new')).toBe(true)
  })

  it('leaves the store alone when rekeying a pane that was not following', () => {
    const store = createAccountFollowStore()
    store.rekey('a', 'b')
    expect(store.has('b')).toBe(false)
    expect(localStorage.getItem(ACCOUNT_FOLLOW_PANES_KEY)).toBeNull()
  })

  it('keeps only the newest entries past the cap', () => {
    storeMarks(ACCOUNT_FOLLOW_PANES_CAP)
    createAccountFollowStore().toggle(`p${ACCOUNT_FOLLOW_PANES_CAP}`)
    const reloaded = createAccountFollowStore()
    expect(reloaded.ids.value.size).toBe(ACCOUNT_FOLLOW_PANES_CAP)
    expect(reloaded.has('p0')).toBe(false)
    expect(reloaded.has(`p${ACCOUNT_FOLLOW_PANES_CAP}`)).toBe(true)
  })

  it('keeps the flag of a closed pane, and drops it before any pane still there', () => {
    storeMarks(ACCOUNT_FOLLOW_PANES_CAP)
    const store = createAccountFollowStore()
    store.retire('p7')
    expect(createAccountFollowStore().has('p7')).toBe(true)
    store.add('new')
    const reloaded = createAccountFollowStore()
    expect(reloaded.ids.value.size).toBe(ACCOUNT_FOLLOW_PANES_CAP)
    expect(reloaded.has('p7')).toBe(false)
    expect(reloaded.has('p0')).toBe(true)
    expect(reloaded.has('new')).toBe(true)
  })

  it('a pane left collapsed outlives any number of panes opened and closed after it', () => {
    localStorage.setItem(ACCOUNT_FOLLOW_PANES_KEY, JSON.stringify(
      ['collapsed', ...Array.from({ length: ACCOUNT_FOLLOW_PANES_CAP - 1 }, (_, i) => `p${i}`)]))
    const store = createAccountFollowStore()
    store.keep(['collapsed'])
    for (let i = 0; i < 50; i++) {
      store.add(`later${i}`)
      store.retire(`later${i}`)
    }
    const reloaded = createAccountFollowStore()
    expect(reloaded.has('collapsed')).toBe(true)
    expect(reloaded.ids.value.size).toBe(ACCOUNT_FOLLOW_PANES_CAP)
  })

  it('a list 0.2.59 left full loses nothing to the next panes', () => {
    storeMarks(2000)
    const store = createAccountFollowStore()
    store.add('new')
    const reloaded = createAccountFollowStore()
    expect(reloaded.has('p0')).toBe(true)
    expect(reloaded.has('new')).toBe(true)
  })

  it('writes nothing when the panes kept are already the last ones', () => {
    // Spaced as this store never writes it, so any write shows.
    const stored = '["a", "b", "c"]'
    localStorage.setItem(ACCOUNT_FOLLOW_PANES_KEY, stored)
    createAccountFollowStore().keep(['b', 'gone', 'c'])
    expect(localStorage.getItem(ACCOUNT_FOLLOW_PANES_KEY)).toBe(stored)
  })

  it('neither retiring nor keeping marks a pane that was not following', () => {
    const store = createAccountFollowStore()
    store.retire('a')
    store.keep(['b'])
    expect(localStorage.getItem(ACCOUNT_FOLLOW_PANES_KEY)).toBeNull()
  })

  it('leaves the plain list 0.2.59 wrote and reads', () => {
    localStorage.setItem(ACCOUNT_FOLLOW_PANES_KEY, JSON.stringify(['a', 'b', 'c']))
    const store = createAccountFollowStore()
    store.keep(['a'])
    store.retire('c')
    expect(JSON.parse(localStorage.getItem(ACCOUNT_FOLLOW_PANES_KEY)!)).toEqual(['c', 'b', 'a'])
  })

  it('reads a corrupt value as empty', () => {
    localStorage.setItem(ACCOUNT_FOLLOW_PANES_KEY, '{not json')
    expect(createAccountFollowStore().ids.value.size).toBe(0)
  })
})

describe('followingPaneRows', () => {
  const dirs = new Set(['work', 'home'])
  const opts = (following: string[], target: string, liveId: string | null = null) => ({
    target,
    liveId,
    dirSignedIn: (id: string) => dirs.has(id),
    isFollowing: (id: string) => following.includes(id),
  })

  it('never lists a pane that is not following', () => {
    const rows = followingPaneRows([pane({ id: 'a', profileId: 'work' }), pane({ id: 'b' })], opts([], 'home'))
    expect(rows).toEqual([])
  })

  it('lists following panes on another account, whether on the shared login or an account dir', () => {
    const rows = followingPaneRows(
      [pane({ id: 'shared' }), pane({ id: 'dir', profileId: 'work' }), pane({ id: 'fixed', profileId: 'work' })],
      opts(['shared', 'dir'], 'home'),
    )
    expect(rows.map((r) => [r.paneId, r.profileId])).toEqual([
      ['shared', DEFAULT_SLOT_ID],
      ['dir', 'work'],
    ])
  })

  it('skips a following pane already on the target', () => {
    const rows = followingPaneRows(
      [pane({ id: 'a', profileId: 'home' }), pane({ id: 'b' })],
      opts(['a', 'b'], 'home'),
    )
    expect(rows.map((r) => r.paneId)).toEqual(['b'])
    // The live owner as target: a pane on the shared login is already there.
    expect(followingPaneRows([pane({ id: 'b' })], opts(['b'], DEFAULT_SLOT_ID))).toEqual([])
  })

  it('skips panes that cannot be rebuilt or are not claude', () => {
    const rows = followingPaneRows(
      [
        pane({ id: 'x', canRebuild: false }),
        pane({ id: 'y', realized: false }),
        pane({ id: 'z', agentKey: 'codex' }),
      ],
      opts(['x', 'y', 'z'], 'home'),
    )
    expect(rows).toEqual([])
  })

  it('marks a busy pane as running so the caller can ask first', () => {
    const rows = followingPaneRows([pane({ id: 'a', busy: true }), pane({ id: 'b' })], opts(['a', 'b'], 'home'))
    expect(rows.map((r) => [r.paneId, r.state])).toEqual([
      ['a', 'running'],
      ['b', 'idle'],
    ])
  })
})

describe('account follow store shared by several windows', () => {
  beforeEach(() => localStorage.clear())

  it("one window's toggle does not drop a flag another window set", () => {
    const a = createAccountFollowStore()
    const b = createAccountFollowStore()
    a.toggle('a1')
    b.toggle('b1')
    const reloaded = createAccountFollowStore()
    expect(reloaded.has('a1')).toBe(true)
    expect(reloaded.has('b1')).toBe(true)
  })

  it('a rekey in one window keeps the flags another window set', () => {
    const a = createAccountFollowStore()
    a.toggle('old')
    const b = createAccountFollowStore()
    b.toggle('b1')
    a.rekey('old', 'new')
    expect([...createAccountFollowStore().ids.value].sort()).toEqual(['b1', 'new'])
  })

  it("sees another window's change when the storage event arrives", () => {
    const a = createAccountFollowStore()
    const b = createAccountFollowStore()
    b.toggle('b1')
    window.dispatchEvent(new StorageEvent('storage', { key: ACCOUNT_FOLLOW_PANES_KEY }))
    expect(a.has('b1')).toBe(true)
  })
})

describe('a fixed pane whose own account runs out', () => {
  const base = { fixed: true, keyActive: false, policyMode: 'auto' as const, remote: false, isLogin: false, canRebuild: true }

  it('goes back to the live login when the failover policy is automatic', () => {
    expect(releasesPinOnLimit(base)).toBe(true)
  })

  it('stays put under any other policy, where the badge offers the move instead', () => {
    expect(releasesPinOnLimit({ ...base, policyMode: 'notify' })).toBe(false)
    expect(releasesPinOnLimit({ ...base, policyMode: 'off' })).toBe(false)
    expect(releasesPinOnLimit({ ...base, policyMode: undefined })).toBe(false)
  })

  it('is not put on an API key by itself', () => {
    expect(releasesPinOnLimit({ ...base, keyActive: true })).toBe(false)
  })

  it('leaves following, remote, sign-in and unrebuildable panes alone', () => {
    expect(releasesPinOnLimit({ ...base, fixed: false })).toBe(false)
    expect(releasesPinOnLimit({ ...base, remote: true })).toBe(false)
    expect(releasesPinOnLimit({ ...base, isLogin: true })).toBe(false)
    expect(releasesPinOnLimit({ ...base, canRebuild: false })).toBe(false)
  })
})

describe('accountSubstitutionNotice', () => {
  const B = 'dca8b148'
  it('stays quiet for a following pane that lands on the active account', () => {
    // 0.2.55 VM #30: B22 carried "__default__" into the switch to B.
    expect(accountSubstitutionNotice({ picked: false, requested: DEFAULT_SLOT_ID, resolved: B, live: B })).toBe(false)
    // ... and B back to the default.
    expect(accountSubstitutionNotice({ picked: false, requested: B, resolved: DEFAULT_SLOT_ID, live: DEFAULT_SLOT_ID })).toBe(false)
  })

  it('tells about an account somebody chose that the pane does not run on', () => {
    expect(accountSubstitutionNotice({ picked: true, requested: B, resolved: DEFAULT_SLOT_ID, live: DEFAULT_SLOT_ID })).toBe(true)
  })

  it('tells about a following pane that did not land on the active account', () => {
    expect(accountSubstitutionNotice({ picked: false, requested: B, resolved: 'other', live: DEFAULT_SLOT_ID })).toBe(true)
  })

  it('says nothing when the pane runs where it asked, or asked for nothing', () => {
    expect(accountSubstitutionNotice({ picked: true, requested: B, resolved: B, live: DEFAULT_SLOT_ID })).toBe(false)
    expect(accountSubstitutionNotice({ picked: false, requested: '', resolved: B, live: DEFAULT_SLOT_ID })).toBe(false)
  })
})
