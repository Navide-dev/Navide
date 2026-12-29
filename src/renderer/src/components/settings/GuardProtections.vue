<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import type { useBackend } from '../../composables/useBackend'
import { useGuard } from '../../composables/useGuard'
import { usePluginInventory } from '../../composables/usePluginInventory'
import SettingsSection from './SettingsSection.vue'
import SettingsCard from './SettingsCard.vue'
import ToggleSwitch from './ToggleSwitch.vue'

/**
 * The protections under Guard's master switch, each adjustable on its own and
 * grouped by when they matter: the dangerous-command check and the switches
 * below, each plugin's network limit, and each webhook trigger's "Run
 * unattended". They grey out while the master is off; their own settings are
 * kept.
 */
const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send' | 'on' | 'status'>
  busy: boolean
}>()
const emit = defineEmits<{ run: [op: () => Promise<{ ok: boolean; error?: string }>] }>()

const { t } = useI18n()
const store = useGuard(props.backend)

/** The backend's guard.<name>_enabled switches, by the group they are shown in. */
const SWITCHES = { acting: ['recheck'], project: ['git', 'review'], outgoing: ['mask'] } as const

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
    if (!store.enabled.value) return
    confirming.value = { id, ticked: false }
    return
  }
  emit('run', () => setUnattended(id, false))
}

watch(store.enabled, (on) => {
  if (!on) confirming.value = null
})

onMounted(() => {
  void refreshInstalled().catch(() => undefined)
  void refreshTriggers()
})
</script>

<template>
  <div class="gp" data-testid="guard-protections">
    <!-- With the master off, what it covers greys out and keeps its own settings. -->
    <div :class="{ 'gd-off': !store.enabled.value }" :inert="!store.enabled.value || undefined" data-testid="guard-under-master">
    <SettingsSection :label="t('guard.group.acting')">
      <SettingsCard>
        <div class="gd-item" data-testid="guard-commands-row">
          <div class="gd-item-text">
            <span class="gd-item-name" v-truncate>{{ t('guard.commands.title') }}</span>
            <span class="gd-item-meta">{{ t(store.commandsEnabled.value ? 'guard.commands.desc' : 'guard.commands.off') }}</span>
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
        <div v-for="name in SWITCHES.acting" :key="name" class="gd-item" data-testid="guard-switch-row" :data-switch="name">
          <div class="gd-item-text">
            <span class="gd-item-name" v-truncate>{{ t(`guard.${name}.title`) }}</span>
            <span class="gd-item-meta">{{ t(`guard.${name}.${store.switchOn(name) ? 'desc' : 'off'}`) }}</span>
          </div>
          <ToggleSwitch
            data-testid="guard-switch-toggle"
            :model-value="store.switchOn(name)"
            :disabled="busy || !store.available.value"
            :aria-label="t(`guard.${name}.title`)"
            @update:model-value="(v: boolean) => emit('run', () => store.setSwitch(name, v))"
          />
        </div>
      </SettingsCard>
    </SettingsSection>

    <SettingsSection :label="t('guard.group.project')">
      <SettingsCard>
        <div v-for="name in SWITCHES.project" :key="name" class="gd-item" data-testid="guard-switch-row" :data-switch="name">
          <div class="gd-item-text">
            <span class="gd-item-name" v-truncate>{{ t(`guard.${name}.title`) }}</span>
            <span class="gd-item-meta">{{ t(`guard.${name}.${store.switchOn(name) ? 'desc' : 'off'}`) }}</span>
          </div>
          <ToggleSwitch
            data-testid="guard-switch-toggle"
            :model-value="store.switchOn(name)"
            :disabled="busy || !store.available.value"
            :aria-label="t(`guard.${name}.title`)"
            @update:model-value="(v: boolean) => emit('run', () => store.setSwitch(name, v))"
          />
        </div>
      </SettingsCard>
    </SettingsSection>

    <SettingsSection :label="t('guard.group.outgoing')">
      <SettingsCard>
        <div v-for="name in SWITCHES.outgoing" :key="name" class="gd-item" data-testid="guard-switch-row" :data-switch="name">
          <div class="gd-item-text">
            <span class="gd-item-name" v-truncate>{{ t(`guard.${name}.title`) }}</span>
            <span class="gd-item-meta">{{ t(`guard.${name}.${store.switchOn(name) ? 'desc' : 'off'}`) }}</span>
          </div>
          <ToggleSwitch
            data-testid="guard-switch-toggle"
            :model-value="store.switchOn(name)"
            :disabled="busy || !store.available.value"
            :aria-label="t(`guard.${name}.title`)"
            @update:model-value="(v: boolean) => emit('run', () => store.setSwitch(name, v))"
          />
        </div>
        <div v-for="p in plugins" :key="p.id" class="gd-item" data-testid="guard-network-row" :data-plugin="p.id">
          <div class="gd-item-text">
            <span class="gd-item-name" v-truncate>{{ t('guard.network.row', { name: pluginName(p.id) }) }}</span>
            <span class="gd-item-meta">{{ t('guard.network.desc') }}</span>
          </div>
          <ToggleSwitch
            data-testid="guard-network-toggle"
            :model-value="!!p.networkStrict"
            :disabled="busy"
            :aria-label="t('guard.network.row', { name: pluginName(p.id) })"
            @update:model-value="(v: boolean) => emit('run', () => setNetworkStrict(p.id, v))"
          />
        </div>
      </SettingsCard>
    </SettingsSection>
    </div>

    <SettingsSection :label="t('guard.webhooks.title')">
      <template #label-note><span class="gp-note" data-testid="guard-unattended-note">{{ t('guard.webhooks.badge') }}</span></template>
      <p v-if="!unattendedSupported" class="gd-hint">{{ t('webhooks.unattended.unsupported') }}</p>
      <SettingsCard>
        <template v-for="tr in triggers" :key="tr.id">
          <!-- Work a trigger starts runs with no checks while the master is off, so
               one that is on can still be turned off; turning one on needs Guard. -->
          <div
            class="gd-item"
            :class="{ 'gd-off': !store.enabled.value && !tr.unattended }"
            :inert="(!store.enabled.value && !tr.unattended) || undefined"
            data-testid="guard-unattended-row"
            :data-trigger="tr.id"
          >
            <div class="gd-item-text">
              <span class="gd-item-name" v-truncate>{{ tr.name }}</span>
              <span v-if="tr.unattended" class="gd-item-meta">{{ t(store.enabled.value && !store.commandsEnabled.value ? 'guard.webhooks.unchecked' : 'guard.webhooks.desc') }}</span>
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
.gd-off { opacity: 0.45; }
/* On the section label's line, without its capitals. */
.gp-note { margin-left: 8px; font-weight: 400; text-transform: none; letter-spacing: normal; color: var(--attention-fg); }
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
