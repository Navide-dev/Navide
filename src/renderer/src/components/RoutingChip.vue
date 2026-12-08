<script setup lang="ts">
/** Pane header chip for a pane opened by category: which CLI the category
 *  picked, and on hover where that choice came from and what was passed over. */
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { routingChipText, routingTooltipLines, type TaskRouting } from '../lib/taskRouting'

const props = defineProps<{ routing?: TaskRouting }>()
const { t } = useI18n()

const text = computed(() => (props.routing ? routingChipText(props.routing) : ''))
const tooltip = computed(() => (props.routing ? routingTooltipLines(props.routing, t).join('\n') : ''))
</script>

<template>
  <span
    v-if="routing"
    v-truncate
    class="routing-chip"
    data-testid="routing-pane-chip"
    :title="tooltip"
  >{{ text }}</span>
</template>

<style scoped>
.routing-chip {
  flex-shrink: 1;
  min-width: 0;
  max-width: 16em;
  padding: 0 5px;
  border: 1px solid var(--border-default);
  border-radius: 999px;
  background: var(--bg-muted);
  color: var(--text-secondary);
  font-size: var(--font-3xs);
  font-weight: 600;
  line-height: 1.5;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  cursor: default;
}
</style>
