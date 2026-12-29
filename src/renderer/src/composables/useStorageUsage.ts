// Storage usage + cleanup state, shared by the Resource Manager's Disk card
// and its Storage section. Asks the backend to scan the app data dir, the
// Electron caches, the per-agent CLI homes and the known workspaces, then
// lets the user delete the reclaimable parts.
//
// Nothing here runs on its own: the scan walks several large trees, so it is
// always a button — the caller decides when to ask.
//
// Two deletion paths exist and must not be mixed: items reported with
// `handledBy: 'backend'` go back over the WebSocket to `storage.cleanup`,
// while `handledBy: 'electron'` items can only be cleared by the main process
// (the Chromium cache is owned by the session, not the filesystem), so they
// are routed through the `window.agentTeam.storage` preload bridge. The panes'
// temporary folders (`'paneTemp'`) have a scan and a cleanup of their own, with
// their own state: both can take minutes, and nothing else waits for them.
import { computed, ref, type Ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { useBackend } from './useBackend'

export type StorageRisk = 'safe' | 'caution' | 'danger'
export type StorageGroupId = 'appData' | 'electron' | 'cliHomes' | 'workspaces'

export interface StorageItem {
  id: string
  bytes: number
  fileCount: number
  paths: string[]
  risk: StorageRisk
  cleanable: boolean
  handledBy: 'backend' | 'electron' | 'paneTemp'
  note: string | null
  /** Set where the item names itself (a pane) instead of by its id. */
  label?: string
}
export interface StorageGroup {
  id: StorageGroupId
  rootPath: string
  totalBytes: number
  items: StorageItem[]
}
export interface StorageReport {
  generatedAt: string
  staleDays: number
  totalBytes: number
  disk: { totalBytes: number; freeBytes: number }
  groups: StorageGroup[]
  errors: Array<{ path: string; message: string }>
}
export type PaneTempStatus = 'inUse' | 'uncommitted' | 'unpushed' | 'unknown' | 'closed'
/** The temporary folders of one pane, or what is left over ('other'). */
export interface PaneTempRow {
  id: string
  kind: 'pane' | 'other'
  name: string
  status: PaneTempStatus
  cleanable: boolean
  bytes: number
  fileCount: number
  folderCount: number
  lastUsedAt: number
  /** False while the size is only what was counted so far. */
  complete: boolean
  paths: string[]
}
export interface PaneTempProject {
  path: string
  name: string
  /** Its folder is not there: deleted, moved, or on a disk that is not connected. */
  missing: boolean
  bytes: number
  fileCount: number
  rows: PaneTempRow[]
}
export interface PaneTempReport {
  totalBytes: number
  /** Something did not fit this scan's time; the next one goes on with it. */
  pending: boolean
  projects: PaneTempProject[]
  unassigned: PaneTempRow | null
  /** This computer cannot tell what is in use, so nothing can be cleaned. */
  unsupported: boolean
}
export interface CleanupResult {
  itemId: string
  label?: string
  ok: boolean
  freedBytes: number
  removedCount: number
  error: string | null
}

// A full disk walk is far slower than the 10s default request timeout.
const SCAN_TIMEOUT_MS = 120_000
// Both above what the backend allows itself for one pass.
const PANE_TEMP_SCAN_TIMEOUT_MS = 300_000
const PANE_TEMP_CLEAN_TIMEOUT_MS = 900_000
export const STALE_DAY_OPTIONS = [7, 30, 90]

// The preload bridge takes booleans, not item ids, so the two Electron-owned
// items are recognised by their id.
const CHROMIUM_ID_RE = /chromium|chrome/i
const UPDATER_ID_RE = /updater/i

function isReport(v: unknown): v is StorageReport {
  const r = v as Partial<StorageReport> | null
  return (
    !!r &&
    Array.isArray(r.groups) &&
    !!r.disk &&
    typeof r.disk.totalBytes === 'number' &&
    typeof r.disk.freeBytes === 'number'
  )
}

function isPaneTempReport(v: unknown): v is PaneTempReport {
  const r = v as Partial<PaneTempReport> | null
  return !!r && typeof r.totalBytes === 'number' && Array.isArray(r.projects)
}

export function useStorageUsage(opts: {
  backend: ReturnType<typeof useBackend>
  /** Workspaces the app knows about — scanned for build artifacts / stale logs. */
  workspacePaths: Ref<string[] | undefined> | (() => string[] | undefined)
}) {
  const { t } = useI18n()
  const workspacePaths = (): string[] =>
    (typeof opts.workspacePaths === 'function' ? opts.workspacePaths() : opts.workspacePaths.value) ?? []

  const report = ref<StorageReport | null>(null)
  // Asked for apart from the report: it can take much longer, and the groups
  // above must not wait for it.
  const paneTemp = ref<PaneTempReport | null>(null)
  const paneTempScanning = ref(false)
  const paneTempError = ref('')
  const paneTempCleaning = ref(false)
  const paneTempCleanupError = ref('')
  const paneTempFreed = ref<number | null>(null)
  const paneTempFailures = ref<CleanupResult[]>([])
  const paneTempBusy = computed(() => paneTempScanning.value || paneTempCleaning.value)
  // A cleanup of the panes does not rescan the other groups, which is where the
  // disk's free space comes from: it is out of date until the next scan().
  const paneTempCleanups = ref(0)
  const diskReadAt = ref(0)
  const diskOutdated = computed(() => diskReadAt.value !== paneTempCleanups.value)
  const scanning = ref(false)
  const scanError = ref('')
  const staleDays = ref(30)
  const selected = ref<string[]>([])
  const expanded = ref<string[]>([])
  const cleaning = ref(false)
  const cleanupError = ref('')
  // Non-fatal problem from the Electron pass (e.g. the updater cache was skipped
  // because an update is downloading) — bytes may still have been freed.
  const cleanupWarning = ref('')
  const cleanupFreed = ref<number | null>(null)
  const cleanupFailures = ref<CleanupResult[]>([])
  const pendingConfirm = ref<StorageItem[] | null>(null)
  const homeDir = ref('')
  /** Scan and cleanup both need the backend; the buttons read this. */
  const connected = computed(() => opts.backend.status.value === 'connected')

  // 'caution' keeps them out of the one-click sweep of safe items.
  const paneTempItems = computed<StorageItem[]>(() =>
    (paneTemp.value?.projects ?? []).flatMap((p) => p.rows.filter((r) => r.cleanable).map((r) => ({
      id: r.id,
      label: t('resource.storage.pane-temp.in-project', {
        name: r.name || t('resource.storage.pane-temp.unnamed'),
        project: p.name,
      }),
      bytes: r.bytes,
      fileCount: r.fileCount,
      paths: r.paths,
      risk: 'caution',
      cleanable: true,
      handledBy: 'paneTemp',
      note: null,
    })))
  )
  const allItems = computed<StorageItem[]>(() => [
    ...(report.value?.groups ?? []).flatMap((g) => g.items),
    ...paneTempItems.value,
  ])
  const totalBytes = computed(() => (report.value?.totalBytes ?? 0) + (paneTemp.value?.totalBytes ?? 0))

  const safeCleanableItems = computed(() =>
    allItems.value.filter((i) => i.cleanable && i.risk === 'safe')
  )
  const safeCleanableBytes = computed(() =>
    safeCleanableItems.value.reduce((sum, i) => sum + i.bytes, 0)
  )
  // Checked panes sit out while their folders are being scanned or cleaned.
  const selectedItems = computed(() =>
    allItems.value.filter(
      (i) => selected.value.includes(i.id) && !(i.handledBy === 'paneTemp' && paneTempBusy.value)
    )
  )
  // "Clean selected" is the deliberate path for anything beyond the safe set —
  // it only lights up once a non-safe item is checked.
  const canCleanSelected = computed(() => selectedItems.value.some((i) => i.risk !== 'safe'))

  const confirmBytes = computed(() =>
    (pendingConfirm.value ?? []).reduce((sum, i) => sum + i.bytes, 0)
  )
  const confirmHasDanger = computed(() =>
    (pendingConfirm.value ?? []).some((i) => i.risk === 'danger')
  )

  function collapseHome(p: string): string {
    const h = homeDir.value.replace(/\/+$/, '')
    if (!h) return p
    return p === h || p.startsWith(`${h}/`) ? `~${p.slice(h.length)}` : p
  }

  function isExpanded(id: string): boolean {
    return expanded.value.includes(id)
  }
  function toggleExpanded(id: string): void {
    expanded.value = isExpanded(id)
      ? expanded.value.filter((x) => x !== id)
      : [...expanded.value, id]
  }

  function isSelected(id: string): boolean {
    return selected.value.includes(id)
  }
  function toggleSelected(id: string): void {
    selected.value = isSelected(id) ? selected.value.filter((x) => x !== id) : [...selected.value, id]
  }

  /** Check every one of `ids`, or uncheck them when all of them are. */
  function toggleAll(ids: string[]): void {
    const others = selected.value.filter((id) => !ids.includes(id))
    selected.value = ids.every(isSelected) ? others : [...others, ...ids]
  }
  /** Drop selections for items the scans no longer report. */
  function pruneSelected(): void {
    const live = new Set(allItems.value.map((i) => i.id))
    selected.value = selected.value.filter((id) => live.has(id))
  }

  let homeDirLoaded = false
  async function loadHomeDir(): Promise<void> {
    if (homeDirLoaded) return
    homeDirLoaded = true
    try {
      homeDir.value = (await window.agentTeam?.getHomeDir?.()) || ''
    } catch {
      /* '~' collapsing is cosmetic — fall back to absolute paths */
    }
  }

  let paneTempRun = 0
  /** One at a time, except that a cleanup always gets its own: what an earlier
   *  scan still brings back was read before the folders went. */
  async function scanPaneTemp({ afterCleanup = false } = {}): Promise<void> {
    if (paneTempBusy.value && !afterCleanup) return
    const run = ++paneTempRun
    paneTempScanning.value = true
    paneTempError.value = ''
    try {
      const resp = await opts.backend.send<PaneTempReport>(
        'storage.paneTemp',
        { workspacePaths: workspacePaths() },
        PANE_TEMP_SCAN_TIMEOUT_MS
      )
      if (run !== paneTempRun) return
      if (resp.ok && isPaneTempReport(resp.payload)) {
        paneTemp.value = resp.payload
        pruneSelected()
      } else {
        paneTempError.value = resp.error?.message ?? 'pane temp scan failed'
      }
    } catch (err) {
      if (run === paneTempRun) paneTempError.value = err instanceof Error ? err.message : String(err)
    } finally {
      if (run === paneTempRun) paneTempScanning.value = false
    }
  }

  /** `withPaneTemp: false` leaves the panes' temporary folders as last reported. */
  async function scan({ withPaneTemp = true } = {}): Promise<void> {
    if (scanning.value) return
    // Not queued for a backend that is away: the request would sit in the
    // client's queue reading "Scanning…" until the 120s timeout said otherwise.
    if (!connected.value) {
      scanError.value = t('resource.storage.not-connected')
      return
    }
    scanning.value = true
    scanError.value = ''
    const readAt = paneTempCleanups.value
    try {
      await loadHomeDir()
      const resp = await opts.backend.send<StorageReport>(
        'storage.usage',
        { workspacePaths: workspacePaths(), staleDays: staleDays.value },
        SCAN_TIMEOUT_MS
      )
      if (!resp.ok || !isReport(resp.payload)) {
        scanError.value = resp.error?.message ?? 'storage scan failed'
        return
      }
      report.value = resp.payload
      diskReadAt.value = readAt
      pruneSelected()
      if (withPaneTemp) void scanPaneTemp()
    } catch (err) {
      scanError.value = err instanceof Error ? err.message : String(err)
    } finally {
      scanning.value = false
    }
  }

  function setStaleDays(raw: string | number): void {
    const n = Number(raw)
    if (!Number.isFinite(n)) return
    staleDays.value = n
    void scan({ withPaneTemp: false })
  }

  function requestCleanSafe(): void {
    if (!safeCleanableItems.value.length) return
    pendingConfirm.value = safeCleanableItems.value
  }
  function requestCleanSelected(): void {
    if (!canCleanSelected.value) return
    pendingConfirm.value = selectedItems.value.filter((i) => i.cleanable)
  }
  function cancelConfirm(): void {
    pendingConfirm.value = null
  }

  /** Electron-side clearing is partial-success capable: a non-ok result still
   *  reports the bytes the passes that did run freed, so `freed` and `error` are
   *  independent. The bridge itself may be absent on an older main process. */
  async function clearElectronCaches(items: StorageItem[]): Promise<{
    freed: number
    error: string
  }> {
    const bridge = window.agentTeam?.storage?.clearElectronCaches
    if (typeof bridge !== 'function') return { freed: 0, error: t('resource.storage.bridge-missing') }
    const chromium = items.some((i) => CHROMIUM_ID_RE.test(i.id))
    const updater = items.some((i) => UPDATER_ID_RE.test(i.id))
    try {
      const res = await bridge({ chromium, updater })
      return { freed: res?.freedBytes ?? 0, error: res?.ok ? '' : (res?.error ?? '') }
    } catch (err) {
      return { freed: 0, error: err instanceof Error ? err.message : String(err) }
    }
  }

  async function cleanPaneTemp(items: StorageItem[]): Promise<void> {
    // Never queued for a backend that is away: the folders would go whenever it
    // came back, long after the user thought nothing had happened.
    const sent = connected.value
    try {
      if (!sent) throw new Error(t('resource.storage.not-connected'))
      const resp = await opts.backend.send<{ totalFreedBytes: number; results: CleanupResult[] }>(
        'storage.paneTempCleanup',
        { itemIds: items.map((i) => i.id), workspacePaths: workspacePaths() },
        PANE_TEMP_CLEAN_TIMEOUT_MS
      )
      if (!resp.ok || !resp.payload) throw new Error(resp.error?.message ?? 'pane temp cleanup failed')
      paneTempFreed.value = resp.payload.totalFreedBytes
      paneTempFailures.value = resp.payload.results.filter((r) => !r.ok).map((r) => ({
        ...r,
        label: items.find((i) => i.id === r.itemId)?.label,
        error: t(`resource.storage.pane-temp.not-cleaned.${r.error ?? 'failed'}`),
      }))
    } catch (err) {
      paneTempCleanupError.value = t('resource.storage.backend-failed', {
        message: err instanceof Error ? err.message : String(err),
      })
    } finally {
      // Only what was sent: the user may have checked other items meanwhile.
      selected.value = selected.value.filter((id) => !items.some((i) => i.id === id))
      paneTempCleaning.value = false
      if (sent) {
        // Also after a failure, which may have deleted a part.
        paneTempCleanups.value += 1
        await scanPaneTemp({ afterCleanup: true })
      }
    }
  }

  async function confirmCleanup(): Promise<void> {
    const confirmed = pendingConfirm.value ?? []
    pendingConfirm.value = null
    const paneItems = confirmed.filter((i) => i.handledBy === 'paneTemp')
    if (paneItems.length) {
      paneTempCleaning.value = true
      paneTempCleanupError.value = ''
      paneTempFreed.value = null
      paneTempFailures.value = []
    }
    const items = confirmed.filter((i) => i.handledBy !== 'paneTemp')
    if (!items.length) {
      if (paneItems.length) await cleanPaneTemp(paneItems)
      return
    }
    cleaning.value = true
    cleanupError.value = ''
    cleanupWarning.value = ''
    cleanupFreed.value = null
    cleanupFailures.value = []
    let freed = 0
    const failures: CleanupResult[] = []
    try {
      const backendIds = items.filter((i) => i.handledBy === 'backend').map((i) => i.id)
      if (backendIds.length) {
        // Scoped try: backend.send REJECTS on timeout, and a dead backend must
        // not cancel the Electron pass — the two are independent.
        try {
          const resp = await opts.backend.send<{
            totalFreedBytes: number
            results: CleanupResult[]
          }>(
            'storage.cleanup',
            {
              itemIds: backendIds,
              workspacePaths: workspacePaths(),
              staleDays: staleDays.value,
            },
            SCAN_TIMEOUT_MS
          )
          if (!resp.ok || !resp.payload) {
            cleanupError.value = t('resource.storage.backend-failed', {
              message: resp.error?.message ?? 'storage cleanup failed',
            })
          } else {
            freed += resp.payload.totalFreedBytes
            failures.push(...resp.payload.results.filter((r) => !r.ok))
          }
        } catch (err) {
          cleanupError.value = t('resource.storage.backend-failed', {
            message: err instanceof Error ? err.message : String(err),
          })
        }
      }
      // Only now: the cleanup above may delete the conversation histories which
      // the check of a pane reads.
      if (paneItems.length) void cleanPaneTemp(paneItems)
      const electronItems = items.filter((i) => i.handledBy === 'electron')
      if (electronItems.length) {
        const res = await clearElectronCaches(electronItems)
        // Always counted: a non-ok result can still have freed real bytes.
        freed += res.freed
        if (res.error) cleanupWarning.value = res.error
      }
      cleanupFreed.value = freed
      cleanupFailures.value = failures
      selected.value = selected.value.filter((id) => paneTempItems.value.some((i) => i.id === id))
    } catch (err) {
      cleanupError.value = err instanceof Error ? err.message : String(err)
    } finally {
      cleaning.value = false
      await scan({ withPaneTemp: false })
    }
  }

  return {
    connected,
    report,
    paneTemp,
    paneTempScanning,
    paneTempError,
    paneTempCleaning,
    paneTempBusy,
    paneTempCleanupError,
    paneTempFreed,
    paneTempFailures,
    diskOutdated,
    totalBytes,
    scanning,
    scanError,
    staleDays,
    selected,
    cleaning,
    cleanupError,
    cleanupWarning,
    cleanupFreed,
    cleanupFailures,
    pendingConfirm,
    allItems,
    safeCleanableItems,
    safeCleanableBytes,
    selectedItems,
    canCleanSelected,
    confirmBytes,
    confirmHasDanger,
    collapseHome,
    isExpanded,
    toggleExpanded,
    isSelected,
    toggleSelected,
    toggleAll,
    scan,
    setStaleDays,
    requestCleanSafe,
    requestCleanSelected,
    cancelConfirm,
    confirmCleanup,
  }
}
