<script setup lang="ts">
// Settings › Local accounts: one read-only list of the credentials Navide
// keeps on this machine — CLI accounts, Git, chat bots, plugin secrets and
// webhook keys. Each row shows a name, a state and where the secret is kept,
// and links to the page that already manages it; nothing is edited here.
// No value is ever read: the backend's local_accounts.status answers names and
// states only, and the two main-process sources (Git, plugin secrets) are
// read through IPC that returns no value either (Git's last four characters
// are dropped here, not shown).
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { CLI_AGENT_SPECS } from '@navide/plugin-shell'
import SettingsNotice from './SettingsNotice.vue'
import SettingsSection from './SettingsSection.vue'
import SettingsCard from './SettingsCard.vue'
import SettingRow from './SettingRow.vue'
import type { useBackend } from '../../composables/useBackend'
import { channelPlatformLabel } from '../../platform/channels'

// Same rule as the backend (local_accounts._TOKEN_RUN): a field holding a run
// this long of token characters is a credential a source put in a name, and
// shows as empty instead.
const TOKEN_RUN = /[A-Za-z0-9_\-+/=:]{24,}/
function safeText(value: unknown): string {
  return typeof value === 'string' && !TOKEN_RUN.test(value) ? value.slice(0, 200) : ''
}

export type LocalAccountsTarget = 'accounts' | 'cli-accounts' | 'channels' | 'webhooks' | 'extensions'
export type StorageKind = 'keychain' | 'dpapi' | 'file' | 'safeStorage'

interface CliAccount { id: string; name: string; kind: 'login' | 'api-key'; email: string; signed_in: boolean }
interface Section { available: boolean }
export interface LocalAccountsStatus {
  cli: Section & { storage?: Record<string, StorageKind>; agents?: { agent: string; accounts: CliAccount[] }[] }
  bots: Section & { storage?: StorageKind; items?: { platform: string; account: string; name: string; enabled: boolean; state: string }[] }
  webhooks: Section & { storage?: StorageKind; triggers?: number; enabled?: number }
}

interface Row {
  key: string
  title: string
  detail: string
  state: 'ok' | 'off' | 'warn'
  stateText: string
  storage: StorageKind
}

const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send'>
}>()
const emit = defineEmits<{ open: [target: LocalAccountsTarget] }>()

const { t } = useI18n()
const status = ref<LocalAccountsStatus | null>(null)
const statusFailed = ref(false)
const git = ref<{ available: boolean; accounts: { id: string; label: string; host: string; username: string }[] } | null>(null)
const pluginSecrets = ref<{ id: string; count: number }[] | null>(null)

async function loadStatus(): Promise<void> {
  try {
    const resp = await props.backend.send<LocalAccountsStatus>('local_accounts.status', {})
    if (resp.ok && resp.payload) status.value = resp.payload
    else statusFailed.value = true
  } catch {
    statusFailed.value = true
  }
}

async function loadGit(): Promise<void> {
  const api = window.agentTeam?.gitAccounts
  if (!api) return
  try {
    const [avail, resp] = await Promise.all([api.isAvailable(), api.list()])
    git.value = {
      available: avail.ok ? avail.available ?? false : false,
      // Copy only the public names; tokenLast4 stays out of this page.
      accounts: (resp.accounts ?? []).map((a) => ({ id: a.id, label: safeText(a.label), host: safeText(a.host), username: safeText(a.username) })),
    }
  } catch {
    git.value = null
  }
}

async function loadPluginSecrets(): Promise<void> {
  const api = window.agentTeam?.plugins
  if (!api?.listInstalled || !api.secretCount) return
  try {
    const installed = await api.listInstalled()
    const counts = await Promise.all(installed.map(async (p) => ({ id: p.id, count: (await api.secretCount!(p.id)).count })))
    pluginSecrets.value = counts.filter((p) => p.count > 0).map((p) => ({ id: safeText(p.id), count: p.count }))
  } catch {
    pluginSecrets.value = null
  }
}

// Each source loads on its own, so a slow one does not hold up the rest.
onMounted(() => {
  void loadStatus()
  void loadGit()
  void loadPluginSecrets()
})

function agentLabel(agentKey: string): string {
  return CLI_AGENT_SPECS.find((s) => s.agentKey === agentKey)?.label ?? agentKey
}

const cliRows = computed<Row[]>(() => {
  const cli = status.value?.cli
  if (!cli?.available) return []
  return (cli.agents ?? []).flatMap(({ agent, accounts }) => accounts.map((a) => ({
    key: `cli:${agent}:${a.id}`,
    title: `${agentLabel(agent)} · ${safeText(a.name) || t('settings.localAccounts.cli.default')}`,
    detail: a.kind === 'api-key' ? t('settings.localAccounts.cli.apiKey') : safeText(a.email),
    state: a.signed_in ? 'ok' : 'warn',
    stateText: a.signed_in ? t('settings.localAccounts.state.signedIn') : t('settings.localAccounts.state.signedOut'),
    storage: cli.storage?.[agent] ?? 'file',
  } satisfies Row)))
})

const gitRows = computed<Row[]>(() => (git.value?.accounts ?? []).map((a) => ({
  key: `git:${a.id}`,
  title: a.label || a.host,
  detail: a.username && a.host ? `${a.username}@${a.host}` : a.host,
  state: 'ok',
  stateText: t('settings.localAccounts.state.saved'),
  storage: 'safeStorage',
})))

const botRows = computed<Row[]>(() => {
  const bots = status.value?.bots
  if (!bots?.available) return []
  return (bots.items ?? []).map((b) => ({
    key: `bot:${b.platform}:${b.account}`,
    title: [safeText(b.platform) && channelPlatformLabel(t, b.platform), safeText(b.name)].filter(Boolean).join(' · '),
    detail: '',
    state: b.state === 'connected' ? 'ok' : b.state === 'error' ? 'warn' : 'off',
    stateText: t(`settings.localAccounts.state.${b.state}`),
    storage: bots.storage ?? 'file',
  }))
})

const pluginRows = computed<Row[]>(() => (pluginSecrets.value ?? []).map((p) => ({
  key: `plugin:${p.id}`,
  title: p.id,
  detail: t('settings.localAccounts.plugins.count', { count: p.count }, p.count),
  state: 'ok',
  stateText: t('settings.localAccounts.state.saved'),
  storage: 'safeStorage',
})))

const webhookRows = computed<Row[]>(() => {
  const hooks = status.value?.webhooks
  if (!hooks?.available || !hooks.triggers) return []
  return [{
    key: 'webhooks',
    title: t('settings.localAccounts.webhooks.rowTitle'),
    detail: t('settings.localAccounts.webhooks.count', { count: hooks.triggers, enabled: hooks.enabled ?? 0 }, hooks.triggers),
    state: hooks.enabled ? 'ok' : 'off',
    stateText: hooks.enabled ? t('settings.localAccounts.state.enabled') : t('settings.localAccounts.state.disabled'),
    storage: hooks.storage ?? 'file',
  }]
})

const loading = computed(() => status.value === null && !statusFailed.value)

const groups = computed(() => [
  { id: 'cli', target: 'cli-accounts' as const, rows: cliRows.value, unavailable: statusFailed.value || status.value?.cli.available === false },
  { id: 'git', target: 'accounts' as const, rows: gitRows.value, unavailable: git.value === null || !git.value.available },
  { id: 'bots', target: 'channels' as const, rows: botRows.value, unavailable: statusFailed.value || status.value?.bots.available === false },
  { id: 'plugins', target: 'extensions' as const, rows: pluginRows.value, unavailable: pluginSecrets.value === null },
  { id: 'webhooks', target: 'webhooks' as const, rows: webhookRows.value, unavailable: statusFailed.value || status.value?.webhooks.available === false },
])

function storageText(kind: StorageKind): string {
  return t(`settings.localAccounts.storage.${kind}`)
}

function emptyText(group: { id: string; unavailable: boolean }): string {
  if (loading.value && group.id !== 'git' && group.id !== 'plugins') return t('settings.localAccounts.loading')
  return group.unavailable ? t('settings.localAccounts.unavailable') : t(`settings.localAccounts.${group.id}.empty`)
}
</script>

<template>
  <div class="local-accounts" data-testid="local-accounts">
    <SettingsNotice tone="info" :message="$t('settings.localAccounts.notice')" />
    <SettingsSection v-for="group in groups" :key="group.id" :label="$t(`settings.localAccounts.${group.id}.title`)" :data-local-accounts-group="group.id">
      <SettingsCard>
        <SettingRow v-for="row in group.rows" :key="row.key" :title="row.title" :description="row.detail || undefined">
          <template #control>
            <span class="la-storage">{{ storageText(row.storage) }}</span>
            <span class="la-state" :class="`la-state--${row.state}`">{{ row.stateText }}</span>
          </template>
        </SettingRow>
        <div v-if="!group.rows.length" class="la-empty">{{ emptyText(group) }}</div>
        <div class="la-footer">
          <button type="button" class="la-open" :data-local-accounts-open="group.target" @click="emit('open', group.target)">
            {{ $t(`settings.localAccounts.${group.id}.open`) }} →
          </button>
        </div>
      </SettingsCard>
    </SettingsSection>
  </div>
</template>

<style scoped>
.la-storage {
  font-size: var(--font-row-desc);
  color: var(--text-secondary);
  margin-right: 10px;
  white-space: nowrap;
}
.la-state {
  font-size: var(--font-row-desc);
  font-weight: 600;
  padding: 1px 8px;
  border-radius: 99px;
  white-space: nowrap;
  background: var(--bg-muted);
  color: var(--text-secondary);
}
.la-state--ok { color: var(--success-fg); }
.la-state--warn { color: var(--attention-fg); }
.la-empty {
  padding: 12px 16px;
  font-size: var(--font-row-desc);
  color: var(--text-secondary);
}
.la-open {
  border-radius: 5px;
  font-size: var(--font-xs);
  padding: 5px 10px;
  cursor: pointer;
  border: 1px solid var(--border-default);
  background: transparent;
  color: var(--text-primary);
  white-space: nowrap;
}
.la-open:hover { border-color: var(--border-strong); }
.la-footer {
  display: flex;
  justify-content: flex-end;
  padding: 6px 10px;
}
</style>
