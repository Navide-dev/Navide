import { ref, type InjectionKey, type Ref } from 'vue'
import {
  DEFAULT_SLOT_ID,
  FOLLOW_SWITCH_AGENT,
  effectiveAccount,
  type FollowPaneInput,
  type FollowSwitchRow,
} from './accountFollowSwitch'

/**
 * Panes that follow the account (plan_8debb8, then plan claude_f1bf4b).
 *
 * Scheme A (claude_f1bf4b, what the main window does): every claude pane on
 * the live login is in this set and moves with an account switch on its next
 * turn; a pane fixed to an account's own config dir is not. Every pane carries
 * a bookkeeping pin, so the pin alone cannot tell the two apart — this set
 * does, and it decides whether a (re)spawn sends that pin (accountSpawnPin).
 * Scheme B (plan_8debb8) used the same set for its follow batch.
 *
 * The flag lives in localStorage keyed by pane id, like the messaging names:
 * pane records in project.json are backend-owned. A rebuild or a restore
 * hands a pane a new id, so the caller re-keys it at the same place the
 * lineage is re-keyed. Every write re-reads the stored set first and the
 * other windows' writes arrive through the storage event, so two windows
 * never overwrite each other's panes.
 */
export const ACCOUNT_FOLLOW_PANES_KEY = 'agentTeam.accountFollowPanes'
/** Generous on purpose: an id dropped by the cap would make a live pane read
 *  as fixed on its next restore. Closed panes give way first (`retire`), and a
 *  workspace that opens renews the panes it still has (`keep`). Up to 0.2.59
 *  it was 2000, with nothing to tell which flags of a full list were stale. */
export const ACCOUNT_FOLLOW_PANES_CAP = 5000

export interface AccountFollowStore {
  ids: Readonly<Ref<ReadonlySet<string>>>
  has: (paneId: string) => boolean
  toggle: (paneId: string) => void
  add: (paneId: string) => void
  remove: (paneId: string) => void
  rekey: (oldId: string, newId: string) => void
  /** The pane was closed: its flag stays, but is the first the cap drops. */
  retire: (paneId: string) => void
  /** These panes still exist: their flags are the last the cap drops. */
  keep: (paneIds: readonly string[]) => void
}

function load(): string[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(ACCOUNT_FOLLOW_PANES_KEY) ?? '[]')
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === 'string') : []
  } catch {
    return []
  }
}

export function createAccountFollowStore(): AccountFollowStore {
  // Insertion order is age order, so the cap drops the oldest first.
  const ids = ref<Set<string>>(new Set(load()))

  window.addEventListener('storage', (e) => {
    if (e.key === ACCOUNT_FOLLOW_PANES_KEY || e.key === null) ids.value = new Set(load())
  })

  function save(next: Set<string>): void {
    const list = [...next].slice(-ACCOUNT_FOLLOW_PANES_CAP)
    ids.value = new Set(list)
    try { localStorage.setItem(ACCOUNT_FOLLOW_PANES_KEY, JSON.stringify(list)) } catch { /* ignore */ }
  }

  // Read-modify-write against what is stored now, not this window's copy.
  function update(change: (next: Set<string>) => boolean): void {
    const next = new Set(load())
    if (!change(next)) {
      ids.value = next
      return
    }
    save(next)
  }

  return {
    ids,
    has: (paneId) => ids.value.has(paneId),
    toggle: (paneId) => update((next) => {
      if (next.has(paneId)) next.delete(paneId)
      else next.add(paneId)
      return true
    }),
    add: (paneId) => update((next) => {
      if (next.has(paneId)) return false
      next.add(paneId)
      return true
    }),
    remove: (paneId) => update((next) => next.delete(paneId)),
    rekey: (oldId, newId) => update((next) => {
      if (oldId === newId || !next.has(oldId)) return false
      next.delete(oldId)
      next.add(newId)
      return true
    }),
    retire: (paneId) => update((next) => {
      if (!next.delete(paneId)) return false
      const rest = [...next]
      next.clear()
      for (const id of [paneId, ...rest]) next.add(id)
      return true
    }),
    keep: (paneIds) => update((next) => {
      const before = [...next]
      const marked = paneIds.filter((id) => next.delete(id))
      for (const id of marked) next.add(id)
      return [...next].some((id, i) => id !== before[i])
    }),
  }
}

/**
 * The pin a (re)spawn of a claude pane sends (scheme A). A following pane
 * whose bookkeeping pin names an account signed in inside its own dir would be
 * put in that dir by it, out of the live switch's reach — so it goes without.
 * Every other pin is sent unchanged, which with no account dir at all is
 * exactly what main sends.
 */
export function accountSpawnPin(
  pin: string | undefined,
  following: boolean,
  dirSignedIn: (id: string) => boolean,
): string | undefined {
  if (pin && following && dirSignedIn(pin)) return undefined
  return pin
}

/** Where a restore learns whether the account dirs are known yet. */
export interface AccountDirsGate {
  /** True once cli_profiles.list has answered. */
  loaded: () => boolean
  /** Settles when the list has answered or failed (the request's own timeout). */
  load: () => Promise<void>
  /** Called when the list could still not be read: the pin goes out as on main. */
  disclose: (pin: string) => void
}

/**
 * accountSpawnPin for a restore, which can run before cli_profiles.list has
 * answered. Until then every account dir reads as not signed in, so a
 * following pane would send its saved pin and the backend — which does know
 * the dir is signed in — would put the pane in that account's dir. Only a
 * following pane with a pin is decided by the dirs, so only it waits.
 */
export async function restoreSpawnPin(
  pin: string | undefined,
  following: boolean,
  dirSignedIn: (id: string) => boolean,
  gate: AccountDirsGate,
): Promise<string | undefined> {
  if (pin && following && !gate.loaded()) {
    await gate.load()
    if (!gate.loaded()) gate.disclose(pin)
  }
  return accountSpawnPin(pin, following, dirSignedIn)
}

/** A pane fixed to its account: not following, and pinned to an account
 *  signed in inside its own dir (so it runs there). */
export function isAccountFixed(
  pin: string | undefined,
  following: boolean,
  dirSignedIn: (id: string) => boolean,
): boolean {
  return !following && !!pin && dirSignedIn(pin)
}

/**
 * Whether a fixed pane whose own account just ran out goes back to the live
 * login by itself. Every account switch, automatic or not, leaves fixed panes
 * where they are, so without this nothing would ever move one off a spent
 * account. Only under the automatic failover policy: under the others the
 * pane's quota badge offers the move and the user picks. Not while the active
 * account is an API key the user chose (`keyActive`): the pane would start to
 * charge by itself, so the backend finds it a login first (move_left_behind).
 */
export function releasesPinOnLimit(p: {
  fixed: boolean
  keyActive: boolean
  policyMode: 'off' | 'notify' | 'auto' | undefined
  remote: boolean
  isLogin: boolean
  canRebuild: boolean
}): boolean {
  return p.fixed && !p.keyActive && p.policyMode === 'auto' && !p.remote && !p.isLogin && p.canRebuild
}

/**
 * The restore half of releasesPinOnLimit: a pane fixed to an account whose
 * reading says it is spent opens on the live login instead of on that
 * account, and follows it from then on. Without this a restored placeholder
 * kept its pin and came back on an account that cannot answer (12-21).
 */
export function restoreReleasesSpentPin(p: {
  fixed: boolean
  keyActive: boolean
  spent: boolean
  policyMode: 'off' | 'notify' | 'auto' | undefined
  remote: boolean
  isLogin: boolean
}): boolean {
  return p.spent && releasesPinOnLimit({ ...p, canRebuild: true })
}

/**
 * The following panes a new default `target` would move: claude panes that
 * can be rebuilt and do not already run on it. On the shared login or on an
 * account dir alike — the rebuild pins the pane to the target either way.
 * `profileId` on a row is the account the pane runs on now.
 */
export function followingPaneRows(
  panes: FollowPaneInput[],
  opts: {
    target: string
    liveId: string | null
    dirSignedIn: (id: string) => boolean
    isFollowing: (paneId: string) => boolean
  },
): FollowSwitchRow[] {
  const rows: FollowSwitchRow[] = []
  for (const p of panes) {
    if (!p.realized || p.agentKey !== FOLLOW_SWITCH_AGENT || !p.canRebuild) continue
    if (!opts.isFollowing(p.id)) continue
    const current = effectiveAccount(p.profileId, opts.liveId, opts.dirSignedIn)
    if (current === opts.target) continue
    rows.push({
      paneId: p.id,
      name: p.name,
      profileId: current,
      state: p.busy ? 'running' : p.usageLimited ? 'quota' : 'idle',
      checked: true,
    })
  }
  return rows
}

/** What the main window lends the quota badge's account list. */
export interface AccountFollowActions {
  followingCount: () => number
  /** The pane ids choosing `target` would move, after asking about running
   *  ones; null when the user cancelled. `target` is a pin (the built-in
   *  Default as DEFAULT_SLOT_ID). */
  plan: (target: string) => Promise<string[] | null>
  move: (paneIds: string[], target: string) => Promise<void>
}

export const accountFollowKey: InjectionKey<AccountFollowActions> = Symbol('account-follow')

/** What the main window lends the quota badge under scheme A. */
export interface AccountPinActions {
  /** Claude panes in this window fixed to an account's own dir. */
  fixedCount: () => number
  /** Claude panes in this window that follow the account but run on an API key. */
  onKeyCount: () => number
  /** "Make all follow": reopen both on the live login. */
  unpinAll: () => Promise<void>
  /** Reopen one fixed pane in `profileId`'s own dir; nothing else changes. */
  movePane: (paneId: string, profileId: string) => Promise<void>
}

export const accountPinKey: InjectionKey<AccountPinActions> = Symbol('account-pin')


/**
 * Whether the user is told that a claude pane runs on another account than
 * its spawn asked for (the backend's pane.account_resolved). A following pane
 * carries its last account along and is expected to land on the active one;
 * an account somebody chose for the pane is not.
 */
export function accountSubstitutionNotice(p: {
  picked: boolean
  requested: string
  resolved: string
  live: string
}): boolean {
  if (!p.requested || p.requested === p.resolved) return false
  return p.picked || p.resolved !== p.live
}
