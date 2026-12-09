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
