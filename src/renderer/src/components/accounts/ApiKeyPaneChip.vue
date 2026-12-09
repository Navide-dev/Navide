<script setup lang="ts">
/** Pane header chip for a pane running on an API key account: usage there is
 *  billed to the key, which the quota badge cannot show. */
import { computed } from 'vue'
import type { CliProfile } from '../../composables/useCliProfiles'
import { paneOnApiKey } from '../../lib/spawnAccountOptions'

const props = defineProps<{
  cliProfiles: { findProfile(id: string | null | undefined): CliProfile | undefined } | null | undefined
  profileId?: string
}>()

const shown = computed(() => paneOnApiKey(props.cliProfiles, props.profileId))
</script>

<template>
  <span
    v-if="shown"
    class="api-key-chip"
    data-testid="api-key-pane-chip"
    :title="$t('usage.api-key-chip-tooltip')"
  >{{ $t('usage.api-key-chip') }}</span>
</template>

<style scoped>
.api-key-chip {
  flex-shrink: 0;
  padding: 0 5px;
  border: 1px solid var(--border-default);
  border-radius: 999px;
  background: var(--bg-muted);
  color: var(--text-secondary);
  font-size: var(--font-3xs);
  font-weight: 600;
  line-height: 1.5;
  white-space: nowrap;
  cursor: default;
}
</style>
