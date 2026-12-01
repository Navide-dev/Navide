<script setup lang="ts">
// Plain text with its URLs and file paths made clickable, for the parts of
// the Formatted view that are not Markdown (tool cards, the live strip). The
// same detection as a reply's (lib/richLinks); RichOutputView opens them.
import { computed } from 'vue'
import { linkSegments } from '../lib/richLinks'

const props = defineProps<{ text: string }>()
const segments = computed(() => linkSegments(props.text))
</script>

<template><template v-for="(seg, i) in segments" :key="i"><a
  v-if="seg.kind === 'url'"
  class="rich-link"
  :href="seg.href"
  rel="noopener noreferrer"
>{{ seg.text }}</a><span v-else-if="seg.kind === 'path'" class="rich-path" :data-path="seg.text">{{ seg.text }}</span><template v-else>{{ seg.text }}</template></template></template>
