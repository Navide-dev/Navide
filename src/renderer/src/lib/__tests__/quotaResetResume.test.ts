import { describe, expect, it } from 'vitest'
import { shouldResumeAfterQuotaReset, type QuotaResetResumeInput } from '../quotaResetResume'

const base: QuotaResetResumeInput = { enabled: true, realized: true, isLogin: false, loopActive: false, quotaGated: false }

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
})
