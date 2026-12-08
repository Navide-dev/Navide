import { readUpdaterSettings, writeUpdaterSettings } from '../updater-settings'
import { updateSwitchRecord, readSwitchRecord } from './switch-record'

/**
 * Keep an older App from updating itself straight back. Every version since
 * 0.1.51 reads `autoDownload` from userData/updater-settings.json, so turning
 * it off there before the switch leaves the older App notifying about updates
 * without fetching them. The user's own value is kept in the switch record,
 * not in that file: older versions drop fields they do not know when they
 * save it. Versions before 0.1.51 never download on their own.
 */

export function holdAutoDownload(options: {
  settingsFile: string
  recordPath: string
  targetVersion: string
  now: Date
}): void {
  const current = readUpdaterSettings(options.settingsFile)
  updateSwitchRecord(options.recordPath, (record) => ({
    ...record,
    autoDownloadHold: {
      // A second switch must not record the held `false` as the user's choice.
      original: record.autoDownloadHold?.original ?? current.autoDownload,
      targetVersion: options.targetVersion,
      at: options.now.toISOString(),
    },
  }))
  writeUpdaterSettings(options.settingsFile, { autoDownload: false })
}

/**
 * On start: once a version other than the chosen one is running, the user has
 * moved on, so their own setting comes back. Returns whether it was restored.
 */
export function restoreAutoDownloadIfReturned(options: {
  settingsFile: string
  recordPath: string
  currentVersion: string
}): boolean {
  const hold = readSwitchRecord(options.recordPath).autoDownloadHold
  if (!hold || hold.targetVersion === options.currentVersion) return false
  writeUpdaterSettings(options.settingsFile, { autoDownload: hold.original })
  updateSwitchRecord(options.recordPath, (record) => {
    const next = { ...record }
    delete next.autoDownloadHold
    return next
  })
  return true
}
