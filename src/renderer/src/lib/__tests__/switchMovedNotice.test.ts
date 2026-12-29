import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createSwitchMovedNotice } from '../switchMovedNotice'

describe('createSwitchMovedNotice', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  it('counts the panes that move within ten seconds in one notice, each once', () => {
    const show = vi.fn()
    const notice = createSwitchMovedNotice(show)
    notice.moved('a')
    vi.advanceTimersByTime(9_999)
    notice.moved('b')
    notice.moved('b')
    expect(show).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(show).toHaveBeenCalledExactlyOnceWith(['a', 'b'])
    vi.advanceTimersByTime(60_000)
    expect(show).toHaveBeenCalledTimes(1)
  })

  it('tells of one that moves later by itself', () => {
    const show = vi.fn()
    const notice = createSwitchMovedNotice(show)
    notice.moved('a')
    notice.moved('b')
    vi.advanceTimersByTime(3 * 3_600_000)
    notice.moved('c')
    vi.advanceTimersByTime(10_000)
    expect(show.mock.calls).toEqual([[['a', 'b']], [['c']]])
  })
  it('follows a pane reopened under a new id, and no other', () => {
    const show = vi.fn()
    const notice = createSwitchMovedNotice(show)
    notice.moved('a')
    notice.rekey('a', 'a2')
    notice.rekey('x', 'x2')
    vi.advanceTimersByTime(10_000)
    expect(show).toHaveBeenCalledExactlyOnceWith(['a2'])
  })
})
