import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import {
  OUTPUT_LOST_GATHER_MS, OUTPUT_LOST_LISTED_PANES, OUTPUT_LOST_NOTICE_GAP_MS,
  createOutputLostNotice, paneListText,
} from '../outputLostNotice'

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

// The pane names are joined the way the language joins a list, and a long
// list is cut to its first few plus a count (review follow-up, 0.2.55).
describe('paneListText', () => {
  const more = (count: number): string => `${count} more`

  it('joins names as a list in the language', () => {
    expect(paneListText(['alpha'], 'en-US', more)).toBe('alpha')
    expect(paneListText(['alpha', 'beta'], 'en-US', more)).toBe('alpha and beta')
    expect(paneListText(['alpha', 'beta', 'gamma'], 'zh-TW', more)).toContain('alpha、beta')
    expect(paneListText(['alpha', 'beta'], 'ja-JP', more)).toBe('alpha、beta')
  })

  it('names the first few and counts the rest', () => {
    expect(OUTPUT_LOST_LISTED_PANES).toBe(3)
    expect(paneListText(['a', 'b', 'c'], 'en-US', more)).toBe('a, b, and c')
    expect(paneListText(['a', 'b', 'c', 'd', 'e'], 'en-US', more)).toBe('a, b, c, and 2 more')
  })

  it('is what the window notice uses, with the plural key for the rest', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/renderer/src/lib/windowOutputLostNotice.ts'), 'utf8')
    expect(src).toContain('paneListText(names,')
    expect(src).toContain("'pane.terminal.output-lost-more', { count }")
    expect(src).not.toContain("names.join(', ')")
  })
})
