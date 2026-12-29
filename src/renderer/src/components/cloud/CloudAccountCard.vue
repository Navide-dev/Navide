<script setup lang="ts">
/**
 * 0.2.51: the top of the Navide Cloud page. One Navide Cloud account, signed
 * in once, covers every Navide cloud service listed here — sync and pairing,
 * the Marketplace developer account and publishing, the Registry, share
 * links. Signing in and out stays in the account window (the button opens
 * it); this card only reads the link status and the developer state, which
 * carry no token.
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { DeveloperPublicState } from '../../../../shared/marketplaceDeveloper'
import SettingsCard from '../settings/SettingsCard.vue'

export interface CloudAccountLink {
  state: string
  hasToken: boolean
  accountEmail?: string
  displayName?: string
}

const props = defineProps<{ status: CloudAccountLink | null }>()
const emit = defineEmits<{ (e: 'open-account'): void }>()
const { t } = useI18n()

type AccountState = 'loading' | 'signed-in' | 'offline' | 'reauth' | 'signed-out'
const accountState = computed<AccountState>(() => {
  const status = props.status
  // Not read yet is not signed out.
  if (!status) return 'loading'
  if (status.state === 'unconfigured' || !status.hasToken) return 'signed-out'
  if (status.state === 'unauthorized') return 'reauth'
  return status.state === 'connected' ? 'signed-in' : 'offline'
})
const who = computed(() => {
  const status = props.status
  if (!status) return ''
  const name = status.displayName?.trim() ?? ''
  const email = status.accountEmail?.trim() ?? ''
  return name && email && name !== email ? `${name} · ${email}` : name || email
})

const developer = ref<DeveloperPublicState | null>(null)
async function loadDeveloper(): Promise<void> {
  const api = window.agentTeam?.developer
  if (!api) return
  try {
    developer.value = await api.state()
  } catch { /* the row then reads as not turned on */ }
}
onMounted(() => void loadDeveloper())
// The main process follows a Cloud sign-in or sign-out in the background; re-read when the link changes.
watch(accountState, () => void loadDeveloper())

const developerLabel = computed(() => {
  const dev = developer.value
  if (dev?.signedIn.publisher) return t('settings.cloud.account.dev-publisher', { namespace: dev.namespace ?? '—' })
  if (dev?.signedIn.account) return t('settings.cloud.account.dev-account')
  if (dev?.reauthRequired) return t('identity.status.needs-login')
  if (accountState.value === 'loading') return t('settings.p2p.loading')
  return accountState.value === 'signed-out' ? t('settings.cloud.account.needs-sign-in') : t('settings.cloud.account.dev-pending')
})
const linkedLabel = computed(() => {
  if (accountState.value === 'loading') return t('settings.p2p.loading')
  return accountState.value === 'signed-out' ? t('settings.cloud.account.needs-sign-in') : t('settings.cloud.account.included')
})
const stateLabel = computed(() => {
  if (accountState.value === 'loading') return t('settings.p2p.loading')
  return accountState.value === 'reauth' ? t('identity.status.needs-login') : t(`settings.cloud.account.state-${accountState.value}`)
})
const services = computed(() => [
  { key: 'sync', label: t('settings.cloud.account.service-sync'), value: linkedLabel.value },
  { key: 'developer', label: t('settings.cloud.account.service-developer'), value: developerLabel.value },
  { key: 'registry', label: t('settings.cloud.account.service-registry'), value: linkedLabel.value },
  { key: 'share', label: t('settings.cloud.account.service-share'), value: linkedLabel.value },
])
const dotClass = computed(() => ({ loading: 'idle', 'signed-in': 'ok', offline: 'warn', reauth: 'err', 'signed-out': 'idle' })[accountState.value])
</script>

<template>
  <SettingsCard>
    <div class="cac" data-testid="cloud-account-card" :data-state="accountState">
      <div class="cac-head">
        <div class="cac-id">
          <h3 class="cac-title">{{ t('settings.cloud.account.title') }}</h3>
          <p class="cac-status">
            <span class="cac-dot" :class="dotClass"></span>
            <span data-testid="cloud-account-state">{{ stateLabel }}</span>
            <span v-if="who && accountState !== 'signed-out'" class="cac-who">{{ who }}</span>
          </p>
        </div>
        <button
          type="button"
          class="nv-btn nv-btn--sm"
          :class="{ 'nv-btn--primary': accountState === 'signed-out' || accountState === 'reauth' }"
          data-testid="cloud-account-open"
          @click="emit('open-account')"
        >
          {{ accountState === 'signed-out' || accountState === 'reauth' ? t('settings.cloud.account.sign-in') : t('settings.cloud.account.manage') }}
        </button>
      </div>
      <p class="cac-hint">{{ t('settings.cloud.account.hint') }}</p>
      <ul class="cac-services">
        <li v-for="row in services" :key="row.key" class="cac-row" :data-service="row.key">
          <span class="cac-name">{{ row.label }}</span>
          <span class="cac-value">{{ row.value }}</span>
        </li>
      </ul>
      <p class="cac-local">{{ t('settings.cloud.account.local-note') }}</p>
    </div>
  </SettingsCard>
</template>

<style scoped>
.cac { padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
.cac-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.cac-id { min-width: 0; }
.cac-title { margin: 0; font-size: var(--font-row-title, 13px); font-weight: 600; color: var(--text-primary); }
.cac-status { margin: 4px 0 0; display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; font-size: var(--font-row-desc); color: var(--text-primary); }
.cac-who { color: var(--text-secondary); word-break: break-all; }
.cac-dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
.cac-dot.ok { background: var(--success-fg); }
.cac-dot.err { background: var(--danger-fg); }
.cac-dot.warn { background: var(--attention-fg); }
.cac-dot.idle { background: var(--text-secondary); }
.cac-hint, .cac-local { margin: 0; font-size: var(--font-row-desc); color: var(--text-secondary); }
.cac-services { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 6px; }
.cac-row { display: flex; flex-direction: column; gap: 2px; padding: 8px 10px; border: 1px solid var(--border-subtle, var(--border)); border-radius: 6px; min-width: 0; }
.cac-name { font-size: var(--font-row-desc); font-weight: 600; color: var(--text-primary); }
.cac-value { font-size: var(--font-2xs, 11px); color: var(--text-secondary); word-break: break-word; }
</style>
