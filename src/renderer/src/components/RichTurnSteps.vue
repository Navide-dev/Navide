<script setup lang="ts">
// A turn's steps in the Formatted view — what Terminal shows between the
// prompt and the final reply: the agent's words mid-turn, each tool it called
// (name, a one-line summary, the full input on request) with its output
// (folded by default, errors marked, long output clipped), and attached
// images as the placeholders the terminal prints. A long turn renders its
// latest STEPS_WINDOW items first, and folded bodies are not rendered at all.
// Once the turn has ended its steps fold into one line that counts them, a
// failed call left out in the open; a click shows the list again.
// Mid-turn words go back to the parent through the #text slot, so they share
// the reply's styles, link handling and copy buttons.
import { computed, inject, reactive, ref, watchEffect } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { renderMarkdown, type RenderedMarkdown, type RichStep } from '../lib/richTurns'
import { STEPS_WINDOW, clipOutput, firstLine, groupSteps, inputText, stepsSummary, toolSummary } from '../lib/richSteps'
import RichLinkText from './RichLinkText.vue'
import { richTurnsKey } from '../composables/useRichTurns'

const props = defineProps<{
  steps: readonly RichStep[]
  /** Earliest steps the turn left out (RichTurn.stepsDropped). */
  dropped?: number
  /** The turn is still running: a call with no output yet is in progress. */
  live?: boolean
  /** A quit cut the turn off: folded, its last call with no output stays in
   *  view, where it stopped. */
  cutOff?: boolean
}>()
defineSlots<{ text(props: { out: RenderedMarkdown; at: number }): unknown }>()
const { t } = useI18n()

// Mid-turn words by their text, module-wide so a step seen once — in this
// turn, a re-render, or after switching views back — is never rendered again.
const MD_CACHE_MAX = 1000
const mdCache = new Map<string, RenderedMarkdown>()
function markdown(text: string): RenderedMarkdown {
  const copy = t('pane.rich.copy')
  const key = `${copy}\0${text}`
  let out = mdCache.get(key)
  if (out) {
    mdCache.delete(key)
  } else {
    out = renderMarkdown(text, { copy })
    while (mdCache.size >= MD_CACHE_MAX) mdCache.delete(mdCache.keys().next().value as string)
  }
  mdCache.set(key, out)
  return out
}

const items = computed(() => groupSteps(props.steps))
const unfolded = ref(false)
const folded = computed(() => !props.live && !unfolded.value && items.value.length > 0)
const summary = computed(() => {
  const s = stepsSummary(items.value)
  const parts = [t('pane.rich.steps.summary.total', s.total)]
  if (s.read) parts.push(t('pane.rich.steps.summary.read', s.read))
  if (s.changed) parts.push(t('pane.rich.steps.summary.changed', s.changed))
  if (s.commands) parts.push(t('pane.rich.steps.summary.commands', s.commands))
  return parts.join(' · ')
})
const showAll = ref(false)
const hidden = computed(() => (showAll.value || folded.value ? 0 : Math.max(0, items.value.length - STEPS_WINDOW)))
const shown = computed(() => {
  if (folded.value) {
    const list = items.value
    const last = list[list.length - 1]
    const stopped = props.cutOff && last?.kind === 'tool' && last.call && !last.result ? last : undefined
    return list.filter((item) => item === stopped || (item.kind === 'tool' && item.result?.is_error))
  }
  return hidden.value ? items.value.slice(hidden.value) : items.value
})

// Attached images: a thumbnail when the log named or carried the file, read
// on this machine through the backend; the label alone otherwise, as before.
const store = inject(richTurnsKey, null)
const thumbs = reactive(new Map<string, string>())
watchEffect(() => {
  for (const item of shown.value) {
    const path = item.kind === 'image' ? item.path : undefined
    if (!path || !store || thumbs.has(path)) continue
    thumbs.set(path, '')
    void store.imageUrl(path).then((url) => thumbs.set(path, url))
  }
})

// What the user opened, by item key: a call's input, a result, its full text.
const openInput = reactive(new Set<string>())
const openOutput = reactive(new Set<string>())
const fullOutput = reactive(new Set<string>())
function toggle(set: Set<string>, key: string): void {
  if (set.has(key)) set.delete(key)
  else set.add(key)
}
</script>

<template>
  <div class="rich-steps" data-testid="rich-steps">
    <button
      v-if="!live && items.length"
      type="button"
      class="rich-steps-summary"
      data-testid="rich-steps-summary"
      data-copy-skip
      :aria-expanded="!folded"
      @click="unfolded = !unfolded"
    >
      <span class="rich-tool-caret" :class="{ open: !folded }" aria-hidden="true">›</span>
      <span v-truncate class="rich-steps-summary-text">{{ summary }}</span>
    </button>
    <p v-if="dropped && !folded" class="rich-steps-note" data-testid="rich-steps-dropped" data-copy-skip>{{ t('pane.rich.steps.dropped') }}</p>
    <button
      v-if="hidden"
      type="button"
      class="rich-steps-more"
      data-testid="rich-steps-earlier"
      @click="showAll = true"
    >{{ t('pane.rich.steps.show-earlier', { count: hidden }) }}</button>
    <template v-for="item in shown" :key="item.key">
      <div v-if="item.kind === 'text'" class="rich-step rich-step-words">
        <slot name="text" :out="markdown(item.step.text)" :at="item.at" />
        <p v-if="item.step.truncated" class="rich-step-cut" data-copy-skip>{{ t('pane.rich.steps.cut') }}</p>
      </div>
      <div v-else-if="item.kind === 'image'" class="rich-step rich-step-image" data-testid="rich-step-image">
        <img
          v-if="item.path && thumbs.get(item.path)"
          class="rich-step-thumb"
          :src="thumbs.get(item.path)"
          :alt="item.label"
          data-testid="rich-step-thumb"
          data-copy-skip
        />
        <span v-else class="rich-step-image-icon" aria-hidden="true" data-copy-skip>▣</span>
        <span>{{ item.label }}</span>
        <span class="rich-step-dim" data-copy-skip>{{ t('pane.rich.steps.image') }}</span>
      </div>
      <div
        v-else
        class="rich-step rich-tool"
        :class="{ 'is-error': item.result?.is_error, 'is-running': live && item.call && !item.result }"
        data-testid="rich-tool"
        :data-step-call="item.callAt"
        :data-step-result="item.resultAt"
      >
        <button
          v-if="item.call"
          type="button"
          class="rich-tool-head"
          data-testid="rich-tool-call"
          :aria-expanded="openInput.has(item.key)"
          :title="openInput.has(item.key) ? t('pane.rich.steps.hide-input') : t('pane.rich.steps.show-input')"
          @click="toggle(openInput, item.key)"
        >
          <span class="rich-tool-caret" :class="{ open: openInput.has(item.key) }" aria-hidden="true">›</span>
          <span class="rich-tool-name">{{ item.call.name || t('pane.rich.steps.tool') }}</span>
          <span v-truncate class="rich-tool-summary"><RichLinkText :text="toolSummary(item.call.input)" /></span>
          <span v-if="live && !item.result" class="rich-tool-running" data-testid="rich-tool-running">{{ t('pane.rich.steps.running') }}</span>
        </button>
        <div v-if="item.call && openInput.has(item.key)" class="rich-tool-body" data-testid="rich-tool-input">
          <div class="rich-tool-label" data-copy-skip>{{ t('pane.rich.steps.input') }}</div>
          <pre class="rich-tool-pre" data-step-raw="input"><RichLinkText :text="inputText(item.call.input)" /></pre>
          <p v-if="item.call.truncated" class="rich-step-cut" data-copy-skip>{{ t('pane.rich.steps.cut') }}</p>
        </div>
        <!-- Nothing readable came back: say so, with nothing to open. -->
        <div
          v-if="item.result && !item.result.output.trim()"
          class="rich-tool-result-head is-empty"
          data-testid="rich-tool-result"
        >
          <span class="rich-tool-label">{{ item.result.is_error ? t('pane.rich.steps.error') : t('pane.rich.steps.output') }}</span>
          <span v-truncate class="rich-tool-summary">{{ t('pane.rich.steps.no-output') }}</span>
        </div>
        <template v-else-if="item.result">
          <button
            type="button"
            class="rich-tool-result-head"
            data-testid="rich-tool-result"
            :aria-expanded="openOutput.has(item.key)"
            @click="toggle(openOutput, item.key)"
          >
            <span class="rich-tool-caret" :class="{ open: openOutput.has(item.key) }" aria-hidden="true">›</span>
            <span class="rich-tool-label">{{ item.result.is_error ? t('pane.rich.steps.error') : t('pane.rich.steps.output') }}</span>
            <span v-truncate class="rich-tool-summary">{{ firstLine(item.result.output) || t('pane.rich.steps.no-output') }}</span>
          </button>
          <div v-if="openOutput.has(item.key)" class="rich-tool-body" data-testid="rich-tool-output">
            <pre class="rich-tool-pre" data-step-raw="output"><RichLinkText :text="fullOutput.has(item.key) ? item.result.output : clipOutput(item.result.output).text" /></pre>
            <button
              v-if="clipOutput(item.result.output).clipped"
              type="button"
              class="rich-steps-more"
              data-testid="rich-tool-output-all"
              @click="toggle(fullOutput, item.key)"
            >{{ fullOutput.has(item.key) ? t('pane.rich.steps.show-less') : t('pane.rich.steps.show-all') }}</button>
            <p
              v-if="item.result.truncated && (fullOutput.has(item.key) || !clipOutput(item.result.output).clipped)"
              class="rich-step-cut"
              data-copy-skip
            >{{ t('pane.rich.steps.cut') }}</p>
          </div>
        </template>
      </div>
    </template>
  </div>
</template>

<style scoped>
.rich-steps {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 10px;
}
/* The view's own words: never part of a selection (richCopyText skips them too). */
.rich-steps [data-copy-skip] { user-select: none; }
.rich-steps-note,
.rich-step-cut {
  margin: 0;
  color: var(--text-secondary);
  font-size: var(--font-xs);
}
.rich-steps-note {
  padding: 4px 10px;
  border: 1px dashed var(--border-default);
  border-radius: var(--radius-sm);
}
.rich-steps-more {
  align-self: flex-start;
  height: 22px;
  margin-top: 4px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  background: var(--bg-elevated);
  color: var(--text-secondary);
  font-size: var(--font-2xs);
  padding: 0 8px;
  cursor: pointer;
}
.rich-steps-summary {
  display: flex;
  align-items: baseline;
  gap: 8px;
  align-self: flex-start;
  max-width: 100%;
  padding: 2px 6px;
  border: none;
  border-radius: var(--radius-xs);
  background: none;
  color: var(--text-secondary);
  font: inherit;
  font-size: var(--font-xs);
  text-align: left;
  cursor: pointer;
}
.rich-steps-summary:hover { background: var(--bg-muted); color: var(--text-primary); }
.rich-steps-summary:focus-visible { outline: 1px solid var(--accent-focus); outline-offset: -1px; }
.rich-steps-summary-text {
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.rich-steps-more:hover { border-color: var(--accent-focus); color: var(--text-primary); }
.rich-step-words {
  padding-left: 10px;
  border-left: 2px solid var(--border-muted);
  color: var(--text-secondary);
}
.rich-step-image {
  display: inline-flex;
  align-self: flex-start;
  align-items: center;
  gap: 6px;
  padding: 2px 8px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  background: var(--bg-subtle);
  font-size: var(--font-xs);
}
.rich-step-image-icon { color: var(--accent-fg); }
.rich-step-thumb {
  display: block;
  max-width: 160px;
  max-height: 96px;
  border-radius: var(--radius-xs);
  object-fit: contain;
}
.rich-step-dim { color: var(--text-secondary); }
.rich-tool {
  border: 1px solid var(--border-muted);
  border-left: 3px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  overflow: hidden;
}
.rich-tool.is-running { border-left-color: var(--accent-focus); }
.rich-tool.is-error {
  border-color: var(--danger-muted);
  border-left-color: var(--danger-fg);
  background: var(--danger-subtle);
}
.rich-tool-head,
.rich-tool-result-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  width: 100%;
  min-width: 0;
  padding: 4px 10px;
  border: none;
  background: none;
  color: var(--text-primary);
  font: inherit;
  font-size: var(--font-xs);
  text-align: left;
  cursor: pointer;
}
.rich-tool-result-head { border-top: 1px solid var(--border-muted); color: var(--text-secondary); }
.rich-tool-head:hover,
.rich-tool-result-head:hover { background: var(--bg-muted); }
.rich-tool-result-head.is-empty { cursor: default; background: none; }
.rich-tool-head:focus-visible,
.rich-tool-result-head:focus-visible { outline: 1px solid var(--accent-focus); outline-offset: -1px; }
.rich-tool-caret {
  flex: none;
  display: inline-block;
  width: 8px;
  color: var(--text-secondary);
  transition: transform 0.12s;
}
.rich-tool-caret.open { transform: rotate(90deg); }
@media (prefers-reduced-motion: reduce) { .rich-tool-caret { transition: none; } }
.rich-tool-name {
  flex: none;
  font-family: var(--font-mono, ui-monospace, monospace);
  font-weight: 600;
  color: var(--accent-fg);
}
.rich-tool-summary {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-family: var(--font-mono, ui-monospace, monospace);
  color: var(--text-secondary);
}
.rich-tool-label {
  flex: none;
  font-size: var(--font-2xs);
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--text-secondary);
}
.rich-tool.is-error .rich-tool-result-head .rich-tool-label,
.rich-tool.is-error .rich-tool-result-head .rich-tool-summary { color: var(--danger-fg); }
.rich-tool-running {
  flex: none;
  font-size: var(--font-2xs);
  color: var(--accent-fg);
  animation: rich-tool-pulse 1.2s ease-in-out infinite;
}
@keyframes rich-tool-pulse { 50% { opacity: 0.45; } }
@media (prefers-reduced-motion: reduce) { .rich-tool-running { animation: none; } }
.rich-tool-body {
  padding: 4px 10px 8px;
  border-top: 1px solid var(--border-muted);
}
.rich-tool-pre {
  margin: 4px 0 0;
  max-height: 480px;
  overflow: auto;
  padding: 6px 8px;
  border-radius: var(--radius-xs);
  background: var(--bg-inset, var(--bg-base));
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: var(--font-xs);
  line-height: 1.45;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
