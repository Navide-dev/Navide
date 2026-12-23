<script setup lang="ts">
/** Pane header chip for a pane opened by category: which CLI the category
 *  picked, and on hover where that choice came from and what was passed over. */
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { cliDisplayName, routingTooltipLines, type TaskRouting } from '../lib/taskRouting'

const props = defineProps<{ routing?: TaskRouting }>()
const { t } = useI18n()

const cli = computed(() => (props.routing ? cliDisplayName(props.routing.agent) : ''))
const tooltip = computed(() => (props.routing ? routingTooltipLines(props.routing, t).join('\n') : ''))
</script>

<template>
  <span
    v-if="routing"
    v-truncate
    class="routing-chip"
    data-testid="routing-pane-chip"
    :title="tooltip"
  ><span class="routing-chip-category">{{ routing.category }}</span><span class="routing-chip-cli" data-fold-part> → {{ cli }}</span></span>
</template>

<style scoped>
.routing-chip {
  /* Gives way before the pane name: any shortfall in the row comes out of
     the chip first. */
  flex-shrink: 1000;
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
/* Same steps as the commander chips: as the pane header narrows the chip
   keeps only its category, then leaves the row. The CLI stays in the header's
   second line, and a live pane's "…" tip names whatever was dropped. */
@container cli-pane-header (max-width: 640px) {
  .routing-chip-cli { display: none; }
}
@container cli-pane-header (max-width: 520px) {
  .routing-chip { display: none; }
}
</style>
