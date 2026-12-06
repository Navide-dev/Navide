<script setup lang="ts">
// A limit the user sets: a number, "no limit", and (when the limit has a rule
// of its own) "auto". The value is one number: `unlimitedValue` and
// `autoValue` stand for those two choices, anything else is the number.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const props = withDefaults(defineProps<{
  modelValue: number
  /** The number a switch to "number" starts from. */
  defaultNumber: number
  unlimitedValue?: number
  /** Leave out when the limit has no "auto". */
  autoValue?: number
  /** What "auto" comes to now, shown beside it ("Auto (currently about 39)"). */
  autoHint?: string
  /** What the "no limit" choice is called, when it means something else here (e.g. "No alert"). */
  unlimitedLabel?: string
  min?: number
  step?: number
  label: string
  testid?: string
}>(), { unlimitedValue: 0, autoValue: undefined, autoHint: undefined, unlimitedLabel: undefined, min: 1, step: 1, testid: undefined })

const emit = defineEmits<{ 'update:modelValue': [value: number] }>()
const { t } = useI18n()

type Kind = 'auto' | 'number' | 'unlimited'
const kind = computed<Kind>(() => {
  if (props.autoValue !== undefined && props.modelValue === props.autoValue) return 'auto'
  if (props.modelValue === props.unlimitedValue) return 'unlimited'
  return 'number'
})

function onKind(raw: string): void {
  const next = raw as Kind
  if (next === 'auto' && props.autoValue !== undefined) emit('update:modelValue', props.autoValue)
  else if (next === 'unlimited') emit('update:modelValue', props.unlimitedValue)
  else emit('update:modelValue', props.defaultNumber)
}

// An entry under the minimum (or not a whole number) is not taken; the field
// goes back to the value in force.
function onNumber(event: Event): void {
  const input = event.target as HTMLInputElement
  const n = Number(input.value)
  if (!Number.isInteger(n) || n < props.min) {
    input.value = String(props.modelValue)
    return
  }
  emit('update:modelValue', n)
}
</script>

<template>
  <span class="limit-field" :data-testid="testid">
    <select
      class="nv-input limit-kind"
      :value="kind"
      :aria-label="label"
      :data-testid="testid ? `${testid}-kind` : undefined"
      @change="onKind(($event.target as HTMLSelectElement).value)"
    >
      <option v-if="autoValue !== undefined" value="auto">
        {{ autoHint ? t('limitField.auto-hint', { n: autoHint }) : t('limitField.auto') }}
      </option>
      <option value="number">{{ t('limitField.number') }}</option>
      <option value="unlimited">{{ unlimitedLabel ?? t('limitField.unlimited') }}</option>
    </select>
    <input
      v-if="kind === 'number'"
      class="nv-input limit-number"
      type="number"
      :min="min"
      :step="step"
      :value="modelValue"
      :aria-label="label"
      :data-testid="testid ? `${testid}-number` : undefined"
      @change="onNumber"
    />
  </span>
</template>

<style scoped>
.limit-field {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.limit-kind {
  flex: 0 0 auto;
}
.limit-number {
  width: 96px;
  min-width: 0;
  box-sizing: border-box;
}
</style>
