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
const revealed = ref<{ release: CatalogRelease; asset: CatalogAsset; path: string } | null>(null)
const reattach = ref<DataReattachState | null>(null)
const lastFailure = ref<SwitchFailureRecord | null>(null)
const reattachDone = ref<{ keptSeparatePath?: string } | null>(null)
const reattachError = ref(false)
const backupError = ref(false)

const releases = computed(() => listing.value?.catalog?.releases ?? [])
const shown = computed(() => (showAll.value ? releases.value : releases.value.slice(0, RECENT_COUNT)))
const platform = computed<CatalogPlatform | null>(() => listing.value?.platform ?? null)
const busy = computed(() => !!progress.value && RUNNING.has(progress.value.phase))

function assetOf(release: CatalogRelease): CatalogAsset | undefined {
  return platform.value ? release.assets[platform.value] : undefined
}

function isManual(release: CatalogRelease): boolean {
  return assetOf(release)?.install === 'manual'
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
  failure.value = null
  blockedWorkspace.value = undefined
  revealed.value = null
  progress.value = { version: release.version, phase: 'backing-up' }
  try {
    const result = await api.install({
      version: release.version,
      ...(release.grade === 'red' ? { acknowledgedRisk: true } : {}),
    })
    if (!result.ok) {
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
  }
}

function onProgress(next: VersionInstallProgress): void {
  progress.value = next
  if (next.phase === 'failed') {
    failure.value = next.failure ?? 'install-failed'
    blockedWorkspace.value = next.blockedWorkspace
  }
}

async function cancelInstall(): Promise<void> {
  await api?.cancelInstall()
  if (progress.value) progress.value = { version: progress.value.version, phase: 'cancelled' }
}

async function openBackupFolder(): Promise<void> {
  backupError.value = false
  const result = (await api?.openBackupFolder().catch(() => null)) ?? { ok: false }
  backupError.value = !result.ok
}

async function reattachData(): Promise<void> {
  reattachError.value = false
  const result = (await api?.reattachData().catch(() => null)) ?? { ok: false, keptSeparatePath: undefined }
  if (result.ok) {
    reattachDone.value = { keptSeparatePath: result.keptSeparatePath }
    reattach.value = null
  } else {
    reattachError.value = true
  }
}

function progressText(p: VersionInstallProgress): string {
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
      <p>{{ t('updater.versions.last-failure', { version: lastFailure.version }) }} {{ failureText(lastFailure.failure) }}</p>
    </SettingsNotice>
    <SettingsNotice v-if="reattach?.available" tone="info" data-testid="iv-reattach">
      <p>{{ t('updater.versions.reattach.prompt', { version: reattach.separatedVersion ?? '' }) }}</p>
      <p v-if="reattachError" class="iv-err" role="alert">{{ t('updater.versions.reattach.failed') }}</p>
      <template #action>
        <button type="button" class="nv-btn nv-btn--sm" data-testid="iv-reattach-later" @click="reattach = null">{{ t('updater.versions.reattach.later') }}</button>
        <button type="button" class="nv-btn nv-btn--sm nv-btn--primary" data-testid="iv-reattach-ok" @click="reattachData">{{ t('updater.versions.reattach.ok') }}</button>
      </template>
    </SettingsNotice>
    <SettingsNotice v-if="reattachDone" tone="info" data-testid="iv-reattach-done">
      <p>{{ t('updater.versions.reattach.done') }}</p>
      <p v-if="reattachDone.keptSeparatePath">{{ t('updater.versions.reattach.kept') }} <PathText :path="reattachDone.keptSeparatePath" /></p>
    </SettingsNotice>

    <SettingsCard>
      <div class="s-fullrow">
        <!-- Install progress and its outcome. -->
        <div v-if="progress" class="iv-status" data-testid="iv-status" aria-live="polite">
          <template v-if="progress.phase === 'failed'">
            <p class="iv-err" role="alert" data-testid="iv-failure">{{ failureText(failure ?? 'install-failed', blockedWorkspace) }}</p>
            <p class="iv-hint">{{ t('updater.versions.still-usable') }}</p>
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
              data-testid="iv-cancel"
              @click="cancelInstall"
            >{{ t('updater.versions.cancel') }}</button>
          </div>
        </div>

        <!-- Steps for a version that cannot be installed in one click. -->
        <div v-if="revealed" class="iv-steps" data-testid="iv-manual-steps">
          <p class="iv-steps-title">{{ t('updater.versions.manual.title', { version: revealed.release.version }) }}</p>
          <p class="iv-hint">{{ t('updater.versions.manual.saved') }} <PathText :path="revealed.path" /></p>
          <ol v-if="platform === 'linux-deb'">
            <li>{{ t('updater.versions.manual.quit') }}</li>
            <li>{{ t('updater.versions.manual.deb-run') }} <code class="iv-code">sudo apt install ./{{ revealed.asset.fileName }}</code></li>
            <li>{{ t('updater.versions.manual.reopen') }}</li>
          </ol>
          <ol v-else>
            <li>{{ t('updater.versions.manual.quit') }}</li>
            <li>{{ t('updater.versions.manual.mac-replace') }}</li>
            <li>{{ t('updater.versions.manual.mac-open') }}</li>
          </ol>
        </div>

        <p v-if="loading && !listing" class="iv-hint">{{ t('updater.versions.loading') }}</p>
        <div v-else-if="listing && !listing.catalog" class="iv-row-g">
          <p class="iv-err" data-testid="iv-list-error">{{ t('updater.versions.list-failed') }}</p>
          <button type="button" class="nv-btn nv-btn--sm" data-testid="iv-retry" @click="load(true)">{{ t('updater.versions.retry') }}</button>
        </div>
        <template v-else-if="listing?.catalog">
          <p v-if="listing.source === 'cache'" class="iv-hint" data-testid="iv-cached">{{ t('updater.versions.cached') }}</p>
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
                    v-if="!isCurrent(release)"
                    type="button"
                    class="nv-btn nv-btn--sm"
                    :disabled="busy || !assetOf(release)"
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
      <div class="s-fullrow iv-foot">
        <div>
          <p class="iv-hint">{{ t('updater.versions.backup-note') }}</p>
          <p v-if="listing?.backupInSyncedFolder" class="iv-hint iv-warn" data-testid="iv-synced">{{ t('updater.versions.backup-synced') }}</p>
        </div>
        <button type="button" class="nv-btn nv-btn--sm" data-testid="iv-open-backups" @click="openBackupFolder">{{ t('updater.versions.open-backups') }}</button>
      </div>
      <p v-if="backupError" class="s-fullrow iv-err" role="alert">{{ t('updater.versions.open-backups-failed') }}</p>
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
        <ul class="iv-dialog-list">
          <template v-if="pending.grade === 'red'">
            <li>{{ t('updater.versions.dialog.red-kept') }}</li>
            <li>{{ t('updater.versions.dialog.red-blank', { version: pending.version }) }}</li>
            <li data-testid="iv-dialog-relogin">{{ t('updater.versions.dialog.red-relogin') }}</li>
            <li>{{ t('updater.versions.dialog.red-reattach', { version: pending.version }) }}</li>
          </template>
          <!-- Green says only what the click costs: a restart that takes every pane with it. -->
          <template v-else-if="pending.grade === 'green'">
            <li v-if="isManual(pending)">{{ t('updater.versions.dialog.manual') }}</li>
            <template v-else>
              <li data-testid="iv-dialog-restart">{{ t('updater.versions.dialog.restart') }}</li>
              <li>{{ t('updater.versions.dialog.panes') }}</li>
            </template>
          </template>
          <li v-else>{{ t('updater.versions.dialog.backup') }}</li>
          <template v-if="pending.grade !== 'green'">
            <li v-for="code in listedImpacts(pending)" :key="code" data-testid="iv-dialog-impact">{{ t(`updater.versions.dialog.impact.${code}`) }}</li>
            <li v-if="isManual(pending)">{{ t('updater.versions.dialog.manual') }}</li>
            <li>{{ t('updater.versions.dialog.no-auto-update') }}</li>
          </template>
        </ul>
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
.iv-foot { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.iv-sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
.iv-backdrop { position: fixed; inset: 0; z-index: 50; display: flex; align-items: center; justify-content: center; background: color-mix(in srgb, var(--bg-base) 55%, transparent); }
.iv-dialog { width: min(460px, calc(100vw - 32px)); max-height: calc(100vh - 64px); overflow-y: auto; display: flex; flex-direction: column; gap: 8px; padding: 14px 16px; border: 1px solid var(--border-default); border-radius: var(--radius-sm); background: var(--bg-elevated); box-shadow: var(--shadow-lg, 0 8px 24px rgba(0, 0, 0, 0.3)); }
.iv-dialog[data-grade='red'] { border-color: var(--danger-fg); }
.iv-dialog-title { margin: 0; font-size: var(--font-sm); overflow-wrap: anywhere; }
.iv-dialog-list { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 4px; font-size: var(--font-xs); line-height: 1.45; }
.iv-check { display: flex; align-items: center; gap: 6px; font-size: var(--font-xs); font-weight: 600; }
.iv-dialog-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 4px; }
</style>
