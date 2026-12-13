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
import {
  STEPS_WINDOW, clipOutput, editDiff, firstLine, groupSteps, headSummary, inputText, stepsSummary, summaryLine, toolDisplayName, toolSummary,
  type EditDiff,
} from '../lib/richSteps'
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
// Edit, MultiEdit and Write cards: shown as removed and added lines; the
// cards switched back to the input as written, and new files shown whole.
const rawInput = reactive(new Set<string>())
const fullFile = reactive(new Set<string>())
const NEW_FILE_LINES = 8
const diffs = computed(() => {
  const out = new Map<string, EditDiff>()
  for (const item of shown.value) {
    if (item.kind !== 'tool' || !item.call) continue
    const diff = editDiff(item.call.name, item.call.input, item.call.truncated)
    if (diff) out.set(item.key, diff)
  }
  return out
})
function newFileLines(key: string, diff: EditDiff) {
  const lines = diff.parts[0]
  return fullFile.has(key) ? lines : lines.slice(0, NEW_FILE_LINES)
}
/** The header's one line: to-dos and questions in words, else the telling argument. */
function callSummary(input: string): string {
  const head = headSummary(input)
  if (!head) return toolSummary(input)
  const sep = t('pane.rich.steps.list-sep')
  if (head.kind === 'questions') return summaryLine(head.texts.join(sep))
  const items = head.items.map((i) => (i.active ? t('pane.rich.steps.todo-active', { text: i.text }) : i.text))
  return summaryLine(t('pane.rich.steps.todos', { count: head.items.length, items: items.join(sep) }, head.items.length))
}
// The tool card's icon, by the tool's name: read, edit, search, run, other.
const TOOL_ICONS: Record<string, string> = {
  Read: 'read',
  Edit: 'edit',
  Write: 'edit',
  MultiEdit: 'edit',
  Grep: 'search',
  Glob: 'search',
  Bash: 'exec',
}
function toolIcon(name: string | undefined): string {
  return (name && TOOL_ICONS[name]) || 'other'
}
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
        :data-tool="toolIcon(item.call?.name)"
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
          <span class="rich-tool-name">{{ item.call.name ? toolDisplayName(item.call.name) : t('pane.rich.steps.tool') }}</span>
          <span v-truncate class="rich-tool-summary"><RichLinkText :text="callSummary(item.call.input)" /></span>
          <span
            v-if="diffs.get(item.key)?.newFile"
            class="rich-diff-newfile"
            data-testid="rich-diff-stat"
            data-copy-skip
          >{{ t('pane.rich.steps.diff.new-file', { count: diffs.get(item.key)!.added }, diffs.get(item.key)!.added) }}</span>
          <span
            v-else-if="diffs.get(item.key)"
            class="rich-diff-stat"
            data-testid="rich-diff-stat"
            data-copy-skip
            :aria-label="t('pane.rich.steps.diff.stat', { added: diffs.get(item.key)!.added, removed: diffs.get(item.key)!.removed })"
          ><span class="rich-diff-added">+{{ diffs.get(item.key)!.added }}</span><span class="rich-diff-removed">−{{ diffs.get(item.key)!.removed }}</span></span>
          <span v-if="live && !item.result" class="rich-tool-running" data-testid="rich-tool-running">{{ t('pane.rich.steps.running') }}</span>
        </button>
        <div v-if="item.call && openInput.has(item.key)" class="rich-tool-body" data-testid="rich-tool-input">
          <div v-if="diffs.get(item.key)" class="rich-diff-bar" data-copy-skip>
            <div v-if="!rawInput.has(item.key)" class="rich-diff-spacer" />
            <div v-else class="rich-tool-label">{{ t('pane.rich.steps.input') }}</div>
            <div class="rich-diff-switch" role="group" :aria-label="t('pane.rich.steps.diff.switch')">
              <button
                type="button"
                data-testid="rich-diff-show-diff"
                :class="{ on: !rawInput.has(item.key) }"
                :aria-pressed="!rawInput.has(item.key)"
                @click="rawInput.delete(item.key)"
              >{{ t('pane.rich.steps.diff.view-diff') }}</button>
              <button
                type="button"
                data-testid="rich-diff-show-raw"
                :class="{ on: rawInput.has(item.key) }"
                :aria-pressed="rawInput.has(item.key)"
                @click="rawInput.add(item.key)"
              >{{ t('pane.rich.steps.diff.view-raw') }}</button>
            </div>
          </div>
          <div v-if="diffs.get(item.key) && !rawInput.has(item.key)" class="rich-diff" data-testid="rich-diff">
            <template v-if="diffs.get(item.key)!.newFile">
              <div
                v-for="(line, n) in newFileLines(item.key, diffs.get(item.key)!)"
                :key="n"
                class="rich-diff-row is-numbered"
                data-op="+"
              ><span class="rich-diff-num">{{ n + 1 }}</span><span class="rich-diff-op">+</span><span class="rich-diff-text">{{ line.text }}</span></div>
              <button
                v-if="diffs.get(item.key)!.parts[0].length > NEW_FILE_LINES"
                type="button"
                class="rich-diff-more"
                data-testid="rich-diff-more"
                @click="toggle(fullFile, item.key)"
              >{{ fullFile.has(item.key) ? t('pane.rich.steps.show-less') : t('pane.rich.steps.diff.show-rest', { count: diffs.get(item.key)!.parts[0].length - NEW_FILE_LINES }) }}</button>
            </template>
            <template v-else>
              <template v-for="(part, p) in diffs.get(item.key)!.parts" :key="p">
                <div v-if="diffs.get(item.key)!.parts.length > 1" class="rich-diff-part">{{ t('pane.rich.steps.diff.part', { n: p + 1 }) }}</div>
                <div
                  v-for="(line, n) in part"
                  :key="n"
                  class="rich-diff-row"
                  :data-op="line.op"
                ><span class="rich-diff-op">{{ line.op === '-' ? '−' : line.op === '+' ? '+' : '' }}</span><span class="rich-diff-text">{{ line.text }}</span></div>
              </template>
            </template>
          </div>
          <template v-else>
            <div v-if="!diffs.get(item.key)" class="rich-tool-label" data-copy-skip>{{ t('pane.rich.steps.input') }}</div>
            <pre class="rich-tool-pre" data-step-raw="input"><RichLinkText :text="inputText(item.call.input)" /></pre>
          </template>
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
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  align-self: flex-start;
  max-width: 100%;
  margin: 12px 0 4px;
  padding: 4px 12px 4px 8px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-pill);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font: inherit;
  font-size: var(--font-xs);
  text-align: left;
  cursor: pointer;
}
.rich-steps-summary:hover { background: var(--bg-muted); color: var(--text-primary); }
.rich-steps-summary:focus-visible { outline: var(--focus-ring-brand); outline-offset: 2px; }
.rich-steps-summary-text {
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.rich-steps-more:hover { border-color: var(--accent-focus); color: var(--text-primary); }
.rich-step-words {
  margin: 8px 0;
  color: var(--text-secondary);
  font-size: var(--font-md);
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
  position: relative;
  margin: 8px 0;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-md);
  background: var(--bg-base);
  overflow: hidden;
}
/* The state bar: a straight 3px strip the rounded corners clip, rather than a
   left border that bends around them. */
.rich-tool::before {
  content: '';
  position: absolute;
  top: 0;
  bottom: 0;
  left: 0;
  z-index: 1;
  width: 3px;
  background: var(--border-default);
  pointer-events: none;
}
.rich-tool.is-running::before { background: var(--accent-fg); }
.rich-tool.is-error::before { background: var(--danger-fg); }
.rich-tool.is-running {
  background-image: linear-gradient(90deg, transparent 0%, color-mix(in srgb, var(--accent-fg) 6%, transparent) 50%, transparent 100%);
  background-size: 200% 100%;
  animation: rich-tool-sweep 1.8s linear infinite;
}
@keyframes rich-tool-sweep { from { background-position: 100% 0; } to { background-position: -100% 0; } }
@media (prefers-reduced-motion: reduce) { .rich-tool.is-running { animation: none; } }
.rich-tool.is-error .rich-tool-result-head {
  background: color-mix(in srgb, var(--danger-fg) 6%, transparent);
}
.rich-tool-head,
.rich-tool-result-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  width: 100%;
  min-width: 0;
  padding: 6px 12px;
  border: none;
  background: none;
  color: var(--text-primary);
  font: inherit;
  font-size: 12.5px;
  line-height: 1.5;
  text-align: left;
  cursor: pointer;
}
.rich-tool-result-head {
  padding: 5px 12px;
  border-top: 1px solid var(--border-muted);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: var(--font-xs);
}
.rich-tool-head:hover,
.rich-tool-result-head:hover { background: var(--bg-subtle); }
.rich-tool-result-head.is-empty { cursor: default; }
.rich-tool-head:focus-visible,
.rich-tool-result-head:focus-visible { outline: var(--focus-ring-brand); outline-offset: -2px; }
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
  color: var(--text-primary);
}
/* One 14px line icon per kind of tool; blue while the call runs. */
.rich-tool-name::before {
  content: '';
  display: inline-block;
  width: 14px;
  height: 14px;
  margin-right: 6px;
  vertical-align: -2px;
  background: var(--text-muted);
  -webkit-mask: var(--tool-icon) center / 14px 14px no-repeat;
  mask: var(--tool-icon) center / 14px 14px no-repeat;
}
.rich-tool.is-running .rich-tool-name::before { background: var(--accent-fg); }
.rich-tool { --tool-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='12' cy='12' r='3'/%3E%3Ccircle cx='12' cy='12' r='9'/%3E%3C/svg%3E"); }
.rich-tool[data-tool='read'] { --tool-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z'/%3E%3Cpath d='M14 3v5h5M9 13h6M9 17h6'/%3E%3C/svg%3E"); }
.rich-tool[data-tool='edit'] { --tool-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 20h9'/%3E%3Cpath d='M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z'/%3E%3C/svg%3E"); }
.rich-tool[data-tool='search'] { --tool-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='11' cy='11' r='7'/%3E%3Cpath d='m20 20-3.5-3.5'/%3E%3C/svg%3E"); }
.rich-tool[data-tool='exec'] { --tool-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m5 8 4 4-4 4M12 16h7'/%3E%3Crect x='2' y='3' width='20' height='18' rx='3'/%3E%3C/svg%3E"); }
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
  color: var(--text-muted);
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
.rich-diff-stat {
  flex: none;
  display: inline-flex;
  gap: 6px;
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: 11.5px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.rich-diff-added { color: var(--success-fg); }
.rich-diff-removed { color: var(--danger-fg); }
.rich-diff-newfile {
  flex: none;
  padding: 0 6px;
  border-radius: var(--radius-xs);
  background: color-mix(in srgb, var(--success-fg) 14%, transparent);
  color: var(--success-fg);
  font-size: var(--font-2xs);
  font-weight: 600;
}
.rich-diff-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin: 2px 0 6px;
}
.rich-diff-switch {
  display: inline-flex;
  flex: none;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  overflow: hidden;
}
.rich-diff-switch button {
  height: 22px;
  padding: 0 10px;
  border: none;
  background: none;
  color: var(--text-secondary);
  font: inherit;
  font-size: var(--font-2xs);
  cursor: pointer;
}
.rich-diff-switch button + button { border-left: 1px solid var(--border-default); }
.rich-diff-switch button.on { background: var(--bg-muted); color: var(--text-primary); font-weight: 600; }
.rich-diff-switch button:focus-visible { outline: var(--focus-ring-brand); outline-offset: -2px; }
.rich-diff {
  max-height: 480px;
  overflow: auto;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  background: var(--bg-base);
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: var(--font-xs);
  line-height: 1.6;
}
.rich-diff-part {
  padding: 2px 10px;
  border-bottom: 1px solid var(--border-muted);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-family: inherit;
  font-size: var(--font-2xs);
  font-weight: 600;
}
.rich-diff-row + .rich-diff-part { border-top: 1px solid var(--border-muted); }
.rich-diff-row {
  display: grid;
  grid-template-columns: 22px 1fr;
  white-space: pre-wrap;
  word-break: break-word;
}
.rich-diff-row.is-numbered { grid-template-columns: 34px 18px 1fr; }
.rich-diff-num {
  padding-right: 6px;
  color: var(--text-muted);
  text-align: right;
  user-select: none;
}
.rich-diff-op { text-align: center; user-select: none; }
.rich-diff-row[data-op=' '] { color: var(--text-secondary); }
.rich-diff-row[data-op='+'] { background: color-mix(in srgb, var(--success-fg) 14%, transparent); }
.rich-diff-row[data-op='+'] .rich-diff-op { color: var(--success-fg); }
.rich-diff-row[data-op='-'] { background: color-mix(in srgb, var(--danger-fg) 14%, transparent); }
.rich-diff-row[data-op='-'] .rich-diff-op { color: var(--danger-fg); }
.rich-diff-more {
  display: block;
  width: 100%;
  padding: 3px 0;
  border: none;
  border-top: 1px solid var(--border-muted);
  background: var(--bg-subtle);
  color: var(--accent-focus);
  font: inherit;
  font-size: var(--font-2xs);
  cursor: pointer;
}
.rich-diff-more:focus-visible { outline: var(--focus-ring-brand); outline-offset: -2px; }
</style>
