<script setup lang="ts">
// Entering the saved recovery code, so this computer can update the phone's
// widgets again (a new computer, a reinstall, a lost key file). The parent
// sends the code and owns the answer; this asks for it, and keeps what was
// typed when the answer is "wrong" so a typo can be fixed in place.
import { computed, nextTick, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { normalizeRecoveryCode } from './format'

const CODE_LENGTH = 24

const props = defineProps<{
  /** An i18n key for the line under the field; '' for none. */
  error: string
  busy: boolean
}>()
const emit = defineEmits<{
  (e: 'cancel'): void
  (e: 'submit', code: string): void
}>()

const { t } = useI18n()
const typed = ref('')
const field = ref<HTMLInputElement | null>(null)
const clean = computed(() => normalizeRecoveryCode(typed.value))
const complete = computed(() => clean.value.length === CODE_LENGTH)
/** The shape of a code, not a word: six groups of four. */
const placeholder = Array.from({ length: CODE_LENGTH / 4 }, () => 'XXXX').join(' ')

function submit(): void {
  if (complete.value && !props.busy) emit('submit', clean.value)
}

onMounted(() => { void nextTick(() => field.value?.focus()) })
</script>

<template>
  <div class="rc-ov">
    <div class="rc-dlg" role="dialog" aria-modal="true" aria-labelledby="rc-title" data-recovery-dialog>
      <form class="rc-body" @submit.prevent="submit">
        <div id="rc-title" class="rc-head">
          <span class="rc-ic" aria-hidden="true">⚿</span>{{ t('account.recovery.dialog-title') }}
        </div>
        <p class="rc-lead">{{ t('account.recovery.dialog-body') }}</p>
        <input
          ref="field"
          v-model="typed"
          class="rc-input"
          :class="{ bad: !!error }"
          :placeholder="placeholder"
          :aria-invalid="!!error"
          :aria-describedby="error ? 'rc-err' : undefined"
          autocomplete="off"
          autocapitalize="characters"
          spellcheck="false"
          data-recovery-input
        />
        <p v-if="error" id="rc-err" class="rc-err" role="alert" data-recovery-error>{{ t(error) }}</p>
      </form>
      <div class="rc-foot">
        <button type="button" class="btn ghost" data-act="cancel" @click="emit('cancel')">
          {{ t('account.recovery.dialog-cancel') }}
        </button>
        <button type="button" class="btn" data-act="submit" :disabled="!complete || busy" @click="submit">
          {{ t('account.recovery.dialog-confirm') }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* Same frame as the remove dialog: over the account window, not the app. */
.rc-ov {
  position: absolute; inset: 0; z-index: 40;
  display: flex; align-items: center; justify-content: center;
  background: color-mix(in srgb, var(--bg-base) 35%, transparent);
  backdrop-filter: blur(3px);
}
.rc-dlg {
  width: min(400px, calc(100% - 32px));
  overflow: hidden; border-radius: var(--radius-lg);
  border-top: 3px solid var(--accent-fg);
  background: var(--bg-base); box-shadow: var(--shadow-modal);
}
.rc-body { padding: 18px 20px 14px; }
.rc-head { display: flex; align-items: center; gap: 12px; font-size: 14px; font-weight: 600; color: var(--text-bright); }
.rc-ic {
  width: 32px; height: 32px; flex: none; display: grid; place-items: center; border-radius: 50%;
  background: color-mix(in srgb, var(--success-fg) 12%, transparent); color: var(--success-fg);
}
.rc-lead { margin: 10px 0 10px 44px; font-size: 12.5px; line-height: 1.6; color: var(--text-primary); }
.rc-input {
  display: block; width: calc(100% - 44px); margin-left: 44px; box-sizing: border-box;
  padding: 7px 10px; border: 1px solid var(--border-default); border-radius: var(--radius-sm);
  background: var(--bg-base); color: var(--text-primary);
  font-family: var(--font-mono, ui-monospace, monospace); font-size: 13px; letter-spacing: 0.06em;
}
.rc-input:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: 1px; }
.rc-input.bad { border-color: var(--danger-fg); }
.rc-err { margin: 6px 0 0 44px; font-size: 12px; color: var(--danger-fg); }
.rc-foot {
  display: flex; justify-content: flex-end; gap: 8px; padding: 12px 20px;
  background: var(--bg-subtle); border-top: 1px solid var(--border-muted);
}
</style>
