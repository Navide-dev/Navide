import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'

import { OUTPUT_LOST_GATHER_MS, OUTPUT_LOST_NOTICE_GAP_MS, createOutputLostNotice } from '../outputLostNotice'

// Lost output is a window-level problem: several panes lose output in the same
// stall, and one notice naming them says it once (review follow-up, 0.2.55).
describe('createOutputLostNotice', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  it('gathers panes that lose output together into one notice', () => {
    const show = vi.fn()
    const notice = createOutputLostNotice(show)
    notice.note('alpha')
    notice.note('beta')
    notice.note('alpha')
    expect(show).not.toHaveBeenCalled()
    vi.advanceTimersByTime(OUTPUT_LOST_GATHER_MS)
    expect(show.mock.calls).toEqual([[['alpha', 'beta']]])
  })

  it('shows at most one notice per gap, carrying every pane from it', () => {
    const show = vi.fn()
    const notice = createOutputLostNotice(show)
    notice.note('alpha')
    vi.advanceTimersByTime(OUTPUT_LOST_GATHER_MS)
    notice.note('beta')
    vi.advanceTimersByTime(3_000)
    notice.note('gamma')
    vi.advanceTimersByTime(OUTPUT_LOST_NOTICE_GAP_MS - 3_000 - 1)
    expect(show).toHaveBeenCalledTimes(1)
    vi.advanceTimersByTime(1)
    expect(show.mock.calls[1]).toEqual([['beta', 'gamma']])
  })
})
