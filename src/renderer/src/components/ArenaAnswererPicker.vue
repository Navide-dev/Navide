<script setup lang="ts">
// Ask several (plan c2c210): pick one answerer — an open pane to borrow, or
// a CLI (and model) for a new pane. Used for the judge and the merger; the
// start dialog keeps its own rows (they carry quota and estimate per row).
import { computed } from 'vue'
import type { AgentSpec } from '@navide/plugin-shell'
import { supportsModel } from '@navide/plugin-shell'
import { ARENA_MODEL_SUGGESTIONS } from '../lib/arena'
import type { ArenaOpenPane } from './ArenaStartDialog.vue'

export interface ArenaPick {
  agent: string
  model: string
  paneId: string
}

const props = defineProps<{
  modelValue: ArenaPick
  agentSpecs: readonly AgentSpec[]
  openPanes: readonly ArenaOpenPane[]
  idPrefix: string
}>()
const emit = defineEmits<{ 'update:modelValue': [pick: ArenaPick] }>()

const specs = computed(() => props.agentSpecs.filter((s) => s.agentKey !== 'terminal' && supportsModel(s)))
const panes = computed(() => props.openPanes.filter((p) => p.agentKey !== 'terminal'))
const labelOf = (key: string): string => specs.value.find((s) => s.agentKey === key)?.label ?? key

function set(patch: Partial<ArenaPick>): void {
  emit('update:modelValue', { ...props.modelValue, ...patch })
}
function pickPane(paneId: string): void {
  const pane = panes.value.find((p) => p.id === paneId)
  set(pane ? { paneId, agent: pane.agentKey, model: pane.model } : { paneId: '' })
}
</script>

<template>
  <div class="picker" data-testid="arena-answerer-picker">
    <select :value="modelValue.paneId" :aria-label="$t('arena.answer.pane')" @change="pickPane(($event.target as HTMLSelectElement).value)">
      <option value="">{{ $t('arena.answer.new-pane') }}</option>
      <option v-for="p in panes" :key="p.id" :value="p.id">{{ p.name }}</option>
    </select>
    <template v-if="!modelValue.paneId">
      <select :value="modelValue.agent" :aria-label="$t('arena.start.cli')" @change="set({ agent: ($event.target as HTMLSelectElement).value, model: '' })">
        <option v-for="s in specs" :key="s.agentKey" :value="s.agentKey">{{ s.label }}</option>
      </select>
      <input
        :value="modelValue.model"
        type="text"
        spellcheck="false"
        :list="`${idPrefix}-models`"
        :placeholder="$t('arena.start.model-default', { cli: labelOf(modelValue.agent) })"
        :aria-label="$t('spawn.model.label')"
        @input="set({ model: ($event.target as HTMLInputElement).value })"
      />
      <datalist :id="`${idPrefix}-models`">
        <option v-for="m in ARENA_MODEL_SUGGESTIONS[modelValue.agent] ?? []" :key="m" :value="m" />
      </datalist>
    </template>
  </div>
</template>

<style scoped>
.picker { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
select, input {
  min-width: 0;
  min-height: 28px;
  padding: 0 8px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-primary);
  font: inherit;
  font-size: 12px;
}
input { flex: 1; min-width: 140px; }
</style>
