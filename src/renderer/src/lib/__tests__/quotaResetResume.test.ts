import { describe, expect, it } from 'vitest'
import { QUOTA_UNKNOWN_RESET_EPISODE_MS, quotaResetAlreadyResumed, shouldResumeAfterQuotaReset, type QuotaResetResumeInput } from '../quotaResetResume'

const base: QuotaResetResumeInput = { enabled: true, realized: true, isLogin: false, loopActive: false, quotaGated: false, alreadyResumed: false }

describe('shouldResumeAfterQuotaReset', () => {
  it('resumes an ordinary pane the limit stopped', () => {
    expect(shouldResumeAfterQuotaReset(base)).toBe(true)
  })

  it('leaves a loop to its own resume', () => {
    expect(shouldResumeAfterQuotaReset({ ...base, loopActive: true })).toBe(false)
  })

  it('leaves a pane a failover switch holds', () => {
    expect(shouldResumeAfterQuotaReset({ ...base, quotaGated: true })).toBe(false)
  })

  it('does nothing when turned off, on a sign-in pane or an unopened one', () => {
    expect(shouldResumeAfterQuotaReset({ ...base, enabled: false })).toBe(false)
    expect(shouldResumeAfterQuotaReset({ ...base, isLogin: true })).toBe(false)
    expect(shouldResumeAfterQuotaReset({ ...base, realized: false })).toBe(false)
  })

  // Review 12-09: a reading hovering at the line clears and re-raises the
  // flag; each clear must not send another continue into the limit.
  it('continues once per limit', () => {
    expect(shouldResumeAfterQuotaReset({ ...base, alreadyResumed: true })).toBe(false)
  })
})

// Review 12-09 (3): with no reset time the limit was keyed by when it was
// seen, which changes every time the flag comes back.
describe('quotaResetAlreadyResumed', () => {
  it('goes once per reset time', () => {
    expect(quotaResetAlreadyResumed(undefined, 5_000, 1)).toBe(false)
    expect(quotaResetAlreadyResumed({ until: 5_000, at: 1 }, 5_000, 2)).toBe(true)
    expect(quotaResetAlreadyResumed({ until: 5_000, at: 1 }, 9_000, 2)).toBe(false)
  })

  it('goes once per spell when the reset time is unknown', () => {
    expect(quotaResetAlreadyResumed({ until: null, at: 1_000 }, null, 1_000 + 60_000)).toBe(true)
    expect(quotaResetAlreadyResumed({ until: null, at: 1_000 }, null, 1_000 + QUOTA_UNKNOWN_RESET_EPISODE_MS)).toBe(false)
    // A known reset after an unknown one is a limit of its own.
    expect(quotaResetAlreadyResumed({ until: null, at: 1_000 }, 5_000, 2_000)).toBe(false)
  })
})
