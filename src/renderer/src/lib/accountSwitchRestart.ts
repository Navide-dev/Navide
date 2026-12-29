import { FOLLOW_SWITCH_AGENT } from './accountFollowSwitch'
import { screenShowsLimitMenu } from './claudeLimitMenu'

/**
 * One pane's restart for a forced account switch (plan fb667e, scheme A).
 *
 * A claude switch moves no credential: the pane is rebuilt through the resume
 * path onto the new account's own dir, keeping its scrollback, name and
 * bindings (the rebuild hands its identity to the replacement). A pane that
 * was mid-turn loses that turn; it is told apart so the user hears about it —
 * the badge, the toast and the bound chats — instead of finding a half-done
 * answer later. A pane the usage limit had stopped is told to carry on once it
 * is back, as an automatic switch's restart already does.
 */
export interface SwitchRestartDeps {
  /** A turn is running in the pane right now. */
  running: (paneId: string) => boolean
  rebuild: (
    paneId: string,
    opts: {
      suppressBusyToast: true
      forceWhenRunning: true
      preserveScrollback?: boolean
      offerContinue?: boolean
      onReplaced: (newPaneId: string) => void
    },
  ) => Promise<string | undefined>
  /** Called once per pane whose running turn the restart cut off. */
  interrupted: (newPaneId: string, previousPaneId: string) => void
  /** The pane is stopped at its usage limit (the limit menu, or the limit
   *  sentence lit) right now. Optional: callers without it never continue. */
  atLimit?: (paneId: string) => boolean
  /** Called once per pane the usage limit had stopped, after it came back on
   *  the new account: tell it (and whoever opened it) to carry on. */
  resumedFromLimit?: (newPaneId: string, previousPaneId: string) => void
  /** Called as soon as a pane the usage limit had stopped has its
   *  replacement, before the resumed CLI repaints its history: that repaint
   *  shows the old limit banner again, which is not the new account's. */
  replacedAtLimit?: (newPaneId: string, previousPaneId: string) => void
}

export async function restartPaneForAccountSwitch(
  paneId: string,
  agentKey: string,
  deps: SwitchRestartDeps,
): Promise<string | undefined> {
  const claude = agentKey === FOLLOW_SWITCH_AGENT
  const wasRunning = claude && deps.running(paneId)
  const wasAtLimit = claude && (deps.atLimit?.(paneId) ?? false)
  let replacement: string | null = null
  const failure = await deps.rebuild(paneId, {
    suppressBusyToast: true,
    forceWhenRunning: true,
    ...(claude ? { preserveScrollback: true } : {}),
    ...(wasRunning ? { offerContinue: true } : {}),
    onReplaced: (id) => {
      replacement = id
      if (wasAtLimit) deps.replacedAtLimit?.(id, paneId)
    },
  })
  if (failure === undefined && wasRunning && replacement) deps.interrupted(replacement, paneId)
  if (failure === undefined && wasAtLimit) deps.resumedFromLimit?.(replacement ?? paneId, paneId)
  return failure
}

/**
 * Whether a forced switch of `agentKey` moves this pane. A claude pane fixed
 * to its own account (it does not follow the active one) stays where it is:
 * the backend does not count it either (ws_handlers._switch_reaches).
 */
export function switchMovesPane(paneId: string, agentKey: string, follows: (paneId: string) => boolean): boolean {
  return agentKey !== FOLLOW_SWITCH_AGENT || follows(paneId)
}

/** At most this many switched panes come back at once: each resume repaints
 *  its history and may raise Claude's account dialog, and 33 at a time left
 *  the window and backend too far behind to answer those (12-11). */
export const SWITCH_RESTART_PARALLEL = 3
/** The longest one restart waits for a slot: a pane that never settles holds
 *  the rest back no longer than this. */
export const SWITCH_RESTART_SLOT_WAIT_MS = 60_000
const SWITCH_RESTART_SLOT_POLL_MS = 500

/** Wait until fewer than SWITCH_RESTART_PARALLEL switched panes are still
 *  coming back (`settling`: booting, or on the account dialog), bounded by
 *  SWITCH_RESTART_SLOT_WAIT_MS. */
export async function waitForSwitchRestartSlot(deps: {
  settling: () => number
  now: () => number
  sleep: (ms: number) => Promise<void>
}): Promise<void> {
  const start = deps.now()
  while (deps.settling() >= SWITCH_RESTART_PARALLEL && deps.now() - start < SWITCH_RESTART_SLOT_WAIT_MS) {
    await deps.sleep(SWITCH_RESTART_SLOT_POLL_MS)
  }
}

export interface SwitchRestartRequest {
  /** Panes seen at their usage limit by the switches this round answers. */
  limited: Map<string, number | null>
  /** When the latest of those switches arrived: a pane whose restart began
   *  after it already runs on the newest account. */
  since: number
  /** One of those switches was the user's own (window or chat). */
  byUser?: boolean
}

/**
 * Switches in quick succession (three from a chat within a minute) answer
 * with one restart per pane, onto the last account chosen: a switch that
 * arrives while a round runs does not start a round of its own; one follow-up
 * round runs right after, for every switch that came in meanwhile. Nothing is
 * delayed or throttled — the running round keeps restarting at full speed,
 * and its later restarts already land on the newest account.
 */
export function createSwitchRestartCoalescer(
  run: (agentKey: string, req: SwitchRestartRequest) => Promise<void>,
  now: () => number = Date.now,
) {
  const running = new Set<string>()
  const queued = new Map<string, SwitchRestartRequest>()

  async function request(agentKey: string, limited: ReadonlyMap<string, number | null>, byUser = false): Promise<void> {
    const since = now()
    if (running.has(agentKey)) {
      const prior = queued.get(agentKey)
      queued.set(agentKey, { limited: new Map([...(prior?.limited ?? []), ...limited]), since, byUser: byUser || prior?.byUser })
      return
    }
    running.add(agentKey)
    try {
      let next: SwitchRestartRequest | undefined = { limited: new Map(limited), since, byUser }
      while (next) {
        await run(agentKey, next)
        next = queued.get(agentKey)
        queued.delete(agentKey)
      }
    } finally {
      running.delete(agentKey)
      queued.delete(agentKey)
    }
  }

  return { request }
}

/** Restart order after a switch: panes the limit stopped first (their work is
 *  what waits on the switch), then panes a chat is bound to (someone is
 *  reading them), then the rest; otherwise in the order given. */
export function orderSwitchRestarts<T>(
  items: readonly T[],
  rank: { atLimit: (item: T) => boolean; chatBound: (item: T) => boolean },
): T[] {
  const tier = (item: T): number => (rank.atLimit(item) ? 0 : rank.chatBound(item) ? 1 : 2)
  return items
    .map((item, index) => ({ item, index, tier: tier(item) }))
    .sort((a, b) => a.tier - b.tier || a.index - b.index)
    .map((x) => x.item)
}

/** The screen's last lines judged for the limit: the limit sentence sits just
 *  above the prompt box. Anything higher up is history. */
export const LIMIT_SCREEN_TAIL_LINES = 12

/** The pane's screen shows it stopped at its limit: Claude's limit menu, or
 *  the limit sentence (`sentenceHit`, the limit detector) among the last
 *  non-empty lines. */
export function screenShowsLimit(screen: string, sentenceHit: (tail: string) => boolean): boolean {
  if (screenShowsLimitMenu(screen)) return true
  const tail = screen.split('\n').filter((line) => line.trim() !== '').slice(-LIMIT_SCREEN_TAIL_LINES).join('\n')
  return tail !== '' && sentenceHit(tail)
}
