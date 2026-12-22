/** How long a turn in flight may show no sign of life before it is flagged. */
export const PANE_STUCK_AFTER_MS = 20 * 60_000

/** A turn that showed nothing past this long after its first activity is no
 *  turn: a CLI at work keeps its log or its spinner moving. */
export const TURN_FIRST_SIGNS_MS = 10_000

export interface PaneStuckInput {
  /** The pane's turn has started and not ended (see turnOpen). */
  turnInFlight: boolean
  /** Last activity the CLI's own session log reported (0 = never). */
  lastLogActivityAt: number
  /** Last time the terminal's cleaned text changed (0 = never). */
  lastOutputAt: number
  now: number
  afterMs?: number
}

/**
 * When a pane went quiet in the middle of a turn, or null when it is not stuck.
 *
 * Nothing watched for this before: a CLI that hung mid-turn, or a pane Navide
 * still counts as mid-turn after an interrupt left it at its prompt, showed
 * "running" for as long as anyone cared to look. Both signals must be quiet: a
 * long command keeps printing while the log waits on its result, and a long
 * model call keeps the log moving while the screen sits still. A pane whose
 * CLI never reported log activity is left out, since there is nothing to
 * measure silence against.
 */
export function paneStuckSince(input: PaneStuckInput): number | null {
  if (!input.turnInFlight || input.lastLogActivityAt <= 0) return null
  const last = Math.max(input.lastLogActivityAt, input.lastOutputAt)
  return input.now - last >= (input.afterMs ?? PANE_STUCK_AFTER_MS) ? last : null
}

/**
 * Whether a pane's turn started and has not ended: activity newer than its
 * last turn end or interrupt, for a CLI that reports its turn end.
 *
 * Not isTurnInFlight: its TURN_STALE_MS fuse ends any turn quiet for two
 * minutes, so a turn quiet for PANE_STUCK_AFTER_MS never read as in flight and
 * no pane was ever flagged. Unbounded here on purpose — the silence itself is
 * what paneStuckSince measures. A CLI whose turn end is only inferred from
 * silence (VENDORS_WITHOUT_TURN_END) has no record to stay open, so it is
 * never in a turn by this reading.
 *
 * One event can also land after a finished turn's end with no turn behind it:
 * Claude Code writes its grey prompt suggestion with an agent of its own,
 * whose SubagentStop follows Stop (12-22). Nothing ends such a "turn", so a
 * finished pane would read as stuck 20 minutes later. The turn counts as open
 * only once its log or its screen moved on from the first activity.
 */
export function turnOpen(t: {
  trustsTurnEnd: boolean
  lastActiveAt: number
  lastTurnEndAt: number
  /** The turn's first activity (0 = unknown, not checked). */
  turnStartedAt?: number
  lastOutputAt?: number
}): boolean {
  if (!t.trustsTurnEnd || t.lastActiveAt <= t.lastTurnEndAt) return false
  const startedAt = t.turnStartedAt ?? 0
  return startedAt <= 0 || Math.max(t.lastActiveAt, t.lastOutputAt ?? 0) - startedAt > TURN_FIRST_SIGNS_MS
}
