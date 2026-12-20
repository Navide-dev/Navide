<script setup lang="ts">
// The yellow line a page shows when the account is at a cap: what is full, and
// how to make room. It only tells — nothing on the page is disabled by it.
import { useI18n } from 'vue-i18n'
import type { LimitPair } from './types'

const props = defineProps<{
  kind: 'computers' | 'phones'
  pair: LimitPair
  /** Overview points to the page; the page itself points to its own list. */
  where: 'overview' | 'page'
}>()

const { t } = useI18n()
</script>

<template>
  <p class="limit-note" role="status" :data-limit-full="kind">
    <span class="dot warn"></span>
    <span class="limit-text">
      <b>{{ t(`account.limits.${props.kind}-full-title`, { max: pair.max }) }}</b>
      {{ t(`account.limits.${props.kind}-full-${props.where}`) }}
    </span>
  </p>
</template>

<style scoped>
.limit-note {
  display: flex; align-items: baseline;
  margin: 10px 0 0; padding: 8px 12px; border-radius: var(--radius-sm);
  background: var(--attention-subtle); color: var(--text-primary); font-size: 12px; line-height: 1.5;
}
.limit-note .dot { flex: none; transform: translateY(-1px); }
.limit-text b { margin-right: 8px; color: var(--text-bright); }
</style>
