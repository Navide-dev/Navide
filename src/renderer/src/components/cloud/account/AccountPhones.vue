<script setup lang="ts">
// The phones page of the signed-in account window.
//
// The phone app's own section (adding a phone, the trusted phones) is passed
// in through the default slot and sits above everything here, unchanged. Below
// it is the one switch this page owns: whether agents may build widgets for
// the phone's home screen. It is a UI setting — only an explicit `false` turns
// it off, so a machine that never touched it keeps the default, on.
import { onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { onSettingsChanged, settingsGet, settingsSet } from '@navide/plugin-ui/shared'
import LimitNotice from './LimitNotice.vue'
import type { DeviceLimits } from './types'

const WIDGETS_KEY = 'agentTeam.agentWidgets.enabled'

withDefaults(
  defineProps<{
    /** Widgets the phone currently holds; null until that number is known here. */
    widgetCount?: number | null
    /** Signed in again and the widget keys wait for the saved recovery code. */
    needsRecoveryCode?: boolean
    /** The server's caps; the heading shows this account's phones against it. */
    limits?: DeviceLimits | null
  }>(),
  { widgetCount: null, needsRecoveryCode: false, limits: null },
)
const emit = defineEmits<{ (e: 'enter-recovery-code'): void }>()

const emit = defineEmits<{
  (e: 'enter-recovery'): void
}>()

const { t } = useI18n()

const readEnabled = (): boolean => settingsGet<boolean>(WIDGETS_KEY, true) !== false
const enabled = ref(readEnabled())

function toggleWidgets(): void {
  enabled.value = !enabled.value
  settingsSet(WIDGETS_KEY, enabled.value)
}

// Another window (or an agent through settings) can flip it while this is open.
const stopSync = onSettingsChanged((keys) => {
  if (keys.includes(WIDGETS_KEY)) enabled.value = readEnabled()
})
onUnmounted(stopSync)
</script>

<template>
  <div class="acct-page">
    <h1 class="page-title">
      {{ t('account.nav.phones') }}
      <span v-if="limits?.phones" class="page-cap" data-page-cap>{{ t('account.limits.mine-phones', { ...limits.phones }) }}</span>
    </h1>
    <LimitNotice
      v-if="limits?.phones && limits.phones.used >= limits.phones.max"
      kind="phones"
      :pair="limits.phones"
      where="page"
    />
    <div v-if="needsRecoveryCode" class="ph-recover" data-recovery-hint>
      <span class="ph-recover-dot" aria-hidden="true"></span>
      <p class="ph-recover-text">
        <b>{{ t('account.recovery-hint.title') }}</b>　{{ t('account.recovery-hint.body') }}
      </p>
      <button type="button" class="btn primary" data-act="enter-recovery-code" @click="emit('enter-recovery-code')">
        {{ t('account.recovery-hint.action') }}
      </button>
    </div>
    <slot />

    <h2 class="ph-title">{{ t('account.widgets.title') }}</h2>
    <div class="ph-card">
      <div class="ph-row">
        <div class="ph-grow">
          <div id="ph-widgets-label" class="ph-t">{{ t('account.widgets.toggle') }}</div>
          <div class="ph-d">{{ t('account.widgets.toggle-body') }}</div>
        </div>
        <button
          type="button"
          role="switch"
          class="ph-switch"
          :class="{ off: !enabled }"
          :aria-checked="enabled"
          aria-labelledby="ph-widgets-label"
          data-widgets-switch
          @click="toggleWidgets"
        ></button>
      </div>
      <div v-if="widgetCount !== null" class="ph-row" data-widget-count>
        <div class="ph-d ph-count">{{ t('account.widgets.count', { count: widgetCount }, widgetCount) }}</div>
      </div>
      <!-- Always here, not only when something is wrong: someone who has just
           reinstalled comes looking for it before anything has failed. -->
      <div class="ph-row" data-recovery-entry>
        <div class="ph-grow">
          <div class="ph-t">{{ t('account.recovery.entry-title') }}</div>
          <div class="ph-d">{{ t('account.recovery.entry-body') }}</div>
        </div>
        <button type="button" class="btn ghost small" data-act="enter-recovery" @click="emit('enter-recovery')">
          {{ t('account.recovery.entry-button') }}
        </button>
      </div>
    </div>
    <p v-if="!enabled" class="ph-note" role="status" data-widgets-off>
      {{ widgetCount !== null
        ? t('account.widgets.off-note-count', { count: widgetCount }, widgetCount)
        : t('account.widgets.off-note') }}
    </p>
  </div>
</template>

<style scoped>
.ph-title { margin: 18px 0 8px; font-size: 11.5px; font-weight: 600; color: var(--text-secondary); }
.ph-card { border: 1px solid var(--border-muted); border-radius: var(--radius-md); background: var(--bg-base); }
.ph-row { display: flex; align-items: center; gap: 12px; padding: 12px 14px; border-top: 1px solid var(--border-muted); }
.ph-row:first-child { border-top: none; }
.ph-grow { flex: 1; min-width: 0; }
.ph-t { font-size: 13px; font-weight: 600; color: var(--text-bright); }
.ph-d { margin-top: 2px; font-size: 12px; line-height: 1.5; color: var(--text-secondary); }
.ph-count { margin-top: 0; }
.ph-switch {
  position: relative; flex: none; width: 34px; height: 20px; padding: 0;
  border: 0; border-radius: 999px; background: var(--accent-fg); cursor: pointer;
}
.ph-switch::after {
  content: ''; position: absolute; top: 2px; left: 16px; width: 16px; height: 16px;
  border-radius: 50%; background: var(--text-on-emphasis); box-shadow: 0 1px 2px var(--shadow-overlay);
  transition: left var(--motion-fast, 120ms) var(--ease-out, ease-out);
}
.ph-switch.off { background: var(--bg-muted); }
.ph-switch.off::after { left: 2px; }
.ph-switch:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: 2px; }
.ph-note {
  margin: 10px 0 0; padding: 8px 12px; border-radius: var(--radius-sm);
  background: var(--attention-subtle); color: var(--text-primary); font-size: 12px;
}
.ph-recover {
  display: flex; align-items: center; gap: 12px; margin: 0 0 16px; padding: 12px 14px;
  border: 1px solid color-mix(in srgb, var(--attention-fg) 55%, transparent); border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--attention-fg) 7%, var(--bg-base));
}
.ph-recover-dot { width: 8px; height: 8px; flex: none; border-radius: 50%; background: var(--attention-fg); }
.ph-recover-text { flex: 1; margin: 0; font-size: 12.5px; color: var(--text-secondary); line-height: 1.5; }
.ph-recover-text b { color: var(--text-bright); }
</style>
