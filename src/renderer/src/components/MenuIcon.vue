<script setup lang="ts">
// The fixed-width icon column of a context-menu row. Every row renders one,
// an unknown or empty name included, so the labels line up whether or not a
// row has a picture. Without a name, the slot (a glyph or a check) fills it.
import { computed } from 'vue'

const props = defineProps<{ name?: string }>()

// 24×24 stroke paths, drawn in currentColor.
const ICONS: Record<string, string[]> = {
  focus: ['M4 9V5a1 1 0 0 1 1-1h4', 'M15 4h4a1 1 0 0 1 1 1v4', 'M20 15v4a1 1 0 0 1-1 1h-4', 'M9 20H5a1 1 0 0 1-1-1v-4', 'M12 12h.01'],
  restore: ['M4 14h6v6', 'M10 14 3 21', 'M20 10h-6V4', 'M14 10l7-7'],
  rename: ['M4 20h4L19 9l-4-4L4 16z', 'M13 7l4 4'],
  'bell-off': ['M8.7 3.7A6 6 0 0 1 18 8c0 4 1 6 2 7H9', 'M6.3 6.3A6 6 0 0 0 6 8c0 4-1 6-2 7h7', 'M10 19a2 2 0 0 0 4 0', 'M3 3l18 18'],
  bell: ['M6 8a6 6 0 0 1 12 0c0 4 1 6 2 7H4c1-1 2-3 2-7z', 'M10 19a2 2 0 0 0 4 0'],
  'volume-off': ['M11 5 6 9H3v6h3l5 4z', 'M22 9l-6 6', 'M16 9l6 6'],
  volume: ['M11 5 6 9H3v6h3l5 4z', 'M15.5 8.5a5 5 0 0 1 0 7', 'M18.5 5.5a9 9 0 0 1 0 13'],
  'fit-width': ['M3 12h18', 'M7 8l-4 4 4 4', 'M17 8l4 4-4 4'],
  send: ['M21 3 10 14', 'M21 3l-7 18-4-7-7-4z'],
  reconnect: ['M21 12a9 9 0 0 1-15.5 6.3', 'M3 12a9 9 0 0 1 15.5-6.3', 'M18 2v4h-4', 'M6 22v-4h4'],
  star: ['M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z'],
  ask: ['M4 5h11v8H8l-4 3z', 'M15 9h5v8l-3-2h-6v-2'],
  compare: ['M12 3v18', 'M5 7h14', 'M5 7l-3 7h6z', 'M19 7l-3 7h6z'],
  stop: ['M6 6h12v12H6z'],
  wake: ['M12 7v5l3 2', 'M12 21a8 8 0 1 0 0-16 8 8 0 0 0 0 16z', 'M3 4l3-2', 'M21 4l-3-2'],
  pause: ['M8 5v14', 'M16 5v14'],
  chat: ['M20 12a8 8 0 0 1-11.6 7.1L4 20l1-4A8 8 0 1 1 20 12z'],
  folder: ['M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z'],
  panel: ['M4 4h16v16H4z', 'M15 4v16'],
  settings: ['M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z', 'M12 2v3', 'M12 19v3', 'M2 12h3', 'M19 12h3', 'M4.9 4.9l2.1 2.1', 'M17 17l2.1 2.1', 'M4.9 19.1 7 17', 'M17 7l2.1-2.1'],
  role: ['M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z', 'M4 21a8 8 0 0 1 13-6.2', 'M17 17h5', 'M20 15l2 2-2 2'],
  reclaim: ['M3 5h18v4H3z', 'M5 9v10h14V9', 'M10 13h4'],
  account: ['M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z', 'M4 21a8 8 0 0 1 16 0'],
  plugin: ['M9 3h6v4a2 2 0 1 0 0 4v4h-4a2 2 0 1 0-4 0H3V9h4a2 2 0 1 0 0-4V3z'],
  rebuild: ['M3 12a9 9 0 0 1 15.5-6.3L21 8', 'M21 3v5h-5', 'M21 12a9 9 0 0 1-15.5 6.3L3 16', 'M3 21v-5h5'],
  minimize: ['M5 19h14'],
  remove: ['M18 6 6 18', 'M6 6l12 12'],
  copy: ['M9 9h11v11H9z', 'M5 15H4V4h11v1'],
  trash: ['M4 7h16', 'M10 11v6', 'M14 11v6', 'M6 7l1 13h10l1-13', 'M9 7V4h6v3'],
  close: ['M4 4h16v16H4z', 'M9 9l6 6', 'M15 9l-6 6'],
  pulse: ['M3 12h4l3-7 4 14 3-7h4'],
  rocket: ['M5 15c-1.5 1.5-2 5-2 5s3.5-.5 5-2', 'M9 15l-3-3c1-4 4-8 10-9 0 6-4 9-9 12z', 'M14 9h.01'],
}

const paths = computed(() => (props.name ? ICONS[props.name] ?? [] : []))
</script>

<template>
  <span class="menu-icon" aria-hidden="true">
    <svg
      v-if="paths.length"
      viewBox="0 0 24 24"
      width="14"
      height="14"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
    ><path v-for="d in paths" :key="d" :d="d" /></svg>
    <slot v-else />
  </span>
</template>

<style scoped>
.menu-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  flex: none;
  opacity: 0.85;
}
</style>
