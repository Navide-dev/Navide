<script setup lang="ts">
// What importing a settings bundle removes and replaces, asked before anything
// is written. Not notify.confirm: Enter answers yes there, and it holds one
// paragraph only.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useDialogFocus } from '../composables/useDialogFocus'
import type { BundleImportPreview, BundleImportSection } from '../lib/settingsBundleImport'
import { revealInvisibleText, revealUnsafeLineText } from '../../../shared/pluginAgentTools'

const props = defineProps<{
  preview: BundleImportPreview
  /** The file also carries analyzer, AI chat or appearance settings. */
  otherSettings: boolean
  /** Asked again because the settings changed since the last answer. */
  changed: boolean
}>()
const emit = defineEmits<{ answer: [confirmed: boolean] }>()

const { t, locale } = useI18n()

// The file's author wrote the names: invisible and direction-changing
// characters are shown, not applied.
function list(items: string[]): string {
  return items.map(revealInvisibleText).join(/^(zh|ja)/.test(locale.value) ? '、' : ', ')
}

const SECTIONS: BundleImportSection[] = ['roles', 'pipelines', 'mcp']

function lines(names: BundleImportPreview['removed'], cleared = false): string[] {
  return SECTIONS.flatMap((section) => {
    const items = names[section] ?? []
    if (!items.length) return []
    if (section === 'mcp' && cleared) {
      return [t('settings.management.import-confirm.mcp-all', { count: items.length, items: list(items) })]
    }
    return [t(`settings.management.import-confirm.${section}`, { items: list(items) })]
  })
}

const removed = computed(() => lines(props.preview.removed, props.preview.mcp_cleared))
const replaced = computed(() => lines(props.preview.replaced))
const refill = computed(() => list(props.preview.keys_to_fill.map(({ server, key }) => `${server} (${key})`)))

// Commands and addresses come from the file: a line break in one must not look
// like a line of this dialog.
const incoming = computed(() => props.preview.mcp_incoming.map(({ name, command, url, fields }) =>
  revealUnsafeLineText(`${name}${/^(zh|ja)/.test(locale.value) ? '：' : ': '}${command || url}${fields.length ? ` (${list(fields)})` : ''}`)))
const incomingRuns = computed(() => props.preview.mcp_incoming.some(({ command }) => command))
const incomingNamesOnly = computed(() => props.preview.mcp_incoming.some(({ fields }) => fields.length))
const analyzer = computed(() => [
  ...props.preview.analyzer.programs.map((path) =>
    t('settings.management.import-confirm.analyzer-program', { path: revealUnsafeLineText(path) })),
  ...(props.preview.analyzer.url
    ? [t('settings.management.import-confirm.analyzer-url', { url: revealUnsafeLineText(props.preview.analyzer.url) })]
    : []),
])

// Esc is a no, and must not reach Settings behind the dialog.
function onKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape') return
  event.preventDefault()
  event.stopPropagation()
  emit('answer', false)
}
onMounted(() => window.addEventListener('keydown', onKeydown, true))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown, true))

// Focus starts on Cancel: what an import removes does not come back.
const card = ref<HTMLElement | null>(null)
const cancelButton = ref<HTMLButtonElement | null>(null)
useDialogFocus(card, () => cancelButton.value)
</script>

<template>
  <div class="import-confirm nv-dialog-scrim" @click.self="emit('answer', false)">
    <div
      ref="card"
      class="nv-dialog nv-dialog--standard"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="import-confirm-title"
      aria-describedby="import-confirm-desc"
      tabindex="-1"
      :lang="locale"
    >
      <div class="nv-dialog-head">
        <div class="nv-dialog-heading">
          <h4 id="import-confirm-title" class="nv-dialog-title">{{ $t('settings.management.import-confirm.title') }}</h4>
        </div>
      </div>
      <div id="import-confirm-desc" class="nv-dialog-body import-confirm-body">
        <p v-if="changed" class="import-confirm-changed" data-testid="import-confirm-changed">{{ $t('settings.management.import-confirm.changed') }}</p>
        <p>{{ $t('settings.management.import-confirm.intro') }}</p>
        <section v-if="removed.length" data-testid="import-confirm-removed">
          <h5>{{ $t('settings.management.import-confirm.removed') }}</h5>
          <p v-for="line in removed" :key="line">{{ line }}</p>
          <p v-if="preview.mcp_sync" class="import-confirm-sync" data-testid="import-confirm-sync">{{ $t('settings.management.import-confirm.sync-kept') }}</p>
        </section>
        <section v-if="replaced.length" data-testid="import-confirm-replaced">
          <h5>{{ $t('settings.management.import-confirm.replaced') }}</h5>
          <p v-for="line in replaced" :key="line">{{ line }}</p>
        </section>
        <section v-if="refill" data-testid="import-confirm-refill">
          <h5>{{ $t('settings.management.import-confirm.refill') }}</h5>
          <p>{{ refill }}</p>
        </section>
        <section v-if="preview.mcp_turned_on.length" data-testid="import-confirm-turned-on">
          <h5>{{ $t('settings.management.import-confirm.turned-on') }}</h5>
          <p>{{ list(preview.mcp_turned_on) }}</p>
        </section>
        <section v-if="incoming.length" data-testid="import-confirm-incoming">
          <h5>{{ $t('settings.management.import-confirm.incoming') }}</h5>
          <p v-for="line in incoming" :key="line">{{ line }}</p>
          <p v-if="incomingRuns" class="import-confirm-sync" data-testid="import-confirm-incoming-runs">{{ $t('settings.management.import-confirm.incoming-runs') }}</p>
          <p v-if="incomingNamesOnly" class="import-confirm-sync" data-testid="import-confirm-incoming-names">{{ $t('settings.management.import-confirm.incoming-names') }}</p>
          <p class="import-confirm-sync" data-testid="import-confirm-incoming-trust">{{ $t('settings.management.import-confirm.incoming-trust') }}</p>
        </section>
        <section v-if="analyzer.length" data-testid="import-confirm-analyzer">
          <p v-for="(line, i) in analyzer" :key="i">{{ line }}</p>
        </section>
        <p v-if="!removed.length && !replaced.length && !refill" data-testid="import-confirm-none">{{ $t('settings.management.import-confirm.none') }}</p>
        <p v-if="otherSettings" data-testid="import-confirm-other">{{ $t('settings.management.import-confirm.other') }}</p>
      </div>
      <div class="nv-dialog-actions">
        <button ref="cancelButton" class="import-confirm-cancel nv-btn" @click="emit('answer', false)">
          {{ $t('settings.management.import-confirm.cancel') }}
        </button>
        <button class="import-confirm-ok nv-btn nv-btn--danger" @click="emit('answer', true)">
          {{ $t('settings.management.import-confirm.ok') }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* semantic.css styles the scrim's look only; each dialog places its own. */
.import-confirm {
  position: fixed;
  inset: 0;
  /* Above Settings and its search results (120-131). */
  z-index: calc(var(--z-modal) + 160);
  display: flex;
  align-items: center;
  justify-content: center;
}
.import-confirm-body {
  /* No heading icon here, so the text lines up with the title. */
  padding-left: var(--space-5);
}
.import-confirm-body section {
  margin: 0 0 var(--space-3);
}
.import-confirm-body h5 {
  margin: 0 0 2px;
  font-size: var(--font-sm);
  font-weight: 600;
  color: var(--text-bright);
}
.import-confirm-body section p {
  margin: 0;
  overflow-wrap: anywhere;
}
.import-confirm-body section p.import-confirm-sync {
  margin-top: 2px;
  color: var(--text-secondary);
}
.import-confirm-changed {
  font-weight: 600;
}
</style>
