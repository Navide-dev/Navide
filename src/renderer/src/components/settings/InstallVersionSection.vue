<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import type {
  CatalogAsset,
  CatalogListResult,
  CatalogPlatform,
  CatalogRelease,
  DataReattachState,
  SwitchFailureRecord,
  ImpactCode,
  VersionInstallFailure,
  VersionInstallProgress,
  VersionsBridge,
} from '../../../../shared/releaseCatalog'
import SettingsSection from './SettingsSection.vue'
import SettingsCard from './SettingsCard.vue'
import SettingsNotice from './SettingsNotice.vue'
import PathText from './PathText.vue'

/**
 * Settings → Updates → Install another version. Lists every published version
 * with its compatibility grade; green and yellow run on the current data, red
 * runs on separate data and needs an explicit "I understand". Every install
 * backs the data up first, and a failure leaves the running version as it was.
 */
const props = defineProps<{
  /** Injected by tests; the App uses the preload bridge. */
  bridge?: VersionsBridge
}>()

const RECENT_COUNT = 10
/** Phases during which nothing else may be started; the first three can be cancelled. */
const CANCELLABLE = new Set(['backing-up', 'downloading', 'verifying'])
const RUNNING = new Set([...CANCELLABLE, 'separating-data', 'installing', 'restarting'])

const { t } = useI18n()

const api: VersionsBridge | undefined = props.bridge ?? window.agentTeam?.versions

const listing = ref<CatalogListResult | null>(null)
const loading = ref(false)
const showAll = ref(false)
const pending = ref<CatalogRelease | null>(null)
const acknowledged = ref(false)
const progress = ref<VersionInstallProgress | null>(null)
const failure = ref<VersionInstallFailure | null>(null)
/** With 'project-database-busy': the project that blocked the backup. */
const blockedWorkspace = ref<string | undefined>(undefined)
/** Projects left out of the backup because their data is only in the cloud, by name. */
const skippedCloud = computed(() => {
  const phase = progress.value?.phase
  if (!phase || phase === 'failed' || phase === 'cancelled') return ''
  const names = (progress.value?.skippedProjects ?? []).map((p) => p.split(/[\\/]/).filter(Boolean).pop() ?? p)
  return names.join(', ')
})
/** The last install started here, with the projects the user chose to switch without. */
const attempt = ref<{ release: CatalogRelease; skipProjects: string[] } | null>(null)
const revealed = ref<{ release: CatalogRelease; asset: CatalogAsset; path: string } | null>(null)
const reattach = ref<DataReattachState | null>(null)
const lastFailure = ref<SwitchFailureRecord | null>(null)
/** Pressed here; main's reattachPending covers presses in other windows. */
const reattachStarted = ref(false)
const reattachKeptPath = ref<string | undefined>(undefined)
const cancelling = ref(false)
const reattachError = ref(false)
const backupError = ref(false)

const releases = computed(() => listing.value?.catalog?.releases ?? [])
const shown = computed(() => (showAll.value ? releases.value : releases.value.slice(0, RECENT_COUNT)))
const platform = computed<CatalogPlatform | null>(() => listing.value?.platform ?? null)
const busy = computed(() => !!progress.value && RUNNING.has(progress.value.phase))
const reattachPending = computed(() => reattachStarted.value || reattach.value?.reattachPending === true)

function assetOf(release: CatalogRelease): CatalogAsset | undefined {
  return platform.value ? release.assets[platform.value] : undefined
}

/** Installed by hand: the row's own installer, or this machine (a .deb install, say). */
function isManual(release: CatalogRelease): boolean {
  return listing.value?.installShape?.mode === 'manual' || assetOf(release)?.install === 'manual'
}

/** The steps for a downloaded installer follow its file type. */
function installerKind(fileName: string): 'dmg' | 'zip' | 'deb' | 'appimage' | 'exe' {
  const lower = fileName.toLowerCase()
  if (lower.endsWith('.dmg')) return 'dmg'
  if (lower.endsWith('.deb')) return 'deb'
  if (lower.endsWith('.appimage')) return 'appimage'
  if (lower.endsWith('.exe')) return 'exe'
  return 'zip'
}

function isCurrent(release: CatalogRelease): boolean {
  return release.version === listing.value?.currentVersion
}

/** The impacts the confirm dialog lists; separate data and manual install have their own lines. */
function listedImpacts(release: CatalogRelease): ImpactCode[] {
  return release.impacts.filter((code) => code === 'relogin-claude' || code === 'finished-schedules-may-rerun')
}

function summary(release: CatalogRelease): string {
  if (!assetOf(release)) return t('updater.versions.not-on-platform')
  if (release.grade === 'green') return t('updater.versions.grade.green')
  if (release.grade === 'yellow') {
    const first = listedImpacts(release)[0]
    return first ? t(`updater.versions.impact.${first}`) : t('updater.versions.grade.yellow')
  }
  return isManual(release) ? t('updater.versions.grade.red-manual') : t('updater.versions.grade.red')
}

/** One sentence for each failure; two of them name what to do first. */
function failureText(code: VersionInstallFailure, workspace?: string): string {
  if (code === 'update-pending') return t('updater.versions.failure.update-pending', { setting: t('updater.auto-install') })
  if (code === 'project-database-busy') {
    const project = workspace?.split(/[\\/]/).filter(Boolean).pop() ?? ''
    return t('updater.versions.failure.project-database-busy', { project })
  }
  return t(`updater.versions.failure.${code}`)
}

/**
 * The last switch that did not finish: whether it was a reattach, and whether
 * data is still aside. One sentence per line, so no language has to join two.
 */
function lastFailureLines(record: SwitchFailureRecord): string[] {
  if (record.kind === 'reattach') return [t('updater.versions.last-failure-reattach')]
  if (record.dataAside) return [t('updater.versions.last-failure-aside', { version: record.version })]
  return [t('updater.versions.last-failure', { version: record.version }), failureText(record.failure)]
}

/** A red one-click version already says to sign in again; don't list it twice. */
function dialogImpacts(release: CatalogRelease): ImpactCode[] {
  const codes = listedImpacts(release)
  return release.grade === 'red' && !isManual(release) ? codes.filter((code) => code !== 'relogin-claude') : codes
}

function publishedOn(release: CatalogRelease): string {
  return release.publishedAt.slice(0, 10)
}

async function load(refresh = false): Promise<void> {
  loading.value = true
  try {
    if (!api) throw new Error('no versions bridge')
    listing.value = await api.list(refresh ? { refresh } : undefined)
  } catch {
    listing.value = { ok: false, currentVersion: '', platform: null, error: 'network' }
  } finally {
    loading.value = false
  }
}

function ask(release: CatalogRelease): void {
  pending.value = release
  acknowledged.value = false
}

function cancelAsk(): void {
  pending.value = null
}

async function confirmInstall(): Promise<void> {
  const release = pending.value
  if (!release || !api) return
  if (release.grade === 'red' && !acknowledged.value) return
  pending.value = null
  await runInstall(release, [])
}

/** The failed version, when its backup was blocked by a project the user can skip. */
const skippable = computed<CatalogRelease | null>(() => {
  const version = progress.value?.phase === 'failed' ? progress.value.version : null
  if (failure.value !== 'project-database-busy' || !blockedWorkspace.value || !version) return null
  const release = releases.value.find((r) => r.version === version) ?? null
  // A red version needs "I understand" ticked here first.
  if (release?.grade === 'red' && attempt.value?.release.version !== version) return null
  return release
})

/** Tries the install again without the project that blocked its backup. */
async function skipBlockedProject(): Promise<void> {
  const release = skippable.value
  const project = blockedWorkspace.value
  if (!release || !project) return
  const earlier = attempt.value?.release.version === release.version ? attempt.value.skipProjects : []
  await runInstall(release, [...earlier, project])
}

async function runInstall(release: CatalogRelease, skipProjects: string[]): Promise<void> {
  if (!api) return
  attempt.value = { release, skipProjects }
  failure.value = null
  blockedWorkspace.value = undefined
  revealed.value = null
  cancelling.value = false
  progress.value = { version: release.version, phase: 'backing-up' }
  try {
    const result = await api.install({
      version: release.version,
      ...(release.grade === 'red' ? { acknowledgedRisk: true } : {}),
      ...(skipProjects.length > 0 ? { skipProjects } : {}),
    })
    if (!result.ok && !result.failure) {
      // Cancelled: main stopped and says so with no failure.
      progress.value = { version: release.version, phase: 'cancelled' }
    } else if (!result.ok) {
      failure.value = result.failure ?? 'install-failed'
      blockedWorkspace.value = result.blockedWorkspace ?? blockedWorkspace.value
      progress.value = { version: release.version, phase: 'failed', failure: failure.value }
    } else if (result.revealedPath) {
      const asset = assetOf(release)
      if (asset) revealed.value = { release, asset, path: result.revealedPath }
    }
  } catch {
    failure.value = 'install-failed'
    progress.value = { version: release.version, phase: 'failed', failure: failure.value }
  } finally {
    cancelling.value = false
  }
}

function onProgress(next: VersionInstallProgress): void {
  progress.value = next
  if (!RUNNING.has(next.phase)) cancelling.value = false
  if (next.phase === 'failed') {
    failure.value = next.failure ?? 'install-failed'
    blockedWorkspace.value = next.blockedWorkspace
  }
}

/** "Cancelled" shows once main has stopped (its progress event or the install result), not on the click. */
async function cancelInstall(): Promise<void> {
  cancelling.value = true
  const result = (await api?.cancelInstall().catch(() => null)) ?? { ok: false }
  if (!result.ok) cancelling.value = false
}

async function openBackupFolder(): Promise<void> {
  backupError.value = false
  const result = (await api?.openBackupFolder().catch(() => null)) ?? { ok: false }
  backupError.value = !result.ok
}

/** Navide quits right after; the buttons stay off until then. */
async function reattachData(): Promise<void> {
  if (reattachPending.value) return
  reattachError.value = false
  reattachStarted.value = true
  const result = (await api?.reattachData().catch(() => null)) ?? { ok: false, keptSeparatePath: undefined }
  if (result.ok) {
    reattachKeptPath.value = result.keptSeparatePath
  } else if ('error' in result && result.error === 'busy') {
    // Another window already started it: Navide is about to quit, buttons stay off.
  } else {
    reattachStarted.value = false
    reattachError.value = true
  }
}

function progressText(p: VersionInstallProgress): string {
  if (cancelling.value) return t('updater.versions.phase.cancelling')
  if (p.phase === 'downloading') return t('updater.versions.phase.downloading', { version: p.version, percent: p.percent ?? 0 })
  return t(`updater.versions.phase.${p.phase}`, { version: p.version })
}

function onReattachState(next: DataReattachState): void {
  reattach.value = next
  lastFailure.value = next.lastSwitchFailure ?? null
}

let stopProgress: (() => void) | undefined
let stopReattach: (() => void) | undefined
onMounted(async () => {
  void load()
  if (!api) return
  stopProgress = api.onInstallProgress(onProgress)
  stopReattach = api.onReattachStateChanged(onReattachState)
  reattach.value = await api.getReattachState().catch(() => null)
  lastFailure.value = reattach.value?.lastSwitchFailure ?? null
})
onUnmounted(() => {
  stopProgress?.()
  stopReattach?.()
})
</script>

<template>
  <SettingsSection :label="t('updater.versions.title')" data-settings-section="updates-versions" data-testid="install-version">
    <SettingsNotice v-if="lastFailure" tone="warning" data-testid="iv-last-failure">
      <p v-for="line in lastFailureLines(lastFailure)" :key="line">{{ line }}</p>
    </SettingsNotice>
    <SettingsNotice v-if="reattach?.available" tone="info" data-testid="iv-reattach">
      <p>{{ t('updater.versions.reattach.prompt', { version: reattach.separatedVersion ?? '' }) }}</p>
      <p data-testid="iv-reattach-restart">{{ t('updater.versions.reattach.restarting') }}</p>
      <p v-if="reattachKeptPath">{{ t('updater.versions.reattach.kept') }} <PathText :path="reattachKeptPath" /></p>
      <p v-if="reattachError" class="iv-err" role="alert">{{ t('updater.versions.reattach.failed') }}</p>
      <template #action>
        <button type="button" class="nv-btn nv-btn--sm" :disabled="reattachPending" data-testid="iv-reattach-later" @click="reattach = null">{{ t('updater.versions.reattach.later') }}</button>
        <button type="button" class="nv-btn nv-btn--sm nv-btn--primary" :disabled="reattachPending" data-testid="iv-reattach-ok" @click="reattachData">{{ t('updater.versions.reattach.ok') }}</button>
      </template>
    </SettingsNotice>

    <SettingsCard>
      <div class="s-fullrow">
        <!-- Install progress and its outcome. -->
        <div v-if="progress" class="iv-status iv-inset" data-testid="iv-status" aria-live="polite">
          <p v-if="skippedCloud" class="iv-hint" data-testid="iv-skipped-cloud">{{ t('updater.versions.skipped-cloud', { projects: skippedCloud }) }}</p>
          <template v-if="progress.phase === 'failed'">
            <p class="iv-err" role="alert" data-testid="iv-failure">{{ failureText(failure ?? 'install-failed', blockedWorkspace) }}</p>
            <p class="iv-hint">{{ t('updater.versions.still-usable') }}</p>
            <button
              v-if="skippable"
              type="button"
              class="nv-btn nv-btn--sm iv-skip-project"
              data-testid="iv-skip-project"
              @click="skipBlockedProject"
            >{{ t('updater.versions.skip-project') }}</button>
          </template>
          <template v-else-if="progress.phase === 'cancelled'">
            <p class="iv-hint">{{ t('updater.versions.phase.cancelled') }}</p>
          </template>
          <template v-else-if="progress.phase === 'revealed'">
            <p class="summary-ok">{{ t('updater.versions.phase.revealed', { version: progress.version }) }}</p>
          </template>
          <div v-else class="iv-running">
            <p class="iv-hint">{{ progressText(progress) }}</p>
            <progress
              v-if="progress.phase === 'downloading'"
              class="iv-bar"
              max="100"
              :value="progress.percent ?? 0"
              :aria-label="t('updater.versions.title')"
            ></progress>
            <button
              v-if="CANCELLABLE.has(progress.phase)"
              type="button"
              class="nv-btn nv-btn--sm"
              :disabled="cancelling"
              data-testid="iv-cancel"
              @click="cancelInstall"
            >{{ t('updater.versions.cancel') }}</button>
          </div>
        </div>

        <!-- Steps for a version that cannot be installed in one click. -->
        <div v-if="revealed" class="iv-steps" data-testid="iv-manual-steps">
          <p class="iv-steps-title">{{ t('updater.versions.manual.title', { version: revealed.release.version }) }}</p>
          <p class="iv-hint">{{ t('updater.versions.manual.saved') }} <PathText :path="revealed.path" /></p>
          <ol :data-kind="installerKind(revealed.asset.fileName)">
            <li>{{ t('updater.versions.manual.quit') }}</li>
            <template v-if="installerKind(revealed.asset.fileName) === 'deb'">
              <li>{{ t('updater.versions.manual.deb-run') }} <code class="iv-code">sudo apt install ./{{ revealed.asset.fileName }}</code></li>
              <li>{{ t('updater.versions.manual.reopen') }}</li>
            </template>
            <template v-else-if="installerKind(revealed.asset.fileName) === 'appimage'">
              <li>{{ t('updater.versions.manual.deb-run') }} <code class="iv-code">chmod +x ./{{ revealed.asset.fileName }} &amp;&amp; ./{{ revealed.asset.fileName }}</code></li>
            </template>
            <li v-else-if="installerKind(revealed.asset.fileName) === 'exe'">{{ t('updater.versions.manual.exe') }}</li>
            <template v-else>
              <li>{{ installerKind(revealed.asset.fileName) === 'dmg' ? t('updater.versions.manual.dmg') : t('updater.versions.manual.mac-replace') }}</li>
              <li>{{ t('updater.versions.manual.mac-open') }}</li>
            </template>
          </ol>
        </div>

        <p v-if="loading && !listing" class="iv-hint iv-inset">{{ t('updater.versions.loading') }}</p>
        <div v-else-if="listing && !listing.catalog" class="iv-row-g iv-inset">
          <p class="iv-err" data-testid="iv-list-error">{{ t('updater.versions.list-failed') }}</p>
          <button type="button" class="nv-btn nv-btn--sm" data-testid="iv-retry" @click="load(true)">{{ t('updater.versions.retry') }}</button>
        </div>
        <template v-else-if="listing?.catalog">
          <p v-if="listing.source === 'cache'" class="iv-hint iv-inset" data-testid="iv-cached">{{ t('updater.versions.cached') }}</p>
          <table class="iv-table" data-testid="iv-table">
            <thead>
              <tr>
                <th scope="col">{{ t('updater.versions.col.version') }}</th>
                <th scope="col">{{ t('updater.versions.col.date') }}</th>
                <th scope="col">{{ t('updater.versions.col.compat') }}</th>
                <th scope="col"><span class="iv-sr">{{ t('updater.versions.col.action') }}</span></th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="release in shown"
                :key="release.version"
                :class="['iv-tr', `iv-${assetOf(release) ? release.grade : 'none'}`]"
                :data-testid="`iv-row-${release.version}`"
              >
                <td class="iv-ver">
                  {{ release.version }}
                  <span v-if="isCurrent(release)" class="iv-tag">{{ t('updater.versions.current') }}</span>
                  <span v-else-if="release.prerelease" class="iv-tag">{{ t('updater.versions.preview') }}</span>
                </td>
                <td class="iv-date">{{ publishedOn(release) }}</td>
                <td>
                  <div class="iv-compat">
                    <span class="iv-mark" aria-hidden="true"></span>
                    <span v-truncate class="iv-summary">{{ summary(release) }}</span>
                  </div>
                </td>
                <td class="iv-action">
                  <button
                    v-if="!isCurrent(release) && assetOf(release)"
                    type="button"
                    class="nv-btn nv-btn--sm"
                    :disabled="busy"
                    :data-testid="`iv-install-${release.version}`"
                    @click="ask(release)"
                  >{{ isManual(release) ? t('updater.versions.download') : t('updater.versions.install') }}</button>
                </td>
              </tr>
            </tbody>
          </table>
          <button
            v-if="releases.length > RECENT_COUNT"
            type="button"
            class="nv-btn nv-btn--ghost nv-btn--sm iv-more"
            data-testid="iv-show-all"
            @click="showAll = !showAll"
          >{{ showAll ? t('updater.versions.show-recent', { count: RECENT_COUNT }) : t('updater.versions.show-all', { count: releases.length }) }}</button>
        </template>
      </div>
      <div class="s-fullrow iv-foot iv-inset">
        <div>
          <p class="iv-hint">{{ t('updater.versions.backup-note') }}</p>
          <p v-if="listing?.backupInSyncedFolder" class="iv-hint iv-warn" data-testid="iv-synced">{{ t('updater.versions.backup-synced') }}</p>
        </div>
        <button type="button" class="nv-btn nv-btn--sm" data-testid="iv-open-backups" @click="openBackupFolder">{{ t('updater.versions.open-backups') }}</button>
      </div>
      <p v-if="backupError" class="s-fullrow iv-err iv-inset" role="alert">{{ t('updater.versions.open-backups-failed') }}</p>
    </SettingsCard>

    <div v-if="pending" class="iv-backdrop" @click.self="cancelAsk">
      <div
        class="iv-dialog"
        :role="pending.grade === 'red' ? 'alertdialog' : 'dialog'"
        aria-modal="true"
        :aria-labelledby="'iv-dialog-title'"
        data-testid="iv-dialog"
        :data-grade="pending.grade"
      >
        <h3 id="iv-dialog-title" class="iv-dialog-title">
          <template v-if="pending.grade === 'red'">{{ t('updater.versions.dialog.red-title', { version: pending.version }) }}</template>
          <template v-else-if="isManual(pending)">{{ t('updater.versions.dialog.download-title', { version: pending.version }) }}</template>
          <template v-else>{{ t('updater.versions.dialog.title', { version: pending.version }) }}</template>
        </h3>
        <!-- A version installed by hand does not run on separate data: it opens the
             current data as it is, so the dialog says so and points at the backup. -->
        <ul v-if="isManual(pending)" class="iv-dialog-list" data-testid="iv-dialog-manual">
          <li>{{ t('updater.versions.dialog.manual-backup') }}</li>
          <li>{{ t('updater.versions.dialog.manual-current-data') }}</li>
          <li v-if="pending.grade === 'red'" data-testid="iv-dialog-manual-red">{{ t('updater.versions.dialog.manual-red') }}</li>
          <li v-for="code in listedImpacts(pending)" :key="code" data-testid="iv-dialog-impact">{{ t(`updater.versions.dialog.impact.${code}`) }}</li>
        </ul>
        <ul v-else class="iv-dialog-list">
          <template v-if="pending.grade === 'red'">
            <!-- What stays safe comes first: the current data is kept, and comes back in one click. -->
            <li class="iv-dialog-key" data-testid="iv-dialog-kept">{{ t('updater.versions.dialog.red-kept') }}</li>
            <li class="iv-dialog-key" data-testid="iv-dialog-reattach">{{ t('updater.versions.dialog.red-reattach', { version: pending.version }) }}</li>
            <li>{{ t('updater.versions.dialog.red-blank', { version: pending.version }) }}</li>
            <li data-testid="iv-dialog-relogin">{{ t('updater.versions.dialog.red-relogin') }}</li>
          </template>
          <li v-else>{{ t('updater.versions.dialog.backup') }}</li>
          <li v-for="code in dialogImpacts(pending)" :key="code" data-testid="iv-dialog-impact">{{ t(`updater.versions.dialog.impact.${code}`) }}</li>
          <li data-testid="iv-dialog-restart">{{ t('updater.versions.dialog.restart') }}</li>
          <li>{{ t('updater.versions.dialog.panes') }}</li>
          <li>{{ t('updater.versions.dialog.no-auto-update') }}</li>
        </ul>
        <button
          v-if="isManual(pending) && pending.grade === 'red'"
          type="button"
          class="nv-btn nv-btn--sm iv-dialog-backups"
          data-testid="iv-dialog-open-backups"
          @click="openBackupFolder"
        >{{ t('updater.versions.open-backups') }}</button>
        <label v-if="pending.grade === 'red'" class="iv-check">
          <input v-model="acknowledged" type="checkbox" data-testid="iv-ack" />
          <span>{{ t('updater.versions.dialog.ack', { version: pending.version }) }}</span>
        </label>
        <div class="iv-dialog-actions">
          <button type="button" class="nv-btn" data-testid="iv-dialog-cancel" @click="cancelAsk">{{ t('updater.versions.dialog.cancel') }}</button>
          <button
            type="button"
            :class="['nv-btn', pending.grade === 'red' ? 'nv-btn--danger' : 'nv-btn--primary']"
            :disabled="pending.grade === 'red' && !acknowledged"
            data-testid="iv-dialog-ok"
            @click="confirmInstall"
          >{{ isManual(pending)
            ? t('updater.versions.dialog.download-ok', { version: pending.version })
            : t('updater.versions.dialog.ok', { version: pending.version }) }}</button>
        </div>
      </div>
    </div>
  </SettingsSection>
</template>

<style scoped>
.iv-hint { margin: 0; font-size: var(--font-row-desc); color: var(--text-secondary); line-height: 1.4; }
.iv-warn { color: var(--attention-fg); }
.iv-err { margin: 0; font-size: var(--font-row-desc); color: var(--danger-fg); }
.iv-row-g { display: flex; align-items: center; gap: 8px; }
.iv-status { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; }
.iv-running { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.iv-bar { flex: 1 1 160px; max-width: 240px; height: 6px; }
.iv-steps { margin-bottom: 10px; padding: 8px 12px; border-radius: var(--radius-sm); background: var(--bg-subtle); font-size: var(--font-row-desc); }
.iv-steps-title { margin: 0 0 4px; font-weight: 600; }
.iv-steps ol { margin: 6px 0 0; padding-left: 18px; display: flex; flex-direction: column; gap: 2px; }
.iv-code { font-family: var(--font-mono); overflow-wrap: anywhere; user-select: all; }
.iv-table { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: var(--font-xs); }
.iv-table th { text-align: left; font-weight: 600; color: var(--text-secondary); padding: 4px 6px; border-bottom: 1px solid var(--border-muted); }
.iv-table th:nth-child(1) { width: 9em; }
.iv-table th:nth-child(2) { width: 7.5em; }
.iv-table th:nth-child(4) { width: 7em; }
.iv-table td { padding: 5px 6px; border-bottom: 1px solid var(--border-muted); vertical-align: middle; }
.iv-tr:last-child td { border-bottom: none; }
.iv-ver { font-family: var(--font-mono); white-space: nowrap; }
.iv-date { color: var(--text-secondary); white-space: nowrap; font-variant-numeric: tabular-nums; }
.iv-compat { display: flex; align-items: center; gap: 6px; min-width: 0; }
.iv-summary { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.iv-action { text-align: right; }
.iv-tag { margin-left: 4px; font-family: inherit; font-size: var(--font-3xs); padding: 1px 6px; border-radius: 99px; background: var(--bg-muted); color: var(--text-secondary); }
/* Shape as well as colour, so the grade reads without colour vision. */
.iv-mark { flex: none; width: 8px; height: 8px; }
.iv-green .iv-mark { border-radius: 50%; background: var(--success-fg); }
.iv-yellow .iv-mark { background: var(--attention-fg); clip-path: polygon(50% 0, 100% 100%, 0 100%); }
.iv-red .iv-mark { background: var(--danger-fg); }
.iv-none .iv-mark { border: 1px solid var(--border-default); border-radius: 50%; box-sizing: border-box; }
.iv-none .iv-summary { color: var(--text-secondary); }
.iv-more { margin-top: 6px; }
/* Lines in the card line up with the table's cells (6px each side). */
.iv-inset { padding-inline: 6px; }
.iv-foot { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.iv-sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
.iv-backdrop { position: fixed; inset: 0; z-index: 50; display: flex; align-items: center; justify-content: center; background: color-mix(in srgb, var(--bg-base) 55%, transparent); }
.iv-dialog { width: min(460px, calc(100vw - 32px)); max-height: calc(100vh - 64px); overflow-y: auto; display: flex; flex-direction: column; gap: 8px; padding: 14px 16px; border: 1px solid var(--border-default); border-radius: var(--radius-sm); background: var(--bg-elevated); box-shadow: var(--shadow-lg, 0 8px 24px rgba(0, 0, 0, 0.3)); }
.iv-dialog[data-grade='red'] { border-color: var(--danger-fg); }
.iv-dialog-title { margin: 0; font-size: var(--font-sm); overflow-wrap: anywhere; }
.iv-dialog-list { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 4px; font-size: var(--font-xs); line-height: 1.45; }
.iv-check { display: flex; align-items: center; gap: 6px; font-size: var(--font-xs); font-weight: 600; }
.iv-dialog-backups { align-self: flex-start; }
.iv-skip-project { align-self: flex-start; }
.iv-dialog-key { font-weight: 600; }
.iv-dialog-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 4px; }
</style>
