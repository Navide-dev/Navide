/**
 * A pane the usage limit stopped carries on by itself once its quota is back,
 * when no other account could take over (plan 0-2-55_72703f G6). A looping
 * pane already resumes through its own loop watcher; this covers every other
 * pane, which used to wait at its prompt (or on Claude's limit menu) until
 * someone typed "continue".
 */

/** Settings key: resume a pane stopped by its usage limit once the limit
 *  resets. Default on. */
export const QUOTA_RESET_RESUME_SETTING_KEY = 'agentTeam.quotaResetResume'

/** With no reset time to tell one limit from the next, one continue covers a
 *  spell this long (a usage window). */
export const QUOTA_UNKNOWN_RESET_EPISODE_MS = 5 * 60 * 60_000

/** The last automatic continue a pane got: for which reset time (null when
 *  none was known), and when. */
export interface QuotaResetResumed {
  until: number | null
  at: number
}

/** Whether the limit that just went already got its continue: the same reset
 *  time, or, with none known, a continue within the same spell. */
export function quotaResetAlreadyResumed(
  last: QuotaResetResumed | undefined,
  until: number | null | undefined,
  now: number,
): boolean {
  if (!last) return false
  if (until != null) return last.until === until
  return last.until === null && now - last.at < QUOTA_UNKNOWN_RESET_EPISODE_MS
}

export interface QuotaResetResumeInput {
  /** The user's QUOTA_RESET_RESUME_SETTING_KEY. */
  enabled: boolean
  realized: boolean
  isLogin: boolean
  /** A loop resumes through fireLoopResume, never twice. */
  loopActive: boolean
  /** A failover switch holds the pane (quotaGateIncidentId): the incident,
   *  not the clock, says when it goes on. */
  quotaGated: boolean
  /** This limit (its reset time) already got its continue: a reading at the
   *  line can clear and raise the flag again, and each clear is not another. */
  alreadyResumed: boolean
}

/** Whether a pane whose usage-limit flag just went (the reset came, or a
 *  reading says the quota is back) is told to continue its task. */
export function shouldResumeAfterQuotaReset(input: QuotaResetResumeInput): boolean {
  return input.enabled && input.realized && !input.isLogin && !input.loopActive && !input.quotaGated && !input.alreadyResumed
}
