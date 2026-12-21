<script setup lang="ts">
// A new recovery code, shown once: copy it, save it as a text file or print
// it, then prove it was kept by typing its last four characters.
//
// Confirming only reports up. Whether the code counts as saved is decided by
// whoever handed it over, so nothing here talks to the backend.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { normalizeRecoveryCode } from './format'

const props = defineProps<{ code: string }>()
const emit = defineEmits<{
  /** The last four characters were typed back correctly; `last4` is them
   *  as normalized, for `agent_widgets.recovery.confirm {last4}`. */
  (e: 'confirm', last4: string): void
}>()

const { t } = useI18n()

/** The code without its print spacing, in the case it is shown in. */
const bare = computed(() => props.code.toUpperCase().replace(/[\s-]+/g, ''))
/** Groups of four, three to a line, the way it is read aloud or copied out. */
const lines = computed(() => {
  const groups = bare.value.match(/.{1,4}/g) ?? []
  const out: string[] = []
  for (let i = 0; i < groups.length; i += 3) out.push(groups.slice(i, i + 3).join(' '))
  return out
})
const printable = computed(() => lines.value.join('\n'))

const typed = ref('')
const typedClean = computed(() => normalizeRecoveryCode(typed.value))
const ready = computed(() => typedClean.value.length === 4)
const mismatch = ref(false)
watch(typed, () => { mismatch.value = false })

function confirm(): void {
  if (!ready.value) return
  if (typedClean.value === normalizeRecoveryCode(bare.value).slice(-4)) emit('confirm', typedClean.value)
  else mismatch.value = true
}

const copied = ref(false)
async function copyCode(): Promise<void> {
  try {
    await navigator.clipboard?.writeText(printable.value)
    copied.value = true
    window.setTimeout(() => { copied.value = false }, 1500)
  } catch {
    /* the code is on screen and selectable either way */
  }
}

function fileText(): string {
  return `${t('account.recovery.file-heading')}\n\n${printable.value}\n`
}

function downloadCode(): void {
  const url = URL.createObjectURL(new Blob([fileText()], { type: 'text/plain;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'navide-recovery-code.txt'
  link.click()
  URL.revokeObjectURL(url)
}

/** Print the code alone, not the window around it: a frame holding only the
 *  heading and the code, printed and then thrown away. */
function printCode(): void {
  const frame = document.createElement('iframe')
  frame.setAttribute('aria-hidden', 'true')
  frame.style.cssText = 'position:fixed;width:0;height:0;border:0;visibility:hidden'
  document.body.appendChild(frame)
  const doc = frame.contentDocument
  const win = frame.contentWindow
  if (doc && win) {
    const heading = doc.createElement('h1')
    heading.textContent = t('account.recovery.file-heading')
    const body = doc.createElement('pre')
    body.textContent = printable.value
    body.style.cssText = 'font: 600 20px/1.8 ui-monospace, Menlo, monospace; letter-spacing: 2px'
    doc.body.append(heading, body)
    win.focus()
    win.print()
  }
  frame.remove()
}
</script>

<template>
  <div class="rc" data-recovery>
    <h3>{{ t('account.recovery.title') }}</h3>
    <p>{{ t('account.recovery.body') }}</p>
    <div class="rc-code" data-recovery-code>
      <span v-for="line in lines" :key="line" class="rc-line">{{ line }}</span>
    </div>
    <div class="rc-acts">
      <button type="button" class="btn ghost small" data-act="copy" @click="copyCode">
        {{ copied ? t('account.recovery.copied') : t('account.recovery.copy') }}
      </button>
      <button type="button" class="btn ghost small" data-act="download" @click="downloadCode">
        {{ t('account.recovery.download') }}
      </button>
      <button type="button" class="btn ghost small" data-act="print" @click="printCode">
        {{ t('account.recovery.print') }}
      </button>
    </div>
    <label class="rc-conf" for="rc-last4">{{ t('account.recovery.confirm-label') }}</label>
    <div class="rc-row">
      <input
        id="rc-last4"
        v-model="typed"
        class="rc-last4"
        type="text"
        maxlength="9"
        autocomplete="off"
        spellcheck="false"
        :placeholder="t('account.recovery.placeholder')"
        @keyup.enter="confirm"
      />
      <button type="button" class="btn small" data-act="confirm" :disabled="!ready" @click="confirm">
        {{ t('account.recovery.confirm') }}
      </button>
    </div>
    <p v-if="mismatch" class="rc-mismatch" role="alert">{{ t('account.recovery.mismatch') }}</p>
  </div>
</template>

<style scoped>
/* Amber: something to do, not something wrong. */
.rc {
  margin: 12px 0; padding: 14px 16px;
  border: 1px solid color-mix(in srgb, var(--attention-fg) 55%, transparent);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--attention-fg) 9%, var(--bg-base));
}
.rc h3 { margin: 0 0 4px; font-size: 13.5px; font-weight: 600; color: var(--text-bright); }
.rc p { margin: 0 0 10px; font-size: 12px; color: var(--text-primary); }
.rc-code {
  display: flex; flex-direction: column; align-items: center;
  padding: 10px 0; border: 1px dashed var(--border-strong); border-radius: var(--radius-sm);
  background: var(--bg-base); color: var(--text-bright);
  font-family: var(--font-mono, ui-monospace, monospace); font-size: 17px; font-weight: 600;
  letter-spacing: 2px; line-height: 1.8; user-select: text;
}
.rc-acts { display: flex; justify-content: center; gap: 8px; margin: 10px 0 12px; }
.rc-conf { display: block; margin-bottom: 6px; font-size: 12px; color: var(--text-secondary); }
.rc-row { display: flex; gap: 8px; }
.rc-last4 { width: 110px; font-family: var(--font-mono, ui-monospace, monospace); letter-spacing: 2px; }
.rc .rc-mismatch { margin: 6px 0 0; font-size: 11.5px; color: var(--danger-fg); }
</style>
