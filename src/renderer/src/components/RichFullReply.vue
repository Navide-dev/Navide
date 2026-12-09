<script setup lang="ts">
// A cut reply shown whole once its full text was read back ("show full
// reply"). Rendered one piece at a time, a few per frame, so a reply of
// megabytes never holds the window; pieces off screen skip layout
// (content-visibility). Same renderMarkdown output and guarantees as a reply.
import { onBeforeUnmount, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { renderMarkdown, renderScreenText, splitMarkdownChunks, type RenderedMarkdown } from '../lib/richTurns'

/** screen: the text is a screen's, shown as it was (RichTurn.screen). */
const props = defineProps<{ text: string; screen?: boolean }>()
const emit = defineEmits<{
  (e: 'piece-click', ev: MouseEvent, out: RenderedMarkdown): void
}>()
const { t } = useI18n()

/** Rendering time per frame before the rest waits for the next one. */
const FRAME_BUDGET_MS = 8

const pieces = shallowRef<RenderedMarkdown[]>([])
const total = shallowRef(0)
let frame = 0

function start(): void {
  cancelAnimationFrame(frame)
  const sources = splitMarkdownChunks(props.text)
  const copy = t('pane.rich.copy')
  const done: RenderedMarkdown[] = []
  total.value = sources.length
  pieces.value = []
  const step = (): void => {
    const until = performance.now() + FRAME_BUDGET_MS
    // At least one piece per frame, so it always moves on.
    do done.push(props.screen ? renderScreenText(sources[done.length]) : renderMarkdown(sources[done.length], { copy }))
    while (done.length < sources.length && performance.now() < until)
    pieces.value = done.slice()
    if (done.length < sources.length) frame = requestAnimationFrame(step)
  }
  step()
}

watch(() => props.text, start, { immediate: true })
onBeforeUnmount(() => cancelAnimationFrame(frame))
</script>

<template>
  <div class="rich-reply" data-full data-testid="rich-full-reply" :aria-busy="pieces.length < total">
    <!-- v-html: escaped by markdownToHtml, sanitized by DOMPurify (renderMarkdown fails closed) -->
    <div
      v-for="(out, i) in pieces"
      :key="i"
      class="rich-full-piece"
      @click="emit('piece-click', $event, out)"
      v-html="out.html"
    ></div>
    <p v-if="pieces.length < total" class="rich-full-progress" data-copy-skip data-testid="rich-full-progress">
      {{ $t('pane.rich.full.rendering', { done: pieces.length, total }) }}
    </p>
  </div>
</template>

<style scoped>
.rich-full-piece {
  content-visibility: auto;
  contain-intrinsic-size: auto 600px;
}
.rich-full-progress {
  color: var(--text-secondary);
  font-size: var(--font-xs);
}
</style>
