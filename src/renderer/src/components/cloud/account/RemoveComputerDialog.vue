<script setup lang="ts">
// Removing a computer from the account: a confirmation that says what it
// costs, then the three steps it takes, drawn from whatever state the parent
// reports. The dialog does none of the work itself — `confirm` asks for it to
// start, and `done` says every step has finished.
//
// Removing another computer takes the account password. The field keeps what
// was typed when the server refuses it, so a typo is fixed rather than retyped.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { RemoveError, RemoveStepState } from './types'

const props = withDefaults(
  defineProps<{
    deviceName: string
    /** `confirm` asks; `progress` shows the steps running. */
    phase: 'confirm' | 'progress'
    /** Sign that machine out, tell the other machines and phones, make a new
     *  recovery code — in that order. */
    steps?: [RemoveStepState, RemoveStepState, RemoveStepState]
    /** Why the server refused the last try; '' before any. */
    error?: RemoveError
  }>(),
  { steps: () => ['todo', 'todo', 'todo'], error: '' },
)
const emit = defineEmits<{
  (e: 'cancel'): void
  (e: 'confirm', password: string): void
  (e: 'done'): void
  (e: 'set-password'): void
}>()

const password = ref('')
const noPassword = computed(() => props.error === 'no-password')
const canConfirm = computed(() => !noPassword.value && password.value.length > 0)
const errorText = computed(() => {
  if (props.error === 'wrong-password') return t('account.remove.err-password')
  if (props.error === 'rate-limited') return t('account.remove.err-rate-limited')
  return ''
})
function confirm(): void {
  if (canConfirm.value) emit('confirm', password.value)
}

const { t } = useI18n()

const stepLabels = computed(() => [
  t('account.remove.step-signout', { device: props.deviceName }),
  t('account.remove.step-update'),
  t('account.remove.step-new-code'),
])

const finished = computed(() => props.phase === 'progress' && props.steps.every((s) => s === 'done'))
watch(finished, (now) => { if (now) emit('done') }, { immediate: true })
</script>

<template>
  <div class="rm-ov">
    <div
      v-if="phase === 'confirm'"
      class="rm-dlg danger"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="rm-title"
      data-remove-confirm
    >
      <div class="rm-body">
        <div id="rm-title" class="rm-head">
          <span class="rm-ic" aria-hidden="true">⊗</span>{{ t('account.remove.title', { device: deviceName }) }}
        </div>
        <ul class="rm-effects">
          <li>{{ t('account.remove.effect-signout') }}</li>
          <li>{{ t('account.remove.effect-widgets') }}</li>
          <li>{{ t('account.remove.effect-new-code') }}</li>
        </ul>
        <p class="rm-note">{{ t('account.remove.lost-note') }}</p>
        <!-- An account with no password cannot confirm here: it is told how
             to set one, and what setting it does to its other machines. -->
        <div v-if="noPassword" class="rm-nopw" data-remove-no-password>
          <p class="rm-nopw-text">{{ t('account.remove.no-password') }}</p>
          <p class="rm-nopw-text">{{ t('account.remove.no-password-effect') }}</p>
          <button type="button" class="btn ghost small" data-act="set-password" @click="emit('set-password')">
            {{ t('account.remove.set-password') }}
          </button>
        </div>
        <div v-else class="rm-pw">
          <label class="rm-pw-lbl" for="rm-password">{{ t('account.remove.password') }}</label>
          <input
            id="rm-password"
            v-model="password"
            class="rm-pw-in"
            :class="{ bad: !!errorText }"
            type="password"
            autocomplete="current-password"
            spellcheck="false"
            :placeholder="t('account.remove.password-placeholder')"
            :aria-invalid="!!errorText"
            :aria-describedby="errorText ? 'rm-pw-err' : undefined"
            data-remove-password
            @keyup.enter="confirm"
          />
          <p v-if="errorText" id="rm-pw-err" class="rm-err" role="alert" data-remove-error>{{ errorText }}</p>
        </div>
      </div>
      <div class="rm-foot">
        <button type="button" class="btn ghost rm-text" data-act="cancel" @click="emit('cancel')">
          {{ t('account.remove.cancel') }}
        </button>
        <button type="button" class="btn rm-go" data-act="confirm" :disabled="!canConfirm" @click="confirm">
          {{ t('account.remove.confirm') }}
        </button>
      </div>
    </div>
    <div
      v-else
      class="rm-dlg"
      role="dialog"
      aria-modal="true"
      aria-labelledby="rm-title"
      aria-busy="true"
      data-remove-progress
    >
      <div class="rm-body">
        <div id="rm-title" class="rm-head">
          <span class="rm-ic ok" aria-hidden="true">▭</span>{{ t('account.remove.progress-title', { device: deviceName }) }}
        </div>
        <ul class="rm-steps">
          <li v-for="(label, i) in stepLabels" :key="i" :class="steps[i]" :data-step="steps[i]">
            <span class="rm-s" aria-hidden="true">
              <template v-if="steps[i] === 'done'">✓</template>
              <span v-else-if="steps[i] === 'now'" class="rm-spin"></span>
              <template v-else>○</template>
            </span>
            {{ label }}
          </li>
        </ul>
        <p class="rm-note">{{ t('account.remove.keep-open') }}</p>
      </div>
      <div class="rm-foot">
        <button type="button" class="btn ghost" disabled>{{ t('account.remove.removing') }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* Over the account window, not the whole app: the question is about it. */
.rm-ov {
  position: absolute; inset: 0; z-index: 40;
  display: flex; align-items: center; justify-content: center;
  background: color-mix(in srgb, var(--bg-base) 35%, transparent);
  backdrop-filter: blur(3px);
}
.rm-dlg {
  width: min(400px, calc(100% - 32px));
  overflow: hidden; border-radius: var(--radius-lg);
  border-top: 3px solid var(--accent-fg);
  background: var(--bg-base); box-shadow: var(--shadow-modal);
}
.rm-dlg.danger { border-top-color: var(--danger-fg); }
.rm-body { padding: 18px 20px 14px; }
.rm-head { display: flex; align-items: center; gap: 12px; font-size: 14px; font-weight: 600; color: var(--text-bright); }
.rm-ic {
  width: 32px; height: 32px; flex: none; display: grid; place-items: center; border-radius: 50%;
  background: var(--danger-subtle); color: var(--danger-fg);
}
.rm-ic.ok { background: color-mix(in srgb, var(--success-fg) 12%, transparent); color: var(--success-fg); }
.rm-effects { margin: 12px 0 8px 44px; padding: 0 0 0 16px; font-size: 12.5px; color: var(--text-primary); }
.rm-effects li { margin: 3px 0; }
.rm-note { margin: 0 0 0 44px; font-size: 12px; color: var(--text-secondary); }
.rm-foot {
  display: flex; justify-content: flex-end; gap: 8px; padding: 12px 20px;
  background: var(--bg-subtle); border-top: 1px solid var(--border-muted);
}
.btn.rm-go { background: var(--danger-fg); border-color: var(--danger-fg); color: var(--text-on-emphasis); }
.btn.rm-go:disabled { opacity: 0.45; }
.rm-pw { margin: 12px 0 0 44px; }
.rm-pw-lbl { display: block; margin-bottom: 6px; font-size: 12px; color: var(--text-primary); }
.rm-pw-in {
  display: block; width: 100%; box-sizing: border-box; padding: 6px 10px;
  font: inherit; font-size: 12.5px; color: var(--text-bright);
  background: var(--bg-base); border: 1px solid var(--border-default); border-radius: var(--radius-md);
}
.rm-pw-in.bad { border-color: var(--danger-fg); }
.rm-err { margin: 6px 0 0; font-size: 12px; color: var(--danger-fg); }
.rm-nopw {
  margin: 12px 0 0 44px; padding: 10px 12px; border-radius: var(--radius-md);
  border: 1px solid color-mix(in srgb, var(--attention-fg) 55%, transparent);
  background: color-mix(in srgb, var(--attention-fg) 7%, var(--bg-base));
  font-size: 12.5px; color: var(--text-primary);
}
.rm-nopw-text { margin: 0 0 4px; }
.rm-nopw .btn { margin-top: 4px; }
/* Cancel is plain text, as in the mockup; the hover still marks it as a button. */
.rm-foot .btn.rm-text, .rm-foot .btn.rm-text:hover { border-color: transparent; }
.rm-steps { list-style: none; margin: 14px 0 10px 44px; padding: 0; font-size: 12.5px; color: var(--text-primary); }
.rm-steps li { display: flex; align-items: center; gap: 10px; margin: 6px 0; }
.rm-s { width: 14px; flex: none; text-align: center; font-size: 12px; }
.rm-steps .done .rm-s { color: var(--success-fg); }
.rm-steps .now { font-weight: 600; }
.rm-steps .now .rm-s { color: var(--accent-fg); }
.rm-steps .todo { color: var(--text-muted); }
.rm-spin {
  display: inline-block; width: 11px; height: 11px; border-radius: 50%;
  border: 2px solid var(--accent-muted); border-top-color: var(--accent-fg);
  animation: rm-spin 0.9s linear infinite;
}
@keyframes rm-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .rm-spin { animation: none; } }
</style>
