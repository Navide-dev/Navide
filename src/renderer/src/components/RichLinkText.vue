<script setup lang="ts">
// Plain text with its URLs and file paths made clickable, for the parts of
// the Formatted view that are not Markdown (tool cards, the live strip). The
// same detection as a reply's (lib/richLinks); RichOutputView opens them.
import { computed } from 'vue'
import { linkSegments, pathChip } from '../lib/richLinks'

const props = defineProps<{ text: string }>()
const segments = computed(() => linkSegments(props.text))
</script>

<template><template v-for="(seg, i) in segments" :key="i"><a
  v-if="seg.kind === 'url'"
  class="rich-link"
  :href="seg.href"
  rel="noopener noreferrer"
>{{ seg.text }}</a><span
  v-else-if="seg.kind === 'path'"
  class="rich-path rich-path-chip"
  :data-path="seg.text"
  :data-type="pathChip(seg.text).type"
  :title="`${seg.text}\n${$t('pane.rich.open-path')}`"
><span class="rich-path-icon" aria-hidden="true"></span><span class="rich-path-name">{{ pathChip(seg.text).name }}</span></span><template v-else>{{ seg.text }}</template></template></template>

<style>
/* A file path in the Formatted view (here and in replies, lib/richLinks):
   unscoped, because a reply's chips are built outside any component. */
.rich-path-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 100%;
  padding: 0 6px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: var(--font-xs);
  line-height: 1.55;
  vertical-align: baseline;
  overflow-wrap: anywhere;
}
.rich-view .rich-path.rich-path-chip[data-type]:hover {
  border-color: var(--accent-muted);
  background: var(--accent-subtle);
  text-decoration: none;
}
code .rich-path-chip { border-color: transparent; background: transparent; padding: 0; }
.rich-path-icon {
  flex: none;
  width: 12px;
  height: 12px;
  background-color: currentColor;
  -webkit-mask: var(--rich-path-icon) center / contain no-repeat;
  mask: var(--rich-path-icon) center / contain no-repeat;
  color: var(--text-muted);
  --rich-path-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Cpath d='M4 1h5.5L13 4.5V14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V2a1 1 0 0 1 1-1zm5 1v3h3' fill='none' stroke='black' stroke-width='1.4' stroke-linejoin='round'/%3E%3C/svg%3E");
}
.rich-path-chip[data-type='folder'] .rich-path-icon {
  color: var(--warning-fg);
  --rich-path-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Cpath d='M1.5 3.5a1 1 0 0 1 1-1h3.6l1.5 1.6h5.9a1 1 0 0 1 1 1v7.4a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1z'/%3E%3C/svg%3E");
}
.rich-path-chip[data-type='code'] .rich-path-icon { color: var(--accent-fg); }
.rich-path-chip[data-type='doc'] .rich-path-icon { color: var(--text-secondary); }
.rich-path-chip[data-type='data'] .rich-path-icon { color: var(--success-fg); }
.rich-path-chip[data-type='media'] .rich-path-icon { color: var(--danger-fg); }
</style>
