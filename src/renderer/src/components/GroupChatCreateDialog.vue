<script setup lang="ts">
// "New group chat" (0.2.52): pick the member panes, the commander (the first
// member unless the user picks another, or none), the hourly token budget and
// what happens when the commander goes offline. A member that is a
// commander's body is bound by its commander id, so the chat follows the
// commander onto a new pane.
//
// Creating a chat changes nothing about its members: no permission, account or
// mode is touched — the chat only relays messages between them.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { useGroupChats } from '../composables/useGroupChats'
import { useCommanders } from '../composables/useCommanders'
import { useDialogFocus } from '../composables/useDialogFocus'
import {
  GROUP_BUDGET_AUTO,
  GROUP_BUDGET_DEFAULT_NUMBER,
  GROUP_ROUNDS_DEFAULT,
  GROUP_ROUNDS_UNLIMITED,
  type GroupOfflinePolicy,
} from '../lib/groupChat'
import LimitField from './LimitField.vue'

export interface GroupChatCreatePane {
  id: string
  name: string
  agentKey: string
}

const props = defineProps<{
  panes: GroupChatCreatePane[]
  defaultWorkspace: string
}>()

const { t } = useI18n()
const store = useGroupChats()
const commanders = useCommanders()

const root = ref<HTMLElement | null>(null)
const nameInput = ref<HTMLInputElement | null>(null)
const name = ref('')
const nameError = ref(false)
const selected = ref<string[]>([])
/** '' = no commander; otherwise a selected member's pane id. */
const commander = ref('')
/** The user picked the commander themselves: stop following the first member. */
const commanderTouched = ref(false)
const budget = ref(GROUP_BUDGET_AUTO)
const maxRounds = ref(GROUP_ROUNDS_DEFAULT)
const policy = ref<GroupOfflinePolicy>('free')

const open = computed(() => store.createOpen.value)
const candidates = computed(() => props.panes.filter((p) => p.agentKey !== 'terminal'))
const selectedPanes = computed(() => selected.value
  .map((id) => candidates.value.find((p) => p.id === id))
  .filter((p): p is GroupChatCreatePane => !!p))

useDialogFocus(root, () => nameInput.value)

watch(open, (now) => {
  if (!now) return
  name.value = ''
  nameError.value = false
  selected.value = []
  commander.value = ''
  commanderTouched.value = false
  budget.value = GROUP_BUDGET_AUTO
  maxRounds.value = GROUP_ROUNDS_DEFAULT
  policy.value = 'free'
})

// Join order is click order; the default commander is the first member.
function toggle(id: string): void {
  selected.value = selected.value.includes(id) ? selected.value.filter((x) => x !== id) : [...selected.value, id]
}
watch(selected, (ids) => {
  if (!commanderTouched.value || (commander.value && !ids.includes(commander.value))) {
    commander.value = ids[0] ?? ''
    if (commander.value === '') commanderTouched.value = false
  }
})

function pickCommander(value: string): void {
  commander.value = value
  commanderTouched.value = true
}

function close(): void {
  store.createOpen.value = false
}

function onKeydown(e: KeyboardEvent): void {
  if (e.key === 'Escape') {
    e.stopPropagation()
    close()
  }
}

async function submit(): Promise<void> {
  if (!name.value.trim()) {
    nameError.value = true
    return
  }
  if (!selected.value.length) return
  const lead = commander.value
  const commanderId = lead ? commanders.bodyPanes.value.get(lead) ?? '' : ''
  const chat = await store.create({
    name: name.value.trim(),
    members: selected.value,
    workspace: props.defaultWorkspace,
    commander_kind: !lead ? '' : commanderId ? 'commander' : 'pane',
    commander_ref: !lead ? '' : commanderId || lead,
    budget_per_hour: Number(budget.value),
    max_rounds: Number(maxRounds.value),
    offline_policy: policy.value,
  })
  if (chat) {
    close()
    store.open(chat.id)
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="gcc-backdrop" @mousedown.self="close">
      <div
        ref="root"
        class="gcc"
        role="dialog"
        aria-modal="true"
        :aria-label="t('groupChat.create.title')"
        data-testid="group-chat-create"
        @keydown="onKeydown"
      >
        <div class="gcc-hdr">
          <span>{{ t('groupChat.create.title') }}</span>
          <button type="button" class="gcc-close" :aria-label="t('groupChat.create.cancel')" @click="close">✕</button>
        </div>
        <form class="gcc-body" @submit.prevent="submit">
          <label class="gcc-field">
            <span class="gcc-lb">{{ t('groupChat.create.name') }}</span>
            <input
              ref="nameInput"
              v-model="name"
              type="text"
              data-testid="group-chat-create-name"
              :placeholder="t('groupChat.create.name-placeholder')"
              :aria-invalid="nameError"
              @input="nameError = false"
            />
          </label>
          <em v-if="nameError" class="gcc-err">{{ t('groupChat.create.name-required') }}</em>

          <div class="gcc-field">
            <span class="gcc-lb">{{ t('groupChat.create.members') }}</span>
            <p v-if="!candidates.length" class="gcc-hint">{{ t('groupChat.create.no-panes') }}</p>
            <ul v-else class="gcc-panes" data-testid="group-chat-create-members">
              <li v-for="p in candidates" :key="p.id">
                <label class="gcc-pane">
                  <input type="checkbox" :checked="selected.includes(p.id)" @change="toggle(p.id)" />
                  <span class="gcc-pane-name" v-truncate>{{ p.name }}</span>
                  <span v-if="selected.includes(p.id)" class="gcc-order">{{ selected.indexOf(p.id) + 1 }}</span>
                </label>
              </li>
            </ul>
          </div>

          <label class="gcc-field">
            <span class="gcc-lb">{{ t('groupChat.create.commander') }}</span>
            <select :value="commander" data-testid="group-chat-create-commander" @change="pickCommander(($event.target as HTMLSelectElement).value)">
              <option value="">{{ t('groupChat.commander.none') }}</option>
              <option v-for="(p, i) in selectedPanes" :key="p.id" :value="p.id">
                {{ i === 0 ? t('groupChat.create.commander-first', { name: p.name }) : p.name }}
              </option>
            </select>
          </label>
          <p class="gcc-hint">{{ commander ? t('groupChat.create.commander-hint') : t('groupChat.create.no-commander-hint') }}</p>

          <div class="gcc-two">
            <div class="gcc-field">
              <span class="gcc-lb">{{ t('groupChat.create.budget') }}</span>
              <LimitField
                v-model="budget"
                :auto-value="GROUP_BUDGET_AUTO"
                :default-number="GROUP_BUDGET_DEFAULT_NUMBER"
                :min="1000"
                :step="1000"
                :label="t('groupChat.create.budget')"
                testid="group-chat-create-budget"
              />
            </div>
            <div class="gcc-field">
              <span class="gcc-lb">{{ t('groupChat.create.rounds') }}</span>
              <LimitField
                v-model="maxRounds"
                :unlimited-value="GROUP_ROUNDS_UNLIMITED"
                :default-number="GROUP_ROUNDS_DEFAULT"
                :label="t('groupChat.create.rounds')"
                testid="group-chat-create-rounds"
              />
            </div>
          </div>
          <label class="gcc-field">
            <span class="gcc-lb">{{ t('groupChat.settings.offline') }}</span>
            <select v-model="policy" data-testid="group-chat-create-offline">
              <option value="free">{{ t('groupChat.offline.free') }}</option>
              <option value="ask">{{ t('groupChat.offline.ask') }}</option>
            </select>
          </label>

          <p v-if="store.opError.value" class="gcc-err">{{ store.opError.value }}</p>
          <div class="gcc-actions">
            <button type="button" class="gcc-btn" @click="close">{{ t('groupChat.create.cancel') }}</button>
            <button type="submit" class="gcc-btn gcc-btn--primary" data-testid="group-chat-create-submit" :disabled="store.busy.value || !selected.length">
              {{ t('groupChat.create.submit') }}
            </button>
          </div>
        </form>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.gcc-backdrop { position: fixed; inset: 0; z-index: calc(var(--z-modal) + 130); display: flex; align-items: center; justify-content: center; padding: 24px; background: var(--modal-backdrop); backdrop-filter: blur(var(--modal-backdrop-blur)); -webkit-backdrop-filter: blur(var(--modal-backdrop-blur)); -webkit-app-region: no-drag; }
.gcc { width: min(460px, 92vw); max-width: 100%; max-height: calc(100vh - 48px); overflow-y: auto; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--bg-elevated, var(--bg-secondary)); box-shadow: var(--shadow-modal); font-family: var(--font-ui); color: var(--text-primary); }
.gcc-hdr { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 5px 10px; min-height: 28px; background: var(--bg-subtle); user-select: none; font-size: var(--font-2xs); font-weight: 600; }
.gcc-close { border: none; background: none; padding: 0 2px; cursor: pointer; font-size: var(--font-xs); line-height: 1; color: var(--text-muted); }
.gcc-close:hover { color: var(--text-bright); }
.gcc-body { padding: 10px; display: flex; flex-direction: column; gap: 8px; border-top: 1px solid var(--border-muted); }
.gcc-field { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.gcc-lb { color: var(--text-muted); font-size: var(--font-3xs); }
.gcc-two { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
.gcc-body input[type="text"], .gcc-body input[type="number"], .gcc-body select { background: var(--bg-subtle); border: 1px solid var(--border-default); color: var(--text-bright); padding: 6px 8px; border-radius: 4px; font-family: inherit; font-size: var(--font-xs); box-sizing: border-box; width: 100%; }
.gcc-body input:focus, .gcc-body select:focus { outline: none; border-color: var(--accent-emphasis); }
.gcc-body input[aria-invalid="true"] { border-color: var(--danger-fg); }
.gcc-panes { list-style: none; margin: 0; padding: 4px; display: flex; flex-direction: column; gap: 2px; max-height: 180px; overflow-y: auto; border: 1px solid var(--border-muted); border-radius: var(--radius-sm); background: var(--bg-subtle); }
.gcc-pane { display: flex; align-items: center; gap: 8px; padding: 3px 4px; font-size: var(--font-xs); cursor: pointer; border-radius: var(--radius-sm); }
.gcc-pane:hover { background: var(--bg-muted); }
.gcc-pane-name { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.gcc-order { font-size: var(--font-3xs); color: var(--text-muted); border: 1px solid var(--border-default); border-radius: 999px; padding: 0 6px; }
.gcc-hint { margin: 0; font-size: var(--font-3xs); color: var(--text-secondary); line-height: var(--lh-base); }
.gcc-err { color: var(--danger-fg); font-size: var(--font-2xs); font-style: normal; margin: 0; }
.gcc-actions { display: flex; gap: 8px; justify-content: flex-end; margin-top: 4px; }
.gcc-btn { flex: none; border: 1px solid var(--border-default); background: var(--bg-muted); color: var(--text-bright); font-size: var(--font-xs); padding: 6px 18px; border-radius: 4px; cursor: pointer; }
.gcc-btn--primary { background: var(--success-emphasis); border-color: var(--success-strong); color: var(--text-on-emphasis); font-weight: 600; }
.gcc-btn--primary:not(:disabled):hover { background: var(--success-strong); }
.gcc-btn:disabled { opacity: 0.5; cursor: not-allowed; }
</style>
