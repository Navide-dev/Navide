// Settings → General → Usage statistics: the page's numbers, read from the
// local backend (usage_stats.get) and shaped for the screen here. Nothing in
// this file reaches the network.

export type UsagePeriod = '7d' | '30d' | 'all'
export const USAGE_PERIODS: UsagePeriod[] = ['7d', '30d', 'all']

/** The features counted, in the backend's order (usage_stats.FEATURES). */
export const USAGE_FEATURES = [
  'pane_opened',
  'message_sent',
  'account_switched',
  'schedule_run',
  'pipeline_run',
  'share_link_created',
] as const

export const USAGE_ERROR_GROUPS = ['timeout', 'quota', 'login', 'other'] as const
export const USAGE_OTHER_KEYS = ['quota_cycles', 'ships', 'evolve_runs', 'schedule_runs', 'pipeline_runs'] as const

export interface UsageSettings {
  record: boolean
  /** null keeps everything. */
  retention_days: number | null
}

export interface UsageReport {
  period: UsagePeriod
  /** First local day of the period (YYYY-MM-DD); null for all of it. */
  since_day: string | null
  today: string
  totals: { calls: number; tokens: number; panes: number; sessions: number; automation: number; errors: number }
  daily: { day: string; vendor: string; calls: number }[]
  models: { vendor: string; model: string; calls: number; tokens: number }[]
  features: { id: string; count: number }[]
  other: Record<(typeof USAGE_OTHER_KEYS)[number], number>
  errors: { group: string; count: number }[]
  settings: UsageSettings
}

/** Series colours, one per CLI in the order they first appear. */
const SERIES_COLORS = [
  'var(--accent-emphasis)',
  'var(--done-emphasis)',
  'var(--success-emphasis)',
  'var(--attention-emphasis)',
  'var(--danger-emphasis)',
]

export function seriesColor(index: number): string {
  return SERIES_COLORS[index] ?? 'var(--text-secondary)'
}

export interface ChartBucket {
  /** YYYY-MM-DD, or YYYY-MM when the chart is by month. */
  key: string
  total: number
  /** Calls per vendor, in the chart's vendor order. */
  values: number[]
}

export interface UsageChart {
  vendors: string[]
  buckets: ChartBucket[]
  byMonth: boolean
  max: number
}

/** Past this many days the "all" chart is drawn by month. */
export const MONTHLY_AFTER_DAYS = 92

function parseDay(day: string): Date {
  const [y, m, d] = day.split('-').map(Number)
  return new Date(y, (m || 1) - 1, d || 1)
}

function dayKey(date: Date): string {
  const p = (n: number): string => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${p(date.getMonth() + 1)}-${p(date.getDate())}`
}

/** One bar per day of the period (by month for a long "all"), vendors stacked. */
export function buildChart(report: Pick<UsageReport, 'daily' | 'since_day' | 'today'>): UsageChart {
  const totals = new Map<string, number>()
  for (const row of report.daily) totals.set(row.vendor, (totals.get(row.vendor) ?? 0) + row.calls)
  const vendors = [...totals.keys()].sort((a, b) => (totals.get(b) ?? 0) - (totals.get(a) ?? 0))
  const first = report.since_day ?? report.daily.map((r) => r.day).sort()[0] ?? report.today
  const start = parseDay(first)
  const end = parseDay(report.today)
  const span = Math.round((end.getTime() - start.getTime()) / 86_400_000) + 1
  const byMonth = report.since_day === null && span > MONTHLY_AFTER_DAYS
  const keyOf = (day: string): string => (byMonth ? day.slice(0, 7) : day)
  const buckets: ChartBucket[] = []
  const index = new Map<string, ChartBucket>()
  for (let d = new Date(start); d <= end; d.setDate(d.getDate() + 1)) {
    const key = keyOf(dayKey(d))
    if (index.has(key)) continue
    const bucket = { key, total: 0, values: vendors.map(() => 0) }
    index.set(key, bucket)
    buckets.push(bucket)
  }
  for (const row of report.daily) {
    const bucket = index.get(keyOf(row.day))
    if (!bucket) continue
    bucket.values[vendors.indexOf(row.vendor)] += row.calls
    bucket.total += row.calls
  }
  return { vendors, buckets, byMonth, max: Math.max(0, ...buckets.map((b) => b.total)) }
}

/** Which bars get a date under them: about a dozen labels, always the last. */
export function labelEvery(count: number): number {
  return Math.max(1, Math.ceil(count / 14))
}

export function bucketLabel(key: string, byMonth: boolean, locale: string): string {
  const [y, m, d] = key.split('-').map(Number)
  const date = new Date(y, (m || 1) - 1, d || 1)
  return new Intl.DateTimeFormat(locale, byMonth ? { year: 'numeric', month: 'numeric' } : { month: 'numeric', day: 'numeric' }).format(date)
}

/** 2,180 / 9.4M: short once a number passes a million. */
export function formatCount(value: number, locale: string): string {
  if (Math.abs(value) >= 1_000_000) {
    return new Intl.NumberFormat(locale, { notation: 'compact', maximumFractionDigits: 1 }).format(value)
  }
  return new Intl.NumberFormat(locale).format(value)
}

/** Always the locale's short form, so one column never mixes the two forms. */
export function formatCompact(value: number, locale: string): string {
  return new Intl.NumberFormat(locale, { notation: 'compact', maximumFractionDigits: 1 }).format(value)
}
