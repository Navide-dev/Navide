<script setup lang="ts">
// Settings → General → Usage statistics. Every number comes from this
// computer's backend (usage_stats.get); the page sends nothing anywhere else.
// The period switch drives every section on the page.
import { computed, nextTick, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import type { useBackend } from '../../composables/useBackend'
import { cliDisplayName } from '../../lib/taskRouting'
import { ACP_ONLY_AGENT_SPECS } from '../../lib/acpOnlyAgents'
import {
  USAGE_ERROR_GROUPS,
  USAGE_OTHER_KEYS,
  USAGE_PERIODS,
  bucketLabel,
  buildChart,
  formatCompact,
  formatCount,
  labelEvery,
  seriesColor,
  type UsagePeriod,
  type UsageReport,
  type UsageSettings,
} from '../../lib/usageStats'
import SettingsSection from './SettingsSection.vue'
import SettingsCard from './SettingsCard.vue'
import SettingRow from './SettingRow.vue'
import ToggleSwitch from './ToggleSwitch.vue'

const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send'>
}>()

const { t, locale } = useI18n()

const MAX_DAYS = 36500
/** What the field starts from when "keep all" is unticked. */
const FIRST_DAYS = 90

const period = ref<UsagePeriod>('7d')
const report = ref<UsageReport | null>(null)
const settings = ref<UsageSettings | null>(null)
const loadError = ref('')
const saveError = ref('')
const busy = ref(false)
const confirming = ref(false)
const clearing = ref(false)
const cancelButton = ref<HTMLButtonElement | null>(null)
let loadSeq = 0

async function load(): Promise<void> {
  const seq = ++loadSeq
  try {
    const res = await props.backend.send<UsageReport>('usage_stats.get', { period: period.value })
    if (seq !== loadSeq) return
    if (res.ok && res.payload) {
      report.value = res.payload
      settings.value = res.payload.settings
      loadError.value = ''
    } else {
      loadError.value = t('settings.usage-stats.load-failed')
    }
  } catch {
    if (seq === loadSeq) loadError.value = t('settings.usage-stats.load-failed')
  }
}

onMounted(() => { void load() })

function choose(next: UsagePeriod): void {
  if (period.value === next) return
  period.value = next
  void load()
}

async function save(changes: Partial<UsageSettings>): Promise<void> {
  busy.value = true
  saveError.value = ''
  try {
    const res = await props.backend.send<{ settings?: UsageSettings }>('usage_stats.settings_set', changes)
    if (res.ok && res.payload?.settings) settings.value = res.payload.settings
    else saveError.value = t('settings.usage-stats.save-failed')
  } catch {
    saveError.value = t('settings.usage-stats.save-failed')
  }
  busy.value = false
  if ('retention_days' in changes) void load()
}

function onDays(event: Event): void {
  const input = event.target as HTMLInputElement
  const next = Number(input.value)
  // An out-of-range entry is not sent; put the field back to what is.
  if (!Number.isInteger(next) || next < 1 || next > MAX_DAYS) {
    input.value = settings.value?.retention_days == null ? '' : String(settings.value.retention_days)
    return
  }
  void save({ retention_days: next })
}

function onKeepAll(event: Event): void {
  void save({ retention_days: (event.target as HTMLInputElement).checked ? null : FIRST_DAYS })
}

async function openConfirm(): Promise<void> {
  confirming.value = true
  await nextTick()
  cancelButton.value?.focus()
}

function closeConfirm(): void {
  if (!clearing.value) confirming.value = false
}

async function clearStats(): Promise<void> {
  clearing.value = true
  saveError.value = ''
  try {
    const res = await props.backend.send('usage_stats.clear', {})
    if (!res.ok) saveError.value = t('settings.usage-stats.clear-failed')
  } catch {
    saveError.value = t('settings.usage-stats.clear-failed')
  }
  clearing.value = false
  confirming.value = false
  void load()
}

const n = (value: number): string => formatCount(value, locale.value)
/** "Claude Code (Anthropic)" → "Claude Code": the vendor in brackets would crowd the rows. */
const cliName = (vendor: string): string =>
  (ACP_ONLY_AGENT_SPECS.find((s) => s.agentKey === vendor)?.label ?? cliDisplayName(vendor))
    .replace(/\s*\([^()]*\)$/, '')

const tiles = computed(() => {
  const totals = report.value?.totals
  return (['calls', 'tokens', 'panes', 'sessions', 'automation', 'errors'] as const).map((key) => ({
    key,
    label: t(`settings.usage-stats.tile.${key}`),
    value: totals ? n(totals[key]) : '–',
  }))
})

const chart = computed(() => (report.value ? buildChart(report.value) : null))
const chartEvery = computed(() => labelEvery(chart.value?.buckets.length ?? 0))

function barTitle(bucketKey: string, values: number[]): string {
  const c = chart.value
  if (!c) return ''
  const parts = c.vendors.map((v, i) => `${cliName(v)} ${n(values[i])}`).filter((_, i) => values[i] > 0)
  return [bucketLabel(bucketKey, c.byMonth, locale.value), ...parts].join('\n')
}

const features = computed(() => {
  const list = report.value?.features ?? []
  const max = Math.max(1, ...list.map((f) => f.count))
  return list.map((f) => ({ ...f, label: t(`settings.usage-stats.feature.${f.id}`), width: `${Math.round((f.count / max) * 100)}%` }))
})

const otherRows = computed(() => USAGE_OTHER_KEYS.map((key) => ({
  key,
  label: t(`settings.usage-stats.other.${key}`),
  value: report.value?.other[key] ?? 0,
})))

const errorRows = computed(() => USAGE_ERROR_GROUPS.map((group) => ({
  group,
  label: t(`settings.usage-stats.error.${group}`),
  value: report.value?.errors.find((e) => e.group === group)?.count ?? 0,
})))
</script>

<template>
  <div class="us" data-testid="usage-stats">
    <p v-if="loadError" class="us-error" role="alert" data-testid="usage-stats-load-error">{{ loadError }}</p>

    <section class="us-section">
      <div class="us-head">
        <span class="us-label">{{ t('settings.usage-stats.section.overview') }}</span>
        <div class="us-range" role="radiogroup" :aria-label="t('settings.usage-stats.period-label')">
          <button
            v-for="p in USAGE_PERIODS"
            :key="p"
            type="button"
            role="radio"
            class="us-range-btn"
            :class="{ on: period === p }"
            :aria-checked="period === p"
            :data-testid="`usage-stats-period-${p}`"
            @click="choose(p)"
          >{{ t(`settings.usage-stats.period.${p}`) }}</button>
        </div>
      </div>
      <div class="us-tiles">
        <div v-for="tile in tiles" :key="tile.key" class="us-tile" :data-testid="`usage-stats-tile-${tile.key}`">
          <div class="us-tile-value">{{ tile.value }}</div>
          <div class="us-tile-label">{{ tile.label }}</div>
        </div>
      </div>
    </section>

    <section class="us-section">
      <div class="us-label">{{ chart?.byMonth ? t('settings.usage-stats.section.monthly') : t('settings.usage-stats.section.daily') }}</div>
      <div class="us-card us-pad">
        <template v-if="chart && chart.max > 0">
          <div class="us-chart" data-testid="usage-stats-chart">
            <div
              v-for="bucket in chart.buckets"
              :key="bucket.key"
              class="us-col"
              :title="barTitle(bucket.key, bucket.values)"
            >
              <div class="us-stack" :style="{ height: `${(bucket.total / chart.max) * 100}%` }">
                <div
                  v-for="(value, i) in bucket.values"
                  v-show="value > 0"
                  :key="i"
                  class="us-seg"
                  :style="{ flexGrow: value, background: seriesColor(i) }"
                ></div>
              </div>
            </div>
          </div>
          <div class="us-axis" aria-hidden="true">
            <span v-for="(bucket, i) in chart.buckets" :key="bucket.key" class="us-tick">{{
              i % chartEvery === 0 || i === chart.buckets.length - 1 ? bucketLabel(bucket.key, chart.byMonth, locale) : ''
            }}</span>
          </div>
          <div class="us-legend">
            <span v-for="(vendor, i) in chart.vendors" :key="vendor" class="us-legend-item">
              <i class="us-swatch" :style="{ background: seriesColor(i) }"></i>{{ cliName(vendor) }}
            </span>
          </div>
        </template>
        <p v-else class="us-empty">{{ t('settings.usage-stats.empty') }}</p>
      </div>
    </section>

    <div class="us-two">
      <section class="us-section">
        <div class="us-label">{{ t('settings.usage-stats.section.models') }}</div>
        <div class="us-card us-pad">
          <table v-if="report?.models.length" class="us-table" data-testid="usage-stats-models">
            <thead>
              <tr>
                <th></th>
                <td class="us-num">{{ t('settings.usage-stats.col.calls') }}</td>
                <td class="us-dim us-num--wide">{{ t('settings.usage-stats.col.tokens') }}</td>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in report.models" :key="`${row.vendor}\u0000${row.model}`">
                <th v-truncate class="us-cell-name">{{ cliName(row.vendor) }}{{ row.model ? ` · ${row.model}` : '' }}</th>
                <td>{{ n(row.calls) }}</td>
                <td class="us-dim">{{ formatCompact(row.tokens, locale) }}</td>
              </tr>
            </tbody>
          </table>
          <p v-else class="us-empty">{{ t('settings.usage-stats.empty') }}</p>
        </div>
      </section>
      <section class="us-section">
        <div class="us-label">{{ t('settings.usage-stats.section.features') }}</div>
        <div class="us-card us-pad">
          <table class="us-table" data-testid="usage-stats-features">
            <tbody>
              <tr v-for="f in features" :key="f.id">
                <th v-truncate class="us-cell-name">{{ f.label }}</th>
                <td class="us-bar-cell"><div class="us-bar-bg"><div class="us-bar" :style="{ width: f.width }"></div></div></td>
                <td class="us-count">{{ n(f.count) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>

    <div class="us-two">
      <section class="us-section">
        <div class="us-label">{{ t('settings.usage-stats.section.other') }}</div>
        <div class="us-card us-pad">
          <table class="us-table" data-testid="usage-stats-other">
            <tbody>
              <tr v-for="row in otherRows" :key="row.key">
                <th v-truncate class="us-cell-name">{{ row.label }}</th>
                <td>{{ t('settings.usage-stats.times', { n: n(row.value) }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <section class="us-section">
        <div class="us-label">{{ t('settings.usage-stats.section.errors') }}</div>
        <div class="us-card us-pad">
          <table class="us-table" data-testid="usage-stats-errors">
            <tbody>
              <tr v-for="row in errorRows" :key="row.group">
                <th v-truncate class="us-cell-name">{{ row.label }}</th>
                <td>{{ t('settings.usage-stats.times', { n: n(row.value) }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>

    <SettingsSection :label="t('settings.usage-stats.section.recording')" data-testid="usage-stats-recording">
      <SettingsCard>
        <SettingRow
          data-settings-section="usage-stats-record"
          :title="t('settings.usage-stats.record')"
          :description="t('settings.usage-stats.record-hint')"
        >
          <template #control>
            <ToggleSwitch
              :model-value="settings?.record ?? true"
              :disabled="busy || !settings"
              :aria-label="t('settings.usage-stats.record')"
              data-testid="usage-stats-record"
              @update:model-value="(v: boolean) => save({ record: v })"
            />
          </template>
        </SettingRow>
        <SettingRow
          data-settings-section="usage-stats-retention"
          :title="t('settings.usage-stats.retention')"
          :description="t('settings.usage-stats.retention-hint')"
        >
          <template #control>
            <span class="us-control">
              <input
                v-if="settings && settings.retention_days != null"
                class="nv-input us-number"
                type="number"
                min="1"
                :max="MAX_DAYS"
                :value="settings.retention_days"
                :disabled="busy"
                :aria-label="t('settings.usage-stats.retention')"
                data-testid="usage-stats-retention-days"
                @change="onDays"
              />
              <span v-if="settings && settings.retention_days != null" class="us-unit">{{ t('settings.usage-stats.unit-days') }}</span>
              <label class="us-keep-all">
                <input
                  type="checkbox"
                  :checked="settings?.retention_days === null"
                  :disabled="busy || !settings"
                  data-testid="usage-stats-retention-keep-all"
                  @change="onKeepAll"
                />
                {{ t('settings.usage-stats.keep-all') }}
              </label>
            </span>
          </template>
        </SettingRow>
        <SettingRow
          data-settings-section="usage-stats-clear"
          :title="t('settings.usage-stats.clear')"
          :description="t('settings.usage-stats.clear-hint')"
        >
          <template #control>
            <button type="button" class="us-danger-btn" data-testid="usage-stats-clear" :disabled="clearing" @click="openConfirm">
              {{ t('settings.usage-stats.clear') }}
            </button>
          </template>
        </SettingRow>
      </SettingsCard>
      <p v-if="saveError" class="us-error" role="alert" data-testid="usage-stats-save-error">{{ saveError }}</p>
    </SettingsSection>

    <Teleport to="body">
      <div v-if="confirming" class="us-scrim" data-testid="usage-stats-confirm" @keydown.esc="closeConfirm" @click.self="closeConfirm">
        <div class="us-panel" role="dialog" aria-modal="true" :aria-label="t('settings.usage-stats.confirm.title')">
          <button type="button" class="us-close" :aria-label="t('settings.usage-stats.confirm.close')" :disabled="clearing" @click="closeConfirm">
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M2.5 2.5l7 7M9.5 2.5l-7 7"/></svg>
          </button>
          <div class="us-panel-icon" aria-hidden="true">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16M9.5 7V4.8h5V7M6.5 7l.9 12.2a1 1 0 0 0 1 .8h7.2a1 1 0 0 0 1-.8L17.5 7M10 11v5.5M14 11v5.5"/></svg>
          </div>
          <h2 class="us-title">{{ t('settings.usage-stats.confirm.title') }}</h2>
          <p class="us-sub">{{ t('settings.usage-stats.confirm.body') }}</p>
          <div class="us-actions">
            <button ref="cancelButton" type="button" class="us-cancel" :disabled="clearing" @click="closeConfirm">
              {{ t('settings.usage-stats.confirm.cancel') }}
            </button>
            <button type="button" class="us-confirm" data-testid="usage-stats-confirm-clear" :disabled="clearing" @click="clearStats">
              {{ t('settings.usage-stats.confirm.clear') }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.us { display: flex; flex-direction: column; }
.us-section { margin-bottom: 16px; min-width: 0; }
.us-head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.us-label {
  font-size: var(--font-row-desc);
  font-weight: 600;
  color: var(--text-secondary);
  margin-bottom: 8px;
}
.us-head .us-label { margin-bottom: 0; }
.us-range {
  margin-left: auto;
  display: inline-flex;
  border: 1px solid var(--border-default);
  border-radius: 6px;
  overflow: hidden;
}
.us-range-btn {
  font: inherit;
  font-size: 12px;
  padding: 2px 10px;
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  cursor: pointer;
}
.us-range-btn + .us-range-btn { border-left: 1px solid var(--border-default); }
.us-range-btn.on { background: var(--bg-selected, var(--bg-subtle)); color: var(--text-bright); font-weight: 600; }
.us-range-btn:focus-visible { outline: 2px solid var(--accent-focus, var(--accent-fg)); outline-offset: -2px; }
.us-tiles { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 8px; }
.us-tile {
  background: var(--bg-base);
  border: 1px solid var(--settings-card-border, var(--border-default));
  border-radius: 10px;
  padding: 10px 12px;
  min-width: 0;
}
.us-tile-value { font-size: 20px; font-weight: 700; color: var(--text-bright); font-variant-numeric: tabular-nums; }
.us-tile-label { font-size: 12px; color: var(--text-secondary); }
.us-card {
  border: 1px solid var(--settings-card-border, var(--border-default));
  border-radius: var(--radius-card);
  overflow: hidden;
}
.us-pad { padding: 12px 16px; background: var(--bg-base); }
.us-chart { display: flex; align-items: flex-end; gap: 3px; height: 140px; border-bottom: 1px solid var(--border-muted); }
.us-col { flex: 1 1 0; min-width: 0; height: 100%; display: flex; align-items: flex-end; }
.us-stack { width: 100%; display: flex; flex-direction: column-reverse; gap: 1px; min-height: 1px; }
.us-seg { min-height: 1px; border-radius: 1px; }
.us-axis { display: flex; gap: 3px; margin-top: 3px; }
.us-tick { flex: 1 1 0; min-width: 0; font-size: 10px; color: var(--text-secondary); text-align: center; white-space: nowrap; overflow: visible; }
.us-legend { display: flex; flex-wrap: wrap; gap: 4px 12px; margin-top: 8px; font-size: 12px; color: var(--text-secondary); }
.us-legend-item { display: inline-flex; align-items: center; }
.us-swatch { display: inline-block; width: 8px; height: 8px; border-radius: 2px; margin-right: 5px; }
.us-two { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px; }
.us-table { width: 100%; border-collapse: collapse; font-size: 12px; table-layout: fixed; }
.us-table th { text-align: left; font-weight: 500; padding: 3px 4px 3px 0; }
.us-table td { text-align: right; padding: 3px 4px; font-variant-numeric: tabular-nums; color: var(--text-bright); white-space: nowrap; }
.us-table thead td, .us-table thead th { font-size: 11px; color: var(--text-secondary); border-bottom: 1px solid var(--border-muted); }
.us-table td.us-dim { color: var(--text-secondary); }
.us-cell-name { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.us-bar-cell { width: 46%; }
.us-count { width: 52px; }
.us-num { width: 64px; }
.us-num--wide { width: 84px; }
.us-bar-bg { background: var(--bg-muted); border-radius: 3px; }
.us-bar { height: 6px; border-radius: 3px; background: var(--accent-fg); }
.us-empty { margin: 8px 0; font-size: var(--font-row-desc); color: var(--text-secondary); }
.us-error { margin: 8px 0; font-size: var(--font-row-desc); color: var(--danger-fg); }
.us-control { display: inline-flex; align-items: center; gap: 10px; }
.us-number { width: 96px; box-sizing: border-box; }
.us-unit { font-size: var(--font-row-desc); color: var(--text-secondary); white-space: nowrap; }
.us-keep-all { display: inline-flex; align-items: center; gap: 4px; font-size: var(--font-row-desc); white-space: nowrap; }
.us-danger-btn {
  font: inherit;
  font-size: var(--font-row-desc);
  padding: 4px 12px;
  border-radius: 6px;
  border: 1px solid var(--danger-muted, var(--danger-fg));
  background: var(--bg-base);
  color: var(--danger-fg);
  cursor: pointer;
  white-space: nowrap;
}
.us-danger-btn:hover:not(:disabled) { background: var(--danger-subtle); }
.us-danger-btn:disabled { opacity: 0.6; cursor: default; }

/* The confirmation: the same dialog as Saved sign-ins' delete. */
.us-scrim {
  position: fixed;
  inset: 0;
  z-index: calc(var(--z-modal) + 130);
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(0, 0, 0, 0.28);
  font-family: var(--font-ui);
}
.us-panel {
  position: relative;
  box-sizing: border-box;
  width: min(420px, calc(100vw - 32px));
  padding: 28px 22px 20px;
  border-radius: 20px;
  background: var(--bg-elevated, var(--bg-base));
  color: var(--text-primary);
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.22);
  text-align: center;
}
.us-close {
  position: absolute;
  top: 14px;
  right: 14px;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: var(--bg-muted);
  color: var(--text-primary);
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}
.us-panel-icon {
  width: 46px;
  height: 46px;
  margin: 0 auto 12px;
  border-radius: 12px;
  background: var(--danger-subtle);
  color: var(--danger-fg);
  display: flex;
  align-items: center;
  justify-content: center;
}
.us-title { margin: 0; font-size: 19px; font-weight: 700; line-height: 1.35; }
.us-sub { margin: 2px 0 8px; font-size: 15px; color: var(--text-secondary); }
.us-actions { display: flex; gap: 10px; margin-top: 16px; }
.us-actions button { font-family: inherit; flex: 1; height: 42px; border-radius: 21px; border: 0; font-size: 15px; font-weight: 600; cursor: pointer; }
.us-actions button:disabled { opacity: 0.6; cursor: default; }
.us-cancel { background: var(--bg-muted); color: var(--text-primary); }
.us-confirm { background: var(--danger-emphasis); color: var(--text-on-emphasis); }
.us-scrim button:focus-visible { outline: 2px solid var(--accent-focus, var(--accent-fg)); outline-offset: 2px; }
</style>
