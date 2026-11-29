<script setup lang="ts">
// "Create Navide bot" (0.2.51): the one dialog for making a commander. The ＋
// menu's "Navide bot" entry and the Commanders tab's "＋ New commander" both
// open it; the pane context menu opens it on a pane to upgrade that pane.
//
// A new bot gets a body right away: the dialog asks the window to spawn a pane
// (the same spawn the "Launch Agent" dialog uses, named after the bot), waits
// for it to appear, then runs the existing upgrade flow on it. Upgrading is
// the user's to do in the main window; the backend refuses it from anywhere
// else. It keeps the pane running and moves its chat binding and schedules to
// the commander (reversible from the detail page).
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { supportsEffort, supportsModel, type AgentSpec } from '@navide/plugin-shell'
import type { SpawnPayload } from './ControlPane.vue'
import { useCommanders } from '../composables/useCommanders'
import { useDialogFocus } from '../composables/useDialogFocus'

export interface CommanderCreatePane {
  id: string
  name: string
  agentKey: string
  workspacePath: string
}

/** A CLI account a new bot can start on, by id and name only. */
export interface CommanderCreateAccount {
  id: string
  agentKey: string
  name: string
}

const props = withDefaults(defineProps<{
  agentSpecs: AgentSpec[]
  panes: CommanderCreatePane[]
  defaultWorkspace: string
  /** The CLI accounts to offer; absent = only the CLI's default account. */
  loadAccounts?: () => Promise<CommanderCreateAccount[]>
  /** How long to wait for the spawned body pane to appear and accept the upgrade. */
  bodyTimeoutMs?: number
}>(), { loadAccounts: undefined, bodyTimeoutMs: 60_000 })

const emit = defineEmits<{ (e: 'spawn', payload: SpawnPayload): void }>()

const { t } = useI18n()
const store = useCommanders()

const ICONS = ['◎', '☁', '◈', '▶', '★', '⚙', '✎', '⚑']
const COLORS = ['#7c5cd6', '#d9822b', '#3f9e8a', '#d6456a', '#3b82f6', '#64748b']
/** Templates prefill text only: no binding, schedule or credential is made. */
const TEMPLATES = ['blank', 'release', 'support', 'daily'] as const
type TemplateId = (typeof TEMPLATES)[number]
const UPGRADE_RETRY_MS = 500

const name = ref('')
const icon = ref(ICONS[0])
const color = ref(COLORS[0])
const duty = ref('')
const workspace = ref('')
const agentKey = ref('')
const model = ref('')
const effort = ref('')
const accountId = ref('')
const template = ref<TemplateId>('blank')
const paneId = ref('')
const avatarOpen = ref(false)
const nameError = ref(false)
const opening = ref(false)
const openError = ref('')
const accounts = ref<CommanderCreateAccount[]>([])
const root = ref<HTMLElement | null>(null)
const nameInput = ref<HTMLInputElement | null>(null)

const open = computed(() => store.createOpen.value)
/** Panes already serving as a commander's body cannot be upgraded again. */
const upgradable = computed(() => props.panes.filter((p) => !store.bodyPanes.value.has(p.id)))
const pane = computed(() => upgradable.value.find((p) => p.id === paneId.value) ?? null)
const spec = computed(() => props.agentSpecs.find((s) => s.agentKey === agentKey.value))
const canPickModel = computed(() => supportsModel(spec.value))
const canPickEffort = computed(() => !pane.value && supportsEffort(spec.value))
const effortOptions = computed<readonly string[]>(() => spec.value?.knownEfforts ?? [])
const agentAccounts = computed(() => accounts.value.filter((a) => a.agentKey === agentKey.value))
const templateBinding = computed(() => (template.value === 'blank' ? '' : t(`commander.create.tpl.${template.value}.binding`)))

watch(open, (v) => {
  if (!v) return
  paneId.value = store.createPaneId.value
  const p = pane.value
  name.value = p?.name ?? ''
  icon.value = ICONS[0]
  color.value = COLORS[0]
  duty.value = ''
  workspace.value = p?.workspacePath || props.defaultWorkspace
  agentKey.value = p?.agentKey || props.agentSpecs[0]?.agentKey || 'claude'
  model.value = ''
  effort.value = ''
  accountId.value = ''
  template.value = 'blank'
  avatarOpen.value = false
  nameError.value = false
  opening.value = false
  openError.value = ''
  if (props.loadAccounts) {
    props.loadAccounts().then((list) => { accounts.value = list }, () => { accounts.value = [] })
  }
}, { immediate: true })

// A model id and an account belong to one CLI; carrying them over would start
// the new CLI on something it does not have.
watch(agentKey, () => {
  model.value = ''
  effort.value = ''
  accountId.value = ''
})

// Picking a pane takes its CLI and workspace: the commander's body is that pane.
watch(paneId, () => {
  const p = pane.value
  if (!p) return
  agentKey.value = p.agentKey
  workspace.value = p.workspacePath || workspace.value
  if (!name.value.trim()) name.value = p.name
})

/** Fills the name (unless the user typed one) and the duty. */
watch(template, (next, prev) => {
  const prevName = prev === 'blank' ? '' : t(`commander.create.tpl.${prev}.name`)
  if (!name.value.trim() || name.value === prevName) name.value = next === 'blank' ? '' : t(`commander.create.tpl.${next}.name`)
  duty.value = next === 'blank' ? '' : t(`commander.create.tpl.${next}.duty`)
  nameError.value = false
})

useDialogFocus(root, () => nameInput.value)

function close(): void {
  if (opening.value) return
  store.createOpen.value = false
}

function fields() {
  return {
    name: name.value.trim(),
    icon: icon.value,
    color: color.value,
    duty: duty.value.trim(),
    workspaces: workspace.value ? [workspace.value] : [],
    agent_key: agentKey.value,
    account_id: accountId.value,
    model: model.value.trim(),
  }
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))
const trimSlash = (path: string) => path.replace(/\/+$/, '')

/** Spawn the body pane, wait for it to show up, then upgrade it. The backend
 *  learns of a pane a moment after the window lists it, so a refused upgrade
 *  is retried until the deadline. */
async function createWithBody(): Promise<void> {
  const f = fields()
  const before = new Set(props.panes.map((p) => p.id))
  opening.value = true
  openError.value = ''
  emit('spawn', {
    agentKey: f.agent_key,
    roleKey: '',
    stageId: '',
    workspacePath: workspace.value,
    customName: f.name,
    model: canPickModel.value && f.model ? f.model : undefined,
    effort: canPickEffort.value && effort.value ? effort.value : undefined,
    profileId: f.account_id || undefined,
  })
  const deadline = Date.now() + props.bodyTimeoutMs
  const ws = trimSlash(workspace.value)
  let made = null
  let ambiguous = false
  while (Date.now() < deadline) {
    // Only a new pane that matches everything this spawn asked for can be its
    // body: another pane opened meanwhile under the same name (by an agent,
    // say) must never be the one promoted.
    const bodies = props.panes.filter((p) => !before.has(p.id) && p.name === f.name
      && p.agentKey === f.agent_key && trimSlash(p.workspacePath) === ws)
    if (bodies.length > 1) {
      ambiguous = true
      break
    }
    if (bodies.length === 1) {
      made = await store.upgradePane(bodies[0].id, f)
      if (made) break
    }
    await sleep(UPGRADE_RETRY_MS)
  }
  opening.value = false
  if (ambiguous) {
    openError.value = t('commander.create.body-ambiguous')
    return
  }
  if (!made) {
    openError.value = store.opError.value
      ? t('commander.create.body-failed', { error: store.opError.value })
      : t('commander.create.body-timeout')
    return
  }
  store.createOpen.value = false
  store.openDetail(made.id)
}

async function submit(): Promise<void> {
  if (opening.value) return
  if (!name.value.trim()) {
    nameError.value = true
    nameInput.value?.focus()
    return
  }
  if (!pane.value) {
    await createWithBody()
    return
  }
  const made = await store.upgradePane(pane.value.id, fields())
  if (!made) return
  store.createOpen.value = false
  store.openDetail(made.id)
}

function onKeydown(e: KeyboardEvent): void {
  if (e.key === 'Escape') {
    e.preventDefault()
    if (avatarOpen.value) avatarOpen.value = false
    else close()
  } else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
    e.preventDefault()
    void submit()
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="ccd-backdrop" @mousedown.self="close">
      <div
        ref="root"
        class="ccd"
        role="dialog"
        aria-modal="true"
        :aria-label="pane ? t('commander.create.upgrade-title') : t('commander.create.title')"
        data-testid="commander-create"
        @keydown="onKeydown"
      >
        <div class="ccd-hdr">
          <span>{{ pane ? t('commander.create.upgrade-title') : t('commander.create.title') }}</span>
          <button type="button" class="ccd-close" :aria-label="t('commander.create.cancel')" :disabled="opening" @click="close">✕</button>
        </div>
        <form class="ccd-body" @submit.prevent="submit">
          <template v-if="pane">
            <label class="ccd-field">
              <span class="ccd-lb">{{ t('commander.create.pane') }}</span>
              <select v-model="paneId" data-testid="commander-create-pane">
                <option v-for="p in upgradable" :key="p.id" :value="p.id">{{ p.name }}</option>
              </select>
            </label>
            <p class="ccd-hint">{{ t('commander.create.upgrade-note') }}</p>
          </template>

          <div class="ccd-head">
            <button
              type="button"
              class="ccd-avatar"
              data-testid="commander-create-avatar"
              :style="{ background: color }"
              :title="t('commander.create.avatar')"
              :aria-label="t('commander.create.avatar')"
              :aria-expanded="avatarOpen"
              @click="avatarOpen = !avatarOpen"
            >{{ icon }}<span class="ccd-avatar-edit" aria-hidden="true">✎</span></button>
            <label class="ccd-field ccd-grow">
              <span class="ccd-lb">{{ t('commander.create.name') }}</span>
              <input
                ref="nameInput"
                v-model="name"
                type="text"
                data-testid="commander-create-name"
                :placeholder="t('commander.create.name-placeholder')"
                :aria-invalid="nameError"
                @input="nameError = false"
              />
            </label>
          </div>
          <em v-if="nameError" class="ccd-err">{{ t('commander.create.name-required') }}</em>
          <div v-if="avatarOpen" class="ccd-picker" data-testid="commander-create-avatar-picker">
            <div class="ccd-swatches" :aria-label="t('commander.create.icon')">
              <button v-for="i in ICONS" :key="i" type="button" class="ccd-icon" :class="{ on: icon === i }" :style="{ background: color }" :aria-pressed="icon === i" @click="icon = i">{{ i }}</button>
            </div>
            <div class="ccd-swatches" :aria-label="t('commander.create.color')">
              <button v-for="c in COLORS" :key="c" type="button" class="ccd-color" :class="{ on: color === c }" :style="{ background: c }" :aria-label="c" :aria-pressed="color === c" @click="color = c"></button>
            </div>
          </div>

          <label class="ccd-field">
            <span class="ccd-lb">{{ t('commander.create.duty') }}</span>
            <textarea v-model="duty" rows="3" data-testid="commander-create-duty" :placeholder="t('commander.detail.duty-placeholder')"></textarea>
          </label>

          <div class="ccd-two">
            <label class="ccd-field">
              <span class="ccd-lb">{{ t('commander.create.cli') }}</span>
              <select v-model="agentKey" data-testid="commander-create-cli" :disabled="!!pane">
                <option v-for="s in agentSpecs" :key="s.agentKey" :value="s.agentKey">{{ s.label }}</option>
              </select>
            </label>
            <label v-if="canPickModel" class="ccd-field">
              <span class="ccd-lb">{{ t('commander.create.model') }}</span>
              <input v-model="model" type="text" spellcheck="false" data-testid="commander-create-model" :placeholder="t('commander.create.model-placeholder')" />
            </label>
          </div>
          <div v-if="!pane" class="ccd-two">
            <label v-if="canPickEffort" class="ccd-field">
              <span class="ccd-lb">{{ t('spawn.model.effort-label') }}</span>
              <select v-model="effort" data-testid="commander-create-effort">
                <option value="">{{ t('spawn.model.effort-default') }}</option>
                <option v-for="e in effortOptions" :key="e" :value="e">{{ e }}</option>
              </select>
            </label>
            <label class="ccd-field">
              <span class="ccd-lb">{{ t('commander.create.account') }}</span>
              <select v-model="accountId" data-testid="commander-create-account">
                <option value="">{{ t('commander.create.account-default') }}</option>
                <option v-for="a in agentAccounts" :key="a.id" :value="a.id">{{ a.name || a.id }}</option>
              </select>
            </label>
          </div>

          <div class="ccd-two">
            <label class="ccd-field">
              <span class="ccd-lb">{{ t('commander.create.machine') }}</span>
              <!-- First version: this machine only. Other devices linked through
                   Navide Cloud are listed but not selectable until the next one. -->
              <select data-testid="commander-create-machine" value="local">
                <option value="local">{{ t('commander.create.machine-local') }}</option>
                <option value="remote" disabled>{{ t('commander.create.machine-remote-next') }}</option>
              </select>
            </label>
            <label class="ccd-field">
              <span class="ccd-lb">{{ t('commander.create.workspace') }}</span>
              <input v-model="workspace" type="text" data-testid="commander-create-workspace" :disabled="!!pane" />
            </label>
          </div>

          <div class="ccd-field">
            <span class="ccd-lb">{{ t('commander.create.bindings') }}</span>
            <p class="ccd-hint" data-testid="commander-create-bindings">{{ t('commander.create.bindings-later') }}</p>
            <p v-if="templateBinding" class="ccd-hint ccd-hint--tpl" data-testid="commander-create-binding-hint">{{ templateBinding }}</p>
          </div>

          <p v-if="opening" class="ccd-hint" data-testid="commander-create-opening">{{ t('commander.create.opening') }}</p>
          <p v-else-if="openError" class="ccd-err" data-testid="commander-create-open-error">{{ openError }}</p>
          <p v-else-if="store.opError.value" class="ccd-err">{{ store.opError.value }}</p>

          <div class="ccd-actions">
            <select v-model="template" class="ccd-template" data-testid="commander-create-template" :aria-label="t('commander.create.template')">
              <option v-for="id in TEMPLATES" :key="id" :value="id">{{ t('commander.create.template-option', { name: t(`commander.create.tpl.${id}.label`) }) }}</option>
            </select>
            <button type="submit" class="ccd-btn ccd-btn--primary" data-testid="commander-create-submit" :disabled="store.busy.value || opening">
              {{ pane ? t('commander.create.submit-upgrade') : t('commander.create.submit-create') }}
            </button>
          </div>
        </form>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
/* Styled after the "Launch Agent" dialog (ControlPane .spawn-card--modal). */
.ccd-backdrop { position: fixed; inset: 0; z-index: calc(var(--z-modal) + 130); display: flex; align-items: center; justify-content: center; padding: 24px; background: var(--modal-backdrop); backdrop-filter: blur(var(--modal-backdrop-blur)); -webkit-backdrop-filter: blur(var(--modal-backdrop-blur)); -webkit-app-region: no-drag; }
.ccd { width: min(460px, 92vw); max-width: 100%; max-height: calc(100vh - 48px); overflow-y: auto; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--bg-elevated, var(--bg-secondary)); box-shadow: var(--shadow-modal); font-family: var(--font-ui); color: var(--text-primary); }
.ccd-hdr { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 5px 10px; min-height: 28px; background: var(--bg-subtle); user-select: none; font-size: var(--font-2xs); font-weight: 600; color: var(--text-primary); }
.ccd-close { border: none; background: none; padding: 0 2px; cursor: pointer; font-size: var(--font-xs); line-height: 1; color: var(--text-muted); }
.ccd-close:hover { color: var(--text-bright); }
.ccd-body { padding: 10px; display: flex; flex-direction: column; gap: 8px; border-top: 1px solid var(--border-muted); }
.ccd-field { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.ccd-lb { color: var(--text-muted); font-size: var(--font-3xs); }
.ccd-grow { flex: 1; }
.ccd-two { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
.ccd-two > .ccd-field:only-child { grid-column: 1 / -1; }
.ccd-head { display: flex; gap: 12px; align-items: flex-end; }
.ccd-body input, .ccd-body select, .ccd-body textarea { background: var(--bg-subtle); border: 1px solid var(--border-default); color: var(--text-bright); padding: 6px 8px; border-radius: 4px; font-family: inherit; font-size: var(--font-xs); box-sizing: border-box; width: 100%; }
.ccd-body textarea { resize: none; }
.ccd-body input:focus, .ccd-body select:focus, .ccd-body textarea:focus { outline: none; border-color: var(--accent-emphasis); }
.ccd-body input:disabled, .ccd-body select:disabled { opacity: 0.6; }
.ccd-body input[aria-invalid="true"] { border-color: var(--danger-fg); }
.ccd-avatar { position: relative; flex: none; width: 52px; height: 52px; border-radius: 14px; border: none; color: var(--text-on-emphasis); font-size: 22px; display: flex; align-items: center; justify-content: center; cursor: pointer; }
.ccd-avatar-edit { position: absolute; right: -4px; bottom: -4px; width: 20px; height: 20px; border-radius: 50%; background: var(--bg-muted); border: 1px solid var(--border-default); color: var(--text-primary); font-size: 11px; display: flex; align-items: center; justify-content: center; }
.ccd-picker { display: flex; flex-direction: column; gap: 6px; padding: 8px; border: 1px solid var(--border-muted); border-radius: var(--radius-sm); background: var(--bg-subtle); }
.ccd-swatches { display: flex; flex-wrap: wrap; gap: 6px; }
.ccd-icon { width: 28px; height: 28px; border-radius: var(--radius-sm); border: 2px solid transparent; color: var(--text-on-emphasis); cursor: pointer; opacity: 0.6; }
.ccd-icon.on { opacity: 1; border-color: var(--text-bright); }
.ccd-color { width: 22px; height: 22px; border-radius: 50%; border: 2px solid transparent; cursor: pointer; }
.ccd-color.on { border-color: var(--text-bright); }
.ccd-hint { margin: 0; font-size: var(--font-3xs); color: var(--text-secondary); line-height: var(--lh-base); }
.ccd-hint--tpl { color: var(--text-muted); }
.ccd-err { color: var(--danger-fg); font-size: var(--font-2xs); font-style: normal; margin: 0; }
.ccd-actions { display: flex; gap: 8px; align-items: center; margin-top: 4px; }
.ccd-body .ccd-template { flex: 1; width: auto; min-width: 0; }
.ccd-btn { flex: none; border: 1px solid var(--border-default); background: var(--bg-muted); color: var(--text-bright); font-size: var(--font-xs); padding: 6px 22px; border-radius: 4px; cursor: pointer; }
.ccd-btn--primary { background: var(--success-emphasis); border-color: var(--success-strong); color: var(--text-on-emphasis); font-weight: 600; }
.ccd-btn--primary:not(:disabled):hover { background: var(--success-strong); }
.ccd-btn:disabled { opacity: 0.5; cursor: not-allowed; }
</style>
