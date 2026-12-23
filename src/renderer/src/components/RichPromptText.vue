<script setup lang="ts">
// A turn's prompt in the Formatted view. One drawn taller than four lines
// shows its first four, fading out, with "show all" under it: long dispatch
// messages no longer push the reply down. Measured as drawn, so a single long
// line that wraps folds too; the button counts the prompt's own lines.
import { computed, onBeforeUnmount, onMounted, ref, watch, nextTick } from 'vue'

const props = defineProps<{ text: string }>()

const el = ref<HTMLElement | null>(null)
const open = ref(false)
const overflows = ref(false)
const lines = computed(() => props.text.replace(/\n+$/, '').split('\n').length)

/** Measured only while clamped: open, it is as tall as it is. */
function measure(): void {
  const node = el.value
  if (!node || open.value) return
  overflows.value = node.scrollHeight > node.clientHeight + 1
}

let observer: ResizeObserver | null = null
onMounted(() => {
  measure()
  if (typeof ResizeObserver !== 'undefined' && el.value) {
    observer = new ResizeObserver(measure)
    observer.observe(el.value)
  }
})
onBeforeUnmount(() => observer?.disconnect())
watch(() => props.text, () => void nextTick(measure))

function toggle(): void {
  open.value = !open.value
  if (!open.value) void nextTick(measure)
}
</script>

<template>
  <span class="rich-prompt-body">
    <span ref="el" class="rich-prompt-text" :class="{ 'is-clamped': !open, 'is-folded': overflows && !open }">{{ text }}</span>
    <button
      v-if="overflows"
      type="button"
      class="rich-prompt-toggle"
      data-testid="rich-prompt-toggle"
      data-copy-skip
      :aria-expanded="open"
      @click="toggle"
    >{{ open ? $t('pane.rich.your-prompt.show-less') : lines > 1 ? $t('pane.rich.your-prompt.show-all-lines', { count: lines }, lines) : $t('pane.rich.your-prompt.show-all') }}</button>
  </span>
</template>

<style scoped>
.rich-prompt-body {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-width: 0;
}
.rich-prompt-text.is-clamped {
  display: block;
  max-height: 6.4em; /* four lines at the view's line-height of 1.6 */
  overflow: hidden;
}
.rich-prompt-text.is-folded {
  mask-image: linear-gradient(to bottom, #000 calc(100% - 1.6em), transparent);
}
.rich-prompt-toggle {
  align-self: flex-end;
  margin-top: 2px;
  padding: 0 4px;
  border: none;
  border-radius: var(--radius-xs);
  background: none;
  color: var(--accent-fg);
  font: inherit;
  font-size: var(--font-xs);
  cursor: pointer;
  user-select: none;
}
.rich-prompt-toggle:hover { text-decoration: underline; }
.rich-prompt-toggle:focus-visible { outline: 1px solid var(--accent-focus); }
</style>
