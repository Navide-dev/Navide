import { describe, expect, it } from 'vitest'
import { STATUS_BAR_MEDIUM_MIN, STATUS_BAR_WIDE_MIN, statusBarDensity } from '../statusBarDensity'

describe('statusBarDensity', () => {
  it('maps the bar width to three levels at the documented thresholds', () => {
    expect(statusBarDensity(1440)).toBe('wide')
    expect(statusBarDensity(STATUS_BAR_WIDE_MIN)).toBe('wide')
    expect(statusBarDensity(STATUS_BAR_WIDE_MIN - 1)).toBe('medium')
    expect(statusBarDensity(STATUS_BAR_MEDIUM_MIN)).toBe('medium')
    expect(statusBarDensity(STATUS_BAR_MEDIUM_MIN - 1)).toBe('narrow')
    expect(statusBarDensity(360)).toBe('narrow')
  })
})
