<script setup lang="ts">
// Pictures shown from a step (a browser step's screenshot): one at a time,
// fitted to the rail, with ‹ › through the others it was opened with.
import { computed, ref, watch } from 'vue'
import { vTruncate } from '@navide/plugin-ui/foundation'

const props = defineProps<{ items: { src: string; caption: string }[]; index: number }>()

const at = ref(props.index)
watch(() => props.index, (i) => { at.value = i })
const item = computed(() => props.items[Math.min(Math.max(at.value, 0), props.items.length - 1)])

function step(by: number): void {
  const next = at.value + by
  if (next >= 0 && next < props.items.length) at.value = next
}
</script>

<template>
  <div v-if="item" class="ip" data-testid="preview-image">
    <div class="ip-frame"><img :src="item.src" alt="" class="ip-img" /></div>
    <div class="ip-bar">
      <span class="ip-caption" v-truncate :title="item.caption">{{ item.caption }}</span>
      <template v-if="items.length > 1">
        <span class="ip-count">{{ at + 1 }} / {{ items.length }}</span>
        <button type="button" class="ip-nav" data-testid="preview-image-prev" :disabled="at <= 0" :aria-label="$t('preview.image-prev')" @click="step(-1)">‹</button>
        <button type="button" class="ip-nav" data-testid="preview-image-next" :disabled="at >= items.length - 1" :aria-label="$t('preview.image-next')" @click="step(1)">›</button>
      </template>
    </div>
  </div>
</template>

<style scoped>
.ip {
  height: 100%;
  overflow: auto;
  padding: 10px 12px;
}
.ip-frame {
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-md);
  overflow: hidden;
  line-height: 0;
  background: var(--bg-subtle);
}
.ip-img { display: block; width: 100%; height: auto; }
.ip-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
  color: var(--text-secondary);
  font-size: var(--font-xs);
}
.ip-caption { flex: 1 1 auto; min-width: 0; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.ip-count { flex: none; font-variant-numeric: tabular-nums; }
.ip-nav {
  flex: none;
  padding: 0 8px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  background: var(--bg-base);
  color: var(--text-primary);
  font: inherit;
  cursor: pointer;
}
.ip-nav:disabled { opacity: 0.4; cursor: default; }
</style>
