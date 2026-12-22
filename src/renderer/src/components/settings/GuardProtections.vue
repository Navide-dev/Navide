<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import type { useBackend } from '../../composables/useBackend'
import { useGuard } from '../../composables/useGuard'
import { usePluginInventory } from '../../composables/usePluginInventory'
import SettingsSection from './SettingsSection.vue'
import SettingsCard from './SettingsCard.vue'
import ToggleSwitch from './ToggleSwitch.vue'

/**
 * The protections under Guard's master switch, each adjustable on its own:
 * the dangerous-command check, each plugin's "Only allow declared network
 * hosts", and each webhook trigger's "Run unattended". The page greys them
 * out while the master is off; their own settings are kept.
 */
const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send' | 'on' | 'status'>
  busy: boolean
}>()
const emit = defineEmits<{ run: [op: () => Promise<{ ok: boolean; error?: string }>] }>()

const { t } = useI18n()
const store = useGuard(props.backend)

// ── Plugins' network ─────────────────────────────────────────────────────────
const { installed, refresh: refreshInstalled } = usePluginInventory()
const plugins = computed(() => installed.value.filter((p) => p.networkStrict !== undefined))

function pluginName(id: string): string {
  if (id === 'navide.git') return t('settings.extensions.bundledGit')
  if (id === 'navide.browser') return t('settings.extensions.bundledBrowser')
  return id
}

async function setNetworkStrict(id: string, strict: boolean): Promise<{ ok: boolean; error?: string }> {
  const api = window.agentTeam?.plugins
  if (!api?.setNetworkStrict) return { ok: false }
  try {
    await api.setNetworkStrict(id, strict)
    await refreshInstalled()
    return { ok: true }
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : String(err) }
  }
}

// ── Webhook triggers run unattended ──────────────────────────────────────────
interface TriggerRow { id: string; name: string; unattended: boolean }
const triggers = ref<TriggerRow[]>([])
const unattendedSupported = ref(true)
const confirming = ref<{ id: string; ticked: boolean } | null>(null)

async function refreshTriggers(): Promise<{ ok: boolean; error?: string }> {
  try {
    const resp = await props.backend.send<{ triggers?: TriggerRow[]; unattended_supported?: boolean }>('webhook.status', {})
    if (!resp.ok || !resp.payload) return { ok: false, error: resp.error?.message }
    triggers.value = (resp.payload.triggers ?? []).map((tr) => ({ id: tr.id, name: tr.name, unattended: !!tr.unattended }))
    unattendedSupported.value = resp.payload.unattended_supported !== false
    return { ok: true }
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : String(err) }
  }
}

async function setUnattended(id: string, unattended: boolean): Promise<{ ok: boolean; error?: string }> {
  try {
    const resp = await props.backend.send<Record<string, unknown>>('webhook.trigger.set_unattended', { id, unattended })
    if (!resp.ok) return { ok: false, error: resp.error?.message }
    if (unattended) confirming.value = null
    return refreshTriggers()
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : String(err) }
  }
}

function toggleUnattended(id: string, on: boolean): void {
  // Turning it on asks first, as the trigger's own options did.
  if (on) {
    confirming.value = { id, ticked: false }
    return
  }
  emit('run', () => setUnattended(id, false))
}

onMounted(() => {
  void refreshInstalled().catch(() => undefined)
  void refreshTriggers()
})
</script>

<template>
  <div class="gp" data-testid="guard-protections">
    <!-- The row names the check; a heading above it would only repeat it. -->
    <SettingsSection>
      <SettingsCard>
        <div class="gd-item" data-testid="guard-commands-row">
          <div class="gd-item-text">
            <span class="gd-item-name" v-truncate>{{ t('guard.commands.title') }}</span>
            <span class="gd-item-meta">{{ t('guard.commands.desc') }}</span>
          </div>
          <ToggleSwitch
            data-testid="guard-commands-toggle"
            :model-value="store.commandsEnabled.value"
            :disabled="busy || !store.available.value"
            :aria-label="t('guard.commands.title')"
            @update:model-value="(v: boolean) => emit('run', () => store.setCommandsEnabled(v))"
          />
        </div>
        <slot name="counts" />
        <!-- Part of the command check: it does nothing while that is off. -->
        <div class="gd-item" data-testid="guard-skills-row">
          <div class="gd-item-text">
            <span class="gd-item-name" v-truncate>{{ t('guard.skills.title') }}</span>
            <span class="gd-item-meta">{{ t('guard.skills.desc') }}</span>
          </div>
          <ToggleSwitch
            data-testid="guard-skills-toggle"
            :model-value="store.skillChecksEnabled.value"
            :disabled="busy || !store.available.value || !store.commandsEnabled.value"
            :aria-label="t('guard.skills.title')"
            @update:model-value="(v: boolean) => emit('run', () => store.setSkillChecksEnabled(v))"
          />
        </div>
      </SettingsCard>
    </SettingsSection>

    <SettingsSection :label="t('guard.network.title')">
      <p class="gd-hint">{{ t('guard.network.hint') }}</p>
      <SettingsCard>
        <div v-for="p in plugins" :key="p.id" class="gd-item" data-testid="guard-network-row" :data-plugin="p.id">
          <div class="gd-item-text">
            <span class="gd-item-name" v-truncate>{{ pluginName(p.id) }}</span>
            <span class="gd-item-meta">{{ t('settings.extensions.networkStrict') }}</span>
          </div>
          <ToggleSwitch
            data-testid="guard-network-toggle"
            :model-value="!!p.networkStrict"
            :disabled="busy"
            :aria-label="`${pluginName(p.id)} — ${t('settings.extensions.networkStrict')}`"
            @update:model-value="(v: boolean) => emit('run', () => setNetworkStrict(p.id, v))"
          />
        </div>
        <div v-if="!plugins.length" class="gd-item gd-empty">{{ t('guard.network.empty') }}</div>
      </SettingsCard>
    </SettingsSection>

    <SettingsSection :label="t('guard.webhooks.title')">
      <p class="gd-hint">{{ unattendedSupported ? t('guard.webhooks.hint') : t('webhooks.unattended.unsupported') }}</p>
      <SettingsCard>
        <template v-for="tr in triggers" :key="tr.id">
          <div class="gd-item" data-testid="guard-unattended-row" :data-trigger="tr.id">
            <div class="gd-item-text">
              <span class="gd-item-name" v-truncate>{{ tr.name }}</span>
              <span class="gd-item-meta">{{ t('webhooks.unattended.title') }}</span>
            </div>
            <ToggleSwitch
              data-testid="guard-unattended-toggle"
              :model-value="tr.unattended || confirming?.id === tr.id"
              :disabled="busy || !unattendedSupported"
              :aria-label="`${tr.name} — ${t('webhooks.unattended.title')}`"
              @update:model-value="(v: boolean) => toggleUnattended(tr.id, v)"
            />
          </div>
          <div v-if="confirming?.id === tr.id" class="gp-disclose" data-testid="guard-unattended-disclose">
            <strong>{{ t('webhooks.unattended.confirmTitle') }}</strong>
            <ul>
              <li>{{ t('webhooks.unattended.skips') }}</li>
              <li>{{ t('webhooks.unattended.external') }}</li>
              <li>{{ t('webhooks.unattended.scripts') }}</li>
              <li>{{ t('webhooks.unattended.hook') }}</li>
            </ul>
            <label class="gd-check">
              <input v-model="confirming.ticked" type="checkbox" data-testid="guard-unattended-tick" />
              <span>{{ t('webhooks.unattended.tick') }}</span>
            </label>
            <div class="gp-actions">
              <button type="button" class="nv-btn nv-btn--sm" @click="confirming = null">{{ t('webhooks.cancel') }}</button>
              <button
                type="button"
                class="nv-btn nv-btn--sm nv-btn--primary"
                data-testid="guard-unattended-confirm"
                :disabled="busy || !confirming.ticked"
                @click="emit('run', () => setUnattended(tr.id, true))"
              >{{ t('webhooks.turnOn') }}</button>
            </div>
          </div>
        </template>
        <div v-if="!triggers.length" class="gd-item gd-empty">{{ t('guard.webhooks.empty') }}</div>
      </SettingsCard>
      <p class="gd-hint gd-footnote">{{ t('webhooks.unattended.guardOff') }}</p>
    </SettingsSection>
  </div>
</template>

<style scoped>
.gd-hint { margin: 0 0 8px; font-size: var(--font-row-desc); color: var(--text-secondary); line-height: 1.5; }
.gd-footnote { margin: 8px 0 0; }
.gd-item { display: flex; align-items: center; gap: 10px; padding: 8px var(--space-row-x); }
.gd-empty { font-size: var(--font-xs); color: var(--text-secondary); }
.gd-item-text { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1px; }
.gd-item-name { min-width: 0; font-size: var(--font-xs); font-weight: 600; color: var(--text-primary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.gd-item-meta { font-size: var(--font-xs); color: var(--text-secondary); overflow-wrap: anywhere; }
.gd-check { display: inline-flex; align-items: center; gap: 6px; font-size: var(--font-xs); color: var(--text-primary); }
.gp-disclose { padding: 8px var(--space-row-x) 12px; font-size: var(--font-xs); color: var(--text-primary); }
.gp-disclose ul { margin: 6px 0 8px; padding-left: 18px; color: var(--text-secondary); }
.gp-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px; }
</style>
