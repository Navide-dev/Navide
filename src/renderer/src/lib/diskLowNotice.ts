// The low disk space notice in the main window (plan windows_79d712,
// feat-disk): the backend's `resource.disk_low` event (disk_monitor.py), which
// it sends under the same repeat rule as the chat notice.
import { i18n } from '@navide/plugin-ui/foundation'
import { formatBytes } from './resourceLevel'

export const DISK_LOW_EVENT = 'resource.disk_low'
/** A told disk has room again: its notice turns into a short "back" one. */
export const DISK_RECOVERED_EVENT = 'resource.disk_recovered'
/** A told disk is no longer watched, or the alert was turned off: its notice goes. */
export const DISK_LOW_WITHDRAWN_EVENT = 'resource.disk_low_withdrawn'
/** Every disk notice's key starts with this. */
export const DISK_LOW_KEY_PREFIX = 'disk-low:'
/** Settings → General row the notice's button opens. */
export const DISK_LOW_SETTINGS_SECTION = 'limits-disk-free'

export interface DiskLowNotice {
  /** One toast per disk: a later notice replaces it in place. */
  key: string
  title: string
  message: string
  /** Names the toast to the error ledger: the chat already has disk_monitor's own notice. */
  report: { key: string }
}

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)

/** The toast for one event; null when the event is not one. */
export function diskLowNotice(raw: unknown): DiskLowNotice | null {
  if (!raw || typeof raw !== 'object') return null
  const r = raw as Record<string, unknown>
  const path = typeof r.path === 'string' ? r.path : ''
  const free = num(r.free_bytes)
  if (!path || free === null) return null
  const t = i18n.global.t
  let message = t('resource.disk-low-body', { path, free: formatBytes(free), total: formatBytes(num(r.total_bytes)) })
  const folders = (Array.isArray(r.folders) ? r.folders : [])
    .map((f) => (f && typeof f === 'object' ? (f as Record<string, unknown>) : null))
    .filter((f): f is Record<string, unknown> => !!f && typeof f.name === 'string' && num(f.grew) !== null)
    .map((f) => `• ${f.name as string} +${formatBytes(num(f.grew))}`)
  if (folders.length) message += '\n' + t('resource.disk-low-growth', { folders: folders.join('\n') })
  return { key: DISK_LOW_KEY_PREFIX + path, title: t('resource.disk-low-title'), message, report: { key: 'resource.disk-low-title' } }
}

/** The key of the notice ``raw`` (a recovered or withdrawn event) is about; null when it names no disk. */
export function diskLowKey(raw: unknown): string | null {
  const path = raw && typeof raw === 'object' ? (raw as Record<string, unknown>).path : null
  return typeof path === 'string' && path ? DISK_LOW_KEY_PREFIX + path : null
}

/** The notice that replaces a disk's low notice once it has room again; null when the event is not one. */
export function diskRecoveredNotice(raw: unknown): { key: string; title: string; message: string } | null {
  const key = diskLowKey(raw)
  const free = num((raw as Record<string, unknown> | null)?.free_bytes)
  if (!key || free === null) return null
  const t = i18n.global.t
  const path = key.slice(DISK_LOW_KEY_PREFIX.length)
  return { key, title: t('resource.disk-recovered-title'), message: t('resource.disk-recovered-body', { path, free: formatBytes(free) }) }
}
