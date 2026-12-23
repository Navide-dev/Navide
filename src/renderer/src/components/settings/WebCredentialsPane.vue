<script setup lang="ts">
// Settings › Saved sign-ins: the sign-ins Navide Browser saved in the system
// keychain. Each row shows the site, the masked user name, its risk level and
// a date — the page never receives a password. Deleting asks here first, then main asks
// the person at this computer (Touch ID, Windows Hello or a system dialog)
// before the keychain item goes. Adding and editing go to main, which asks the
// same way and then opens its own sign-in dialog: no password is typed here.
// Styled after the sign-in dialog.
import { computed, nextTick, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { WebCredentialEditResult, WebCredentialEntry } from '../../../../shared/webCredentialSettings'
import SettingsEmptyState from './SettingsEmptyState.vue'
import SettingsNotice from './SettingsNotice.vue'

const { t, locale } = useI18n()
const items = ref<WebCredentialEntry[]>([])
const available = ref(true)
const loading = ref(true)
const loadFailed = ref(false)
const confirming = ref<WebCredentialEntry | null>(null)
const removing = ref(false)
const removeError = ref('')
const cancelButton = ref<HTMLButtonElement | null>(null)
const composing = ref(false)
const actionError = ref('')

async function load(): Promise<void> {
  const api = window.agentTeam?.webCredentials
  if (!api) {
    loading.value = false
    loadFailed.value = true
    return
  }
  try {
    const resp = await api.list()
    if (resp.ok) {
      items.value = resp.items
      available.value = resp.available
      loadFailed.value = false
    } else {
      loadFailed.value = true
    }
  } catch {
    loadFailed.value = true
  } finally {
    loading.value = false
  }
}

onMounted(() => { void load() })

function host(origin: string): string {
  try {
    return new URL(origin).host
  } catch {
    return origin
  }
}

function day(iso: string): string {
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleDateString(locale.value)
}

function when(item: WebCredentialEntry): string {
  return item.usedAt
    ? t('settings.webCredentials.used', { date: day(item.usedAt) })
    : t('settings.webCredentials.saved', { date: day(item.savedAt) })
}

const rows = computed(() => [...items.value].sort((a, b) => host(a.origin).localeCompare(host(b.origin)) || a.savedAt.localeCompare(b.savedAt)))

type RiskFilter = 'all' | 'normal' | 'high'
const FILTERS: readonly RiskFilter[] = ['all', 'normal', 'high']
const filter = ref<RiskFilter>('all')
const shown = computed(() => (filter.value === 'all' ? rows.value : rows.value.filter(item => item.risk === filter.value)))
function filterLabel(value: RiskFilter): string {
  return value === 'all' ? t('settings.webCredentials.filter.all') : t(`settings.webCredentials.risk.${value}`)
}

async function askRemove(item: WebCredentialEntry): Promise<void> {
  confirming.value = item
  removeError.value = ''
  await nextTick()
  // Cancel is the safe default.
  cancelButton.value?.focus()
}

function closeConfirm(): void {
  if (removing.value) return
  confirming.value = null
  removeError.value = ''
}

const ERRORS: Record<string, string> = {
  'not-verified': 'settings.webCredentials.error.notVerified',
  unavailable: 'settings.webCredentials.error.unavailable',
  busy: 'settings.webCredentials.error.busy',
}

const EDIT_ERRORS: Record<string, string> = {
  'not-verified': 'settings.webCredentials.error.notChanged',
  busy: 'settings.webCredentials.error.busy',
}

/** Add or edit: main confirms and shows its own dialog; this page only refreshes. */
async function compose(run: () => Promise<WebCredentialEditResult>): Promise<void> {
  if (composing.value) return
  composing.value = true
  actionError.value = ''
  try {
    const resp = await run()
    if (resp.ok || resp.error === 'not-found') await load()
    else if (resp.error !== 'cancelled') actionError.value = t(EDIT_ERRORS[resp.error] ?? 'settings.webCredentials.error.saveFailed')
  } catch {
    actionError.value = t('settings.webCredentials.error.saveFailed')
  } finally {
    composing.value = false
  }
}

function add(): void {
  const api = window.agentTeam?.webCredentials
  if (api) void compose(() => api.add())
}

function edit(item: WebCredentialEntry): void {
  const api = window.agentTeam?.webCredentials
  if (api) void compose(() => api.edit(item.handle))
}

async function remove(): Promise<void> {
  const item = confirming.value
  const api = window.agentTeam?.webCredentials
  if (!item || !api || removing.value) return
  removing.value = true
  removeError.value = ''
  try {
    const resp = await api.remove(item.handle)
    if (resp.ok || resp.error === 'not-found') {
      items.value = items.value.filter(entry => entry.handle !== item.handle)
      confirming.value = null
      return
    }
    removeError.value = t(ERRORS[resp.error] ?? 'settings.webCredentials.error.failed')
  } catch {
    removeError.value = t('settings.webCredentials.error.failed')
  } finally {
    removing.value = false
  }
}
</script>

<template>
  <div class="wc" data-testid="web-credentials">
    <p class="wc-intro">{{ $t('settings.webCredentials.intro') }}</p>
    <SettingsNotice v-if="!loading && !loadFailed && !available" tone="warning" :message="$t('settings.webCredentials.unavailable')" />
    <SettingsNotice v-if="loadFailed" tone="danger" :message="$t('settings.webCredentials.loadFailed')" />
    <div v-if="!loading && !loadFailed" class="wc-toolbar">
      <div class="wc-filter" role="group" :aria-label="$t('settings.webCredentials.filter.label')" data-testid="web-credentials-filter">
        <button
          v-for="value in FILTERS"
          :key="value"
          type="button"
          class="wc-chip"
          :class="{ 'wc-chip--on': filter === value }"
          :data-filter="value"
          :aria-pressed="filter === value ? 'true' : 'false'"
          @click="filter = value"
        >
          {{ filterLabel(value) }}
        </button>
      </div>
      <button type="button" class="wc-add" data-testid="web-credentials-add" :disabled="!available || composing" @click="add">
        <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M6 2v8M2 6h8"/></svg>
        {{ $t('settings.webCredentials.add') }}
      </button>
    </div>
    <SettingsNotice v-if="actionError" tone="danger" :message="actionError" data-testid="web-credentials-action-error" />

    <div v-if="loading" class="wc-group wc-empty">{{ $t('settings.webCredentials.loading') }}</div>
    <div v-else-if="!loadFailed && !rows.length" class="wc-group wc-empty" data-testid="web-credentials-empty">
      {{ $t('settings.webCredentials.empty') }}
    </div>
    <SettingsEmptyState
      v-else-if="!loadFailed && !shown.length"
      :message="$t(`settings.webCredentials.filterEmpty.${filter}`)"
      data-testid="web-credentials-filter-empty"
    />
    <ul v-else-if="shown.length" class="wc-group" data-testid="web-credentials-list">
      <li v-for="item in shown" :key="item.handle" class="wc-row" :data-handle="item.handle">
        <span class="wc-icon" aria-hidden="true">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3Z"/></svg>
        </span>
        <span class="wc-cell">
          <span class="wc-site" :title="item.origin">{{ host(item.origin) }}</span>
          <span class="wc-user">{{ item.username }}</span>
        </span>
        <span class="wc-risk" :class="{ 'wc-risk--high': item.risk === 'high' }" data-testid="web-credentials-risk">
          <svg v-if="item.risk === 'high'" width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="5.5" width="7" height="5" rx="1"/><path d="M4 5.5V4a2 2 0 0 1 4 0v1.5"/></svg>
          {{ item.risk === 'high' ? $t('settings.webCredentials.risk.high') : $t('settings.webCredentials.risk.normal') }}
        </span>
        <span class="wc-when">{{ when(item) }}</span>
        <button type="button" class="wc-edit" data-testid="web-credentials-edit" :disabled="!available || composing" @click="edit(item)">
          {{ $t('settings.webCredentials.edit') }}
        </button>
        <button type="button" class="wc-delete" data-testid="web-credentials-delete" :disabled="!available" @click="askRemove(item)">
          {{ $t('settings.webCredentials.delete') }}
        </button>
      </li>
    </ul>

    <Teleport to="body">
      <div v-if="confirming" class="wc-scrim" data-testid="web-credentials-confirm" @keydown.esc="closeConfirm" @click.self="closeConfirm">
        <div class="wc-panel" role="dialog" aria-modal="true" :aria-label="$t('settings.webCredentials.confirm.title')">
          <button type="button" class="wc-close" :aria-label="$t('settings.webCredentials.confirm.close')" :disabled="removing" @click="closeConfirm">
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M2.5 2.5l7 7M9.5 2.5l-7 7"/></svg>
          </button>
          <div class="wc-panel-icon" aria-hidden="true">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16M9.5 7V4.8h5V7M6.5 7l.9 12.2a1 1 0 0 0 1 .8h7.2a1 1 0 0 0 1-.8L17.5 7M10 11v5.5M14 11v5.5"/></svg>
          </div>
          <h2 class="wc-title">{{ $t('settings.webCredentials.confirm.title') }}</h2>
          <p class="wc-sub">{{ $t('settings.webCredentials.confirm.subtitle') }}</p>
          <div class="wc-fields">
            <div class="wc-field">
              <span class="wc-label">{{ $t('settings.webCredentials.confirm.site') }}</span>
              <span class="wc-value">{{ confirming.origin }}</span>
            </div>
            <div class="wc-field">
              <span class="wc-label">{{ $t('settings.webCredentials.confirm.username') }}</span>
              <span class="wc-value">{{ confirming.username }}</span>
            </div>
          </div>
          <p v-if="removeError" class="wc-error" role="alert">{{ removeError }}</p>
          <div class="wc-actions">
            <button ref="cancelButton" type="button" class="wc-cancel" :disabled="removing" @click="closeConfirm">
              {{ $t('settings.webCredentials.confirm.cancel') }}
            </button>
            <button type="button" class="wc-confirm" data-testid="web-credentials-confirm-delete" :disabled="removing" @click="remove">
              {{ removing ? $t('settings.webCredentials.confirm.verifying') : $t('settings.webCredentials.confirm.delete') }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.wc { display: flex; flex-direction: column; gap: 14px; }
.wc-intro { margin: 0; font-size: var(--font-row-desc); color: var(--text-secondary); }
.wc-group {
  list-style: none;
  margin: 0;
  padding: 0;
  border-radius: 14px;
  background: var(--bg-muted);
}
.wc-empty { padding: 16px; font-size: var(--font-row-desc); color: var(--text-secondary); }
.wc-row { display: flex; align-items: center; gap: 12px; padding: 10px 14px; }
.wc-row + .wc-row { border-top: 1px solid var(--border-default); margin: 0 12px; padding-left: 2px; padding-right: 2px; }
.wc-icon {
  width: 34px;
  height: 34px;
  flex: none;
  border-radius: 9px;
  background: var(--bg-base);
  color: var(--text-secondary);
  display: flex;
  align-items: center;
  justify-content: center;
}
.wc-cell { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.wc-site { font-size: 14px; font-weight: 600; color: var(--text-primary); overflow-wrap: anywhere; }
.wc-user { font-size: 13px; color: var(--text-secondary); overflow-wrap: anywhere; }
.wc-risk {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 20px;
  padding: 0 8px;
  border-radius: 10px;
  background: var(--bg-base);
  color: var(--text-secondary);
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}
.wc-risk--high { background: var(--danger-subtle); color: var(--danger-fg); }
.wc-when { font-size: 12px; color: var(--text-secondary); white-space: nowrap; }
.wc-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.wc-filter { display: flex; flex-wrap: wrap; gap: 8px; min-width: 0; }
.wc-chip {
  height: 30px;
  padding: 0 14px;
  border-radius: 15px;
  border: 0;
  background: var(--bg-muted);
  color: var(--text-primary);
  font-family: inherit;
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
}
.wc-chip:hover { background: var(--bg-hover); }
.wc-chip--on,
.wc-chip--on:hover { background: var(--accent-emphasis); color: var(--text-on-emphasis); }
.wc-add {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 14px;
  border-radius: 15px;
  border: 0;
  background: var(--accent-emphasis);
  color: var(--text-on-emphasis);
  font-family: inherit;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}
.wc-add:disabled { opacity: 0.45; cursor: default; }
.wc-edit, .wc-delete {
  flex: none;
  height: 30px;
  padding: 0 14px;
  border-radius: 15px;
  border: 0;
  background: var(--bg-base);
  color: var(--danger-fg);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}
.wc-edit { color: var(--text-primary); }
.wc-edit:hover:not(:disabled) { background: var(--bg-hover); }
.wc-delete:hover:not(:disabled) { background: var(--danger-subtle); }
.wc-edit:disabled, .wc-delete:disabled { opacity: 0.45; cursor: default; }

.wc-scrim {
  position: fixed;
  inset: 0;
  /* Above the Settings dialog, like its own confirmations; below the window controls. */
  z-index: calc(var(--z-modal) + 130);
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(0, 0, 0, 0.28);
  /* Teleported to <body>: take the app font, not the browser default. */
  font-family: var(--font-ui);
}
.wc-panel {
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
.wc-close {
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
.wc-panel-icon {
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
.wc-title { margin: 0; font-size: 19px; font-weight: 700; line-height: 1.35; }
.wc-sub { margin: 2px 0 20px; font-size: 15px; color: var(--text-secondary); }
.wc-fields { border-radius: 14px; background: var(--bg-muted); text-align: left; }
.wc-field { display: flex; flex-direction: column; gap: 3px; padding: 9px 14px 10px; }
.wc-field + .wc-field { border-top: 1px solid var(--border-default); margin: 0 12px; padding-left: 2px; padding-right: 2px; }
.wc-label { font-size: 12px; font-weight: 600; color: var(--text-secondary); }
.wc-value { font-size: 15px; overflow-wrap: anywhere; }
.wc-error { margin: 12px 4px 0; font-size: 13px; color: var(--danger-fg); text-align: left; }
.wc-actions { display: flex; gap: 10px; margin-top: 16px; }
.wc-actions button { font-family: inherit; flex: 1; height: 42px; border-radius: 21px; border: 0; font-size: 15px; font-weight: 600; cursor: pointer; }
.wc-actions button:disabled { opacity: 0.6; cursor: default; }
.wc-cancel { background: var(--bg-muted); color: var(--text-primary); }
.wc-confirm { background: var(--danger-emphasis); color: var(--text-on-emphasis); }
.wc button:focus-visible, .wc-scrim button:focus-visible { outline: 2px solid var(--accent-focus, var(--accent-fg)); outline-offset: 2px; }
</style>
