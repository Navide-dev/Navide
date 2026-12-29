// Reset wording for the quota panel: when each limit resets, and when a
// used-up account comes back. Times are shown
// in this computer's time zone, always followed by its city, because one
// reading looks different on two machines set to different zones.
import type { UsageSnapshot, UsageWindow } from '../composables/useUsage'

type Translate = (key: string, params?: Record<string, unknown>) => string
type HasKey = (key: string) => boolean

const HOUR_MS = 3_600_000
const DAY_MS = 86_400_000
const HEADLINE_KINDS = new Set(['session', 'weekly', 'monthly'])

export function localTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone ?? ''
}

/** City of an IANA zone in the UI language: a translated name for the
 *  common zones, otherwise the zone's own last segment ("Los Angeles"). */
export function zoneCity(t: Translate, te: HasKey, zone: string = localTimeZone()): string {
  if (!zone) return ''
  const key = `usage.tz-city.${zone.replace(/\//g, '-')}`
  if (te(key)) return t(key)
  return (zone.split('/').pop() ?? zone).replace(/_/g, ' ')
}

function parts(resetsAt: string, locale: string): { date: string; weekday: string; time: string } {
  const d = new Date(Date.parse(resetsAt))
  const pad = (n: number): string => String(n).padStart(2, '0')
  return {
    date: `${d.getMonth() + 1}/${d.getDate()}`,
    weekday: new Intl.DateTimeFormat(locale, { weekday: 'short' }).format(d),
    time: `${pad(d.getHours())}:${pad(d.getMinutes())}`
  }
}

function valid(resetsAt: string | null | undefined): resetsAt is string {
  return !!resetsAt && Number.isFinite(Date.parse(resetsAt))
}

/** One quota row's reset line: "Resets Fri 12/18 at 12:00 (Tokyo)". */
export function windowResetLine(
  w: UsageWindow,
  t: Translate,
  te: HasKey,
  locale: string,
  nowMs: number = Date.now(),
  zone: string = localTimeZone()
): string {
  if (!valid(w.resetsAt) || Date.parse(w.resetsAt) <= nowMs) return ''
  return t('usage.reset-at-weekday', { ...parts(w.resetsAt, locale), city: zoneCity(t, te, zone) })
}

/** "in 11 hours" inside a day, otherwise the date, time and city. */
function when(
  resetsAt: string,
  kind: 'resets' | 'recovers',
  t: Translate,
  te: HasKey,
  locale: string,
  nowMs: number,
  zone: string
): string {
  const left = Date.parse(resetsAt) - nowMs
  if (left < DAY_MS) {
    const time = left >= HOUR_MS
      ? t('usage.duration-hours', { n: Math.round(left / HOUR_MS) })
      : t('usage.duration-minutes', { n: Math.max(1, Math.ceil(left / 60_000)) })
    return t(`usage.acct-${kind}-in`, { time })
  }
  const { date, time } = parts(resetsAt, locale)
  return t(`usage.acct-${kind}-at`, { date, time, city: zoneCity(t, te, zone) })
}

/** The general limits an account has spent. */
function spentWindows(snap: UsageSnapshot): UsageWindow[] {
  return snap.windows.filter((w) => HEADLINE_KINDS.has(w.kind) && !w.expired && w.usedPercent >= 100)
}

/** The latest reset still ahead: every spent limit must reset before the
 *  account can run again. */
function latestReset(spent: UsageWindow[], nowMs: number): string | undefined {
  return spent
    .map((w) => w.resetsAt)
    .filter((r): r is string => valid(r) && Date.parse(r) > nowMs)
    .sort((a, b) => Date.parse(b) - Date.parse(a))[0]
}

/** Beside the switch button of a used-up account: roughly how long until it
 *  is back, or only that it is used up when no reset time is known. Null
 *  while the account can still run. */
export function usedUpText(
  snap: UsageSnapshot | undefined,
  t: Translate,
  nowMs: number = Date.now()
): string | null {
  if (!snap || snap.status !== 'ok') return null
  const spent = spentWindows(snap)
  if (spent.length === 0) return null
  const ahead = latestReset(spent, nowMs)
  if (!ahead) return t('usage.acct-used-up')
  const left = Date.parse(ahead) - nowMs
  const time = left < HOUR_MS
    ? t('usage.duration-minutes', { n: Math.max(1, Math.ceil(left / 60_000)) })
    : left < 2 * DAY_MS
      ? t('usage.duration-hours', { n: Math.round(left / HOUR_MS) })
      : t('usage.duration-days', { n: Math.round(left / DAY_MS) })
  return t('usage.acct-used-up-back-in', { time })
}

export interface AccountResetLine {
  text: string
  tone: 'crit' | 'ok' | ''
}

/** The reset line under one account in the switch list, or null when there
 *  is nothing to say. A used-up account names when it comes back — the
 *  latest reset among its spent general limits, since all of them must reset
 *  before it can run. A saved reading whose reset has passed says the account
 *  should have recovered rather than claiming a figure nobody has read. */
export function accountResetLine(
  snap: UsageSnapshot | undefined,
  signedOut: boolean,
  t: Translate,
  te: HasKey,
  locale: string,
  nowMs: number = Date.now(),
  zone: string = localTimeZone()
): AccountResetLine | null {
  if (signedOut) return { text: t('usage.acct-reset-signed-out'), tone: '' }
  if (!snap || snap.status !== 'ok') return null
  const general = snap.windows.filter((w) => HEADLINE_KINDS.has(w.kind))
  const spent = spentWindows(snap)
  if (spent.length > 0) {
    const ahead = latestReset(spent, nowMs)
    return {
      text: ahead ? when(ahead, 'recovers', t, te, locale, nowMs, zone) : t('usage.acct-used-up'),
      tone: 'crit'
    }
  }
  if (general.some((w) => w.expired)) return { text: t('usage.acct-reset-passed'), tone: 'ok' }
  const current = snap.windows.filter((w) => !w.expired)
  const headline = current.find((w) => HEADLINE_KINDS.has(w.kind)) ?? current[0]
  if (!headline || !valid(headline.resetsAt) || Date.parse(headline.resetsAt) <= nowMs) return null
  return { text: when(headline.resetsAt, 'resets', t, te, locale, nowMs, zone), tone: '' }
}
