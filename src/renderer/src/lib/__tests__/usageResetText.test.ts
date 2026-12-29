import { beforeAll, describe, expect, it } from 'vitest'
import { i18n } from '@navide/plugin-ui/foundation'
import type { UsageSnapshot, UsageWindow } from '../../composables/useUsage'
import { accountResetLine, usedUpText, windowResetLine, zoneCity } from '../usageResetText'

const t = (key: string, params?: Record<string, unknown>): string => i18n.global.t(key, params ?? {})
const te = (key: string): boolean => i18n.global.te(key)

// Local-time fields are asserted through the same Date getters the code uses,
// so the test holds on a machine in any zone.
const NOW = Date.parse('2026-12-16T12:00:00Z')
const at = (iso: string): string => {
  const d = new Date(Date.parse(iso))
  const pad = (n: number): string => String(n).padStart(2, '0')
  return `${d.getMonth() + 1}/${d.getDate()} at ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function win(over: Partial<UsageWindow>): UsageWindow {
  return { kind: 'weekly', label: 'Weekly', usedPercent: 50, resetsAt: '2026-12-18T04:00:00Z', ...over }
}

function snap(windows: UsageWindow[], over: Partial<UsageSnapshot> = {}): UsageSnapshot {
  return {
    provider: 'claude',
    status: 'ok',
    planType: null,
    windows,
    fetchedAt: '2026-12-16T11:00:00Z',
    error: null,
    ...over
  } as UsageSnapshot
}

beforeAll(() => {
  i18n.global.locale.value = 'en-US'
})

describe('zoneCity', () => {
  it('names a known zone in the UI language and falls back to the zone itself', () => {
    expect(zoneCity(t, te, 'Asia/Tokyo')).toBe('Tokyo')
    expect(zoneCity(t, te, 'America/Argentina/Buenos_Aires')).toBe('Buenos Aires')
    i18n.global.locale.value = 'zh-TW'
    expect(zoneCity(t, te, 'Asia/Tokyo')).toBe('東京')
    expect(zoneCity(t, te, 'Asia/Taipei')).toBe('台北')
    i18n.global.locale.value = 'en-US'
  })
})

describe('windowResetLine', () => {
  it('writes the date, weekday, time and city', () => {
    const line = windowResetLine(win({}), t, te, 'en-US', NOW, 'Asia/Tokyo')
    expect(line).toMatch(/^Resets \w{3} /)
    expect(line.endsWith(`${at('2026-12-18T04:00:00Z')} (Tokyo)`)).toBe(true)
    expect(line).not.toContain('day')
  })

  it('writes nothing once the reset passed or when there is none', () => {
    expect(windowResetLine(win({ resetsAt: '2026-12-16T11:00:00Z' }), t, te, 'en-US', NOW)).toBe('')
    expect(windowResetLine(win({ resetsAt: null }), t, te, 'en-US', NOW)).toBe('')
  })
})

describe('accountResetLine', () => {
  it('says when a used-up account comes back, in hours within a day', () => {
    const line = accountResetLine(snap([win({ usedPercent: 100, resetsAt: '2026-12-16T23:00:00Z' })]), false, t, te, 'en-US', NOW, 'Asia/Tokyo')
    expect(line).toEqual({ text: 'Used up · back in 11h', tone: 'crit' })
  })

  it('uses the latest reset when several general limits are spent', () => {
    const line = accountResetLine(
      snap([
        win({ kind: 'session', usedPercent: 100, resetsAt: '2026-12-16T14:00:00Z' }),
        win({ usedPercent: 100, resetsAt: '2026-12-19T13:00:00Z' })
      ]),
      false, t, te, 'en-US', NOW, 'Asia/Tokyo'
    )
    expect(line?.text).toBe(`Used up · back ${at('2026-12-19T13:00:00Z')} (Tokyo)`)
  })

  it('ignores a spent per-model bucket', () => {
    const line = accountResetLine(
      snap([win({ usedPercent: 30 }), win({ kind: 'weekly-model', usedPercent: 100 })]),
      false, t, te, 'en-US', NOW, 'Asia/Tokyo'
    )
    expect(line).toEqual({ text: `Resets ${at('2026-12-18T04:00:00Z')} (Tokyo)`, tone: '' })
  })

  it('says a saved reading whose reset passed should have recovered', () => {
    const line = accountResetLine(snap([win({ usedPercent: 100, expired: true })], { stale: true }), false, t, te, 'en-US', NOW)
    expect(line?.tone).toBe('ok')
    expect(line?.text).toBe(t('usage.acct-reset-passed'))
  })

  it('asks a signed-out account to sign in and stays quiet without a reading', () => {
    expect(accountResetLine(undefined, true, t, te, 'en-US', NOW)?.text).toBe(t('usage.acct-reset-signed-out'))
    expect(accountResetLine(undefined, false, t, te, 'en-US', NOW)).toBeNull()
    expect(accountResetLine(snap([], { status: 'error' }), false, t, te, 'en-US', NOW)).toBeNull()
  })

  it('counts minutes in the last hour', () => {
    const line = accountResetLine(snap([win({ usedPercent: 100, resetsAt: '2026-12-16T12:20:00Z' })]), false, t, te, 'en-US', NOW)
    expect(line?.text).toBe('Used up · back in 20 min')
  })
})

describe('usedUpText', () => {
  const spentUntil = (resetsAt: string | null): string | null =>
    usedUpText(snap([win({ usedPercent: 100, resetsAt })]), t, NOW)

  it('says roughly how long until a used-up account is back', () => {
    expect(spentUntil('2026-12-16T12:20:00Z')).toBe('Used up, back in about 20 min')
    expect(spentUntil('2026-12-16T14:00:00Z')).toBe('Used up, back in about 2h')
    expect(spentUntil('2026-12-18T11:00:00Z')).toBe('Used up, back in about 47h')
    expect(spentUntil('2026-12-19T13:00:00Z')).toBe('Used up, back in about 3 days')
  })

  it('waits for the last of several spent limits', () => {
    const both = snap([
      win({ kind: 'session', usedPercent: 100, resetsAt: '2026-12-16T14:00:00Z' }),
      win({ usedPercent: 100, resetsAt: '2026-12-19T13:00:00Z' })
    ])
    expect(usedUpText(both, t, NOW)).toBe('Used up, back in about 3 days')
  })

  it('names no time when the reset is unknown or already behind', () => {
    expect(spentUntil(null)).toBe('Used up')
    expect(spentUntil('2026-12-16T11:00:00Z')).toBe('Used up')
  })

  it('is null for an account that can still run', () => {
    expect(usedUpText(undefined, t, NOW)).toBeNull()
    expect(usedUpText(snap([win({ usedPercent: 99.6 })]), t, NOW)).toBeNull()
    expect(usedUpText(snap([win({ usedPercent: 30 }), win({ kind: 'weekly-model', usedPercent: 100 })]), t, NOW)).toBeNull()
    expect(usedUpText(snap([win({ usedPercent: 100, expired: true })], { stale: true }), t, NOW)).toBeNull()
  })
})
