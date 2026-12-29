<script setup lang="ts">
// "Swap CLI" for a commander (0.2.51, second batch): pick a CLI and an account,
// see what comes along and what stays with the old pane, then move the
// commander onto a new body. The backend does the move and undoes all of it
// when any step fails (commander_swap.py). Only an account id is ever sent.
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useCommanders } from '../composables/useCommanders'
import type { CommanderSummary, CommanderSwapPreview, CommanderSwapResult } from '../lib/commander'

const props = defineProps<{
  commander: CommanderSummary
  agentLabel: (agentKey: string) => string
}>()
const emit = defineEmits<{
  (e: 'close'): void
  (e: 'done', result: CommanderSwapResult): void
  (e: 'switched', agentLabel: string): void
}>()

const { t } = useI18n()
const store = useCommanders()

const preview = ref<CommanderSwapPreview | null>(null)
const loading = ref(true)
const agentKey = ref('')
const accountId = ref('')
const retireOld = ref(false)
/** In place (0.2.55, the default when the commander's pane is open) or a new pane. */
const inPlace = ref(true)
/** The commander's own pane, when it is open: only that one can switch in place. */
const bodyPaneId = computed(() => (preview.value?.body_live ? preview.value.left_behind[0]?.pane_id ?? '' : ''))
const willSwitchInPlace = computed(() => inPlace.value && !!bodyPaneId.value)
/** The one CLI that can run a single pane on an account other than its live
 *  sign-in (cli_open_agent's account rule); the rest use their sign-in. */
const ACCOUNT_AGENT = 'claude'

onMounted(async () => {
  store.opError.value = ''
  const answer = await store.swapPreview(props.commander.id)
  preview.value = answer
  loading.value = false
  if (!answer) return
  const others = answer.agents.filter((a) => a.agent_key !== answer.current.agent_key && a.installed !== false)
  agentKey.value = others[0]?.agent_key ?? answer.current.agent_key
})

const label = (key: string): string =>
  preview.value?.agents.find((a) => a.agent_key === key)?.label || props.agentLabel(key) || key

const accounts = computed(() =>
  agentKey.value === ACCOUNT_AGENT ? (preview.value?.accounts ?? []).filter((a) => a.agent_key === agentKey.value) : [],
)
const currentAccount = computed(() => {
  const id = preview.value?.current.account_id ?? ''
  return id ? (preview.value?.accounts.find((a) => a.id === id)?.name || id) : t('commander.swap.account-live')
})
const unchanged = computed(() =>
  !!preview.value && agentKey.value === preview.value.current.agent_key && accountId.value === preview.value.current.account_id,
)
/** The account option the commander runs on now, for the CLI picked here. */
const isCurrentAccount = (id: string): boolean =>
  !!preview.value && agentKey.value === preview.value.current.agent_key && id === preview.value.current.account_id
const canSubmit = computed(() => !!preview.value && !!agentKey.value && !unchanged.value && !store.busy.value)

function pick(key: string): void {
  agentKey.value = key
  if (key !== ACCOUNT_AGENT) accountId.value = ''
}

async function submit(): Promise<void> {
  if (!canSubmit.value) return
  cancelling.value = false
  if (willSwitchInPlace.value) {
    if (await store.switchCliInPlace(bodyPaneId.value, agentKey.value, accountId.value, label(props.commander.agent_key), label(agentKey.value))) emit('switched', label(agentKey.value))
    return
  }
  const result = await store.swapCli(props.commander.id, agentKey.value, accountId.value, retireOld.value, label(agentKey.value))
  if (result) emit('done', result)
}

/** An in-place switch the user asked to call off; it may be too late for that. */
const cancelling = ref(false)
/** That switch waits for the old CLI's handoff: only then can it be called off. */
const writing = computed(() => !!bodyPaneId.value && store.writingPaneId.value === bodyPaneId.value)
/** Closes the dialog. While an in-place switch still waits for the old CLI, calls it off. */
async function cancel(): Promise<void> {
  if (!store.busy.value) {
    emit('close')
    return
  }
  if (!writing.value || cancelling.value) return
  cancelling.value = true
  if (await store.cancelSwitchInPlace(bodyPaneId.value)) emit('close')
}

function onKeydown(e: KeyboardEvent): void {
  if (e.key !== 'Escape') return
  // The detail modal behind this closes on Escape too; only this one should.
  e.preventDefault()
  e.stopPropagation()
  void cancel()
}
</script>

<template>
  <div class="cs-backdrop" data-testid="commander-swap" @keydown="onKeydown" @click.self="!store.busy.value && emit('close')">
    <div class="cs-dialog" role="dialog" aria-modal="true" :aria-label="t('commander.swap.title', { name: commander.name })" tabindex="-1">
      <h2 class="cs-title">{{ t('commander.swap.title', { name: commander.name }) }}</h2>
      <p class="cs-sub">{{ t('commander.swap.current', { agent: label(commander.agent_key), account: currentAccount }) }}</p>

      <p v-if="loading" class="cs-muted">{{ t('commander.swap.loading') }}</p>
      <template v-else-if="preview">
        <section class="cs-section">
          <h3>{{ t('commander.swap.to') }}</h3>
          <div class="cs-chips" role="radiogroup">
            <button
              v-for="a in preview.agents"
              :key="a.agent_key"
              type="button"
              role="radio"
              class="cs-chip"
              :class="{ active: agentKey === a.agent_key }"
              :aria-checked="agentKey === a.agent_key"
              :data-agent="a.agent_key"
              :data-current="a.agent_key === preview.current.agent_key || undefined"
              :disabled="a.installed === false"
              @click="pick(a.agent_key)"
            >{{ a.installed === false ? t('label.agent-not-installed', { label: a.label }) : a.label }}<span
              v-if="a.agent_key === preview.current.agent_key"
              class="cs-current"
            >{{ t('commander.swap.current-tag') }}</span></button>
          </div>
          <div class="cs-row">
            <label class="cs-label" for="cs-account">{{ t('commander.swap.account') }}</label>
            <select id="cs-account" v-model="accountId" class="cs-select" :disabled="!accounts.length" data-testid="commander-swap-account">
              <option value="">{{ isCurrentAccount('') ? t('commander.swap.account-current', { name: t('commander.swap.account-live') }) : t('commander.swap.account-live') }}</option>
              <option v-for="a in accounts" :key="a.id" :value="a.id">{{ isCurrentAccount(a.id) ? t('commander.swap.account-current', { name: a.name || a.id }) : a.name || a.id }}</option>
            </select>
          </div>
          <p v-if="agentKey !== ACCOUNT_AGENT" class="cs-muted">{{ t('commander.swap.account-note') }}</p>
          <p v-if="unchanged" class="cs-muted" data-testid="commander-swap-unchanged">{{ t('commander.swap.unchanged-note') }}</p>
        </section>

        <section class="cs-section">
          <h3>{{ t('commander.swap.carry') }}</h3>
          <ul class="cs-list" data-testid="commander-swap-carry">
            <li><span class="cs-ok" aria-hidden="true">✔</span>{{ t('commander.swap.carry-name') }}</li>
            <li><span class="cs-ok" aria-hidden="true">✔</span>{{ t('commander.swap.carry-memory', { count: preview.carry.memory_lines }) }}</li>
            <li><span class="cs-ok" aria-hidden="true">✔</span>{{ t('commander.swap.carry-skills', { count: preview.carry.skills.length }) }}</li>
            <li><span class="cs-ok" aria-hidden="true">✔</span>{{ t('commander.swap.carry-bindings', { count: preview.carry.bindings }) }}</li>
            <li><span class="cs-ok" aria-hidden="true">✔</span>{{ t('commander.swap.carry-dispatches', { count: preview.carry.dispatches }) }}</li>
          </ul>
        </section>

        <section v-if="!willSwitchInPlace" class="cs-section">
          <h3>{{ t('commander.swap.left') }}</h3>
          <ul class="cs-list" data-testid="commander-swap-left">
            <li v-for="l in preview.left_behind" :key="l.pane_id"><span class="cs-warn" aria-hidden="true">⚠</span>{{ t('commander.swap.left-session', { agent: label(l.agent_key) }) }}</li>
            <li v-if="!preview.left_behind.length" class="cs-muted">{{ t('commander.swap.left-none') }}</li>
          </ul>
        </section>

        <section class="cs-section">
          <h3>{{ t('commander.swap.how') }}</h3>
          <div v-if="bodyPaneId" class="cs-radios cs-radios--first" role="radiogroup" :aria-label="t('commander.swap.how')">
            <label><input v-model="inPlace" type="radio" :value="true" data-testid="commander-swap-inplace" /> {{ t('commander.swap.mode-inplace') }}</label>
            <label><input v-model="inPlace" type="radio" :value="false" data-testid="commander-swap-newpane" /> {{ t('commander.swap.mode-new') }}</label>
          </div>
          <p class="cs-text">{{ willSwitchInPlace ? t('commander.swap.how-text-inplace', { agent: label(agentKey) }) : t('commander.swap.how-text', { agent: label(agentKey) }) }}</p>
          <div v-if="preview.left_behind.length && !willSwitchInPlace" class="cs-radios" role="radiogroup" :aria-label="t('commander.swap.old')">
            <span class="cs-label">{{ t('commander.swap.old') }}</span>
            <label><input v-model="retireOld" type="radio" :value="false" /> {{ t('commander.swap.old-keep') }}</label>
            <label><input v-model="retireOld" type="radio" :value="true" data-testid="commander-swap-retire" /> {{ t('commander.swap.old-retire') }}</label>
          </div>
        </section>
      </template>

      <p v-if="writing" class="cs-text cs-writing" data-testid="commander-swap-writing">{{ t('paneCliSwitch.writing', { agent: label(commander.agent_key) }) }}</p>
      <p v-if="store.opError.value" class="cs-error" data-testid="commander-swap-error">{{ store.opError.value }}</p>

      <footer class="cs-foot">
        <button type="button" class="cs-btn" :disabled="store.busy.value && (!writing || cancelling)" data-testid="commander-swap-cancel" @click="cancel">{{ t('commander.swap.cancel') }}</button>
        <button
          type="button"
          class="cs-btn cs-btn--primary"
          data-testid="commander-swap-submit"
          :disabled="!canSubmit"
          @click="submit"
        >{{ store.busy.value ? t('commander.swap.working') : t('commander.swap.submit', { agent: label(agentKey) }) }}</button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.cs-backdrop { position: absolute; inset: 0; z-index: 2; background: color-mix(in srgb, var(--bg-base) 60%, transparent); display: flex; align-items: center; justify-content: center; padding: 16px; }
.cs-dialog { width: min(560px, 100%); max-height: 100%; overflow: auto; background: var(--bg-subtle); border: 1px solid var(--border-default); border-radius: var(--radius-md); padding: 18px 20px; box-shadow: var(--shadow-lg, 0 12px 32px rgba(0, 0, 0, 0.35)); outline: none; }
.cs-title { margin: 0; font-size: var(--font-md); font-weight: 700; color: var(--text-bright); }
.cs-sub { margin: 4px 0 0; font-size: var(--font-xs); color: var(--text-secondary); }
.cs-section { margin-top: 14px; }
.cs-section h3 { margin: 0 0 8px; font-size: var(--font-2xs); font-weight: 600; color: var(--text-secondary); }
.cs-chips { display: flex; flex-wrap: wrap; gap: 6px; max-height: 112px; overflow: auto; }
.cs-chip { background: var(--bg-base); color: var(--text-primary); border: 1px solid var(--border-default); border-radius: 999px; padding: 3px 12px; font-size: var(--font-xs); cursor: pointer; white-space: nowrap; }
.cs-chip:disabled { opacity: 0.45; cursor: default; }
.cs-chip.active { border-color: var(--accent-fg); background: var(--accent-subtle); color: var(--accent-fg); }
.cs-current { margin-left: 6px; padding: 0 6px; border-radius: 999px; background: var(--bg-muted); color: var(--text-secondary); font-size: var(--font-3xs); }
.cs-row { display: flex; align-items: center; gap: 10px; margin-top: 10px; }
.cs-label { font-size: var(--font-xs); color: var(--text-secondary); white-space: nowrap; }
.cs-select { min-width: 0; flex: 1; background: var(--bg-base); color: var(--text-primary); border: 1px solid var(--border-default); border-radius: var(--radius-sm); padding: 4px 8px; font: inherit; font-size: var(--font-xs); }
.cs-list { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px 16px; font-size: var(--font-xs); color: var(--text-primary); }
.cs-list li { display: flex; align-items: center; gap: 6px; }
.cs-ok { color: var(--success-fg); }
.cs-warn { color: var(--attention-fg, var(--warning-fg)); }
.cs-text { margin: 0; font-size: var(--font-xs); color: var(--text-primary); line-height: var(--lh-base); }
.cs-writing { margin-top: 14px; }
.cs-radios { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; margin-top: 10px; font-size: var(--font-xs); color: var(--text-primary); }
.cs-radios--first { margin: 0 0 8px; }
.cs-radios label { display: inline-flex; align-items: center; gap: 4px; cursor: pointer; }
.cs-muted { margin: 6px 0 0; color: var(--text-muted); font-size: var(--font-2xs); }
.cs-error { margin: 12px 0 0; color: var(--danger-fg); font-size: var(--font-xs); }
.cs-foot { display: flex; justify-content: flex-end; gap: 8px; margin-top: 18px; }
.cs-btn { background: var(--bg-base); color: var(--text-primary); border: 1px solid var(--border-default); border-radius: var(--radius-sm); padding: 5px 14px; font-size: var(--font-xs); cursor: pointer; }
.cs-btn:disabled { opacity: 0.5; cursor: default; }
.cs-btn--primary { background: var(--accent-emphasis); border-color: var(--accent-emphasis); color: var(--text-on-emphasis); }
</style>
