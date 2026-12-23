<script setup lang="ts">
/**
 * Settings → Task assignment: the task routing table a pane opened for a
 * category picks its CLI from (backend cli_routing). Two tables: one for every
 * project (ui_settings `taskRouting`) and the current project's own rows
 * (workspace kv `task_routing`), which replace the global row of the same name.
 * Each category lists up to MAX_PICKS ordered picks; the first usable one wins.
 *
 * Edits stay in a draft until Save; the backend validates (normalize_table)
 * and answers both stored tables, which become the new baseline.
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { CLI_AGENT_SPECS, supportsEffort, supportsModel } from '@navide/plugin-shell'
import type { useBackend } from '../../composables/useBackend'
import type { CliProfile } from '../../composables/useCliProfiles'
import { isApiKeyProfile } from '../accounts/apiKeyAccount'
import SettingsCard from './SettingsCard.vue'
import SettingsEmptyState from './SettingsEmptyState.vue'

export interface RoutingPick { cli: string; model: string; effort: string; account: string }
export interface RoutingCategory { name: string; hint: string; picks: RoutingPick[] }
export interface RoutingTable { categories: RoutingCategory[] }
type Scope = 'global' | 'project'

const MAX_PICKS = 3
/** Account words that mean the CLI's live account, shown as the default. */
const LIVE_ACCOUNT = new Set(['active', 'inherit'])

const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send'>
  workspacePath?: string
  /** Accounts offered per CLI; absent = only the CLI's default account. */
  accounts?: { profilesForAgent(agentKey: string): CliProfile[] } | null
}>()

const { t, te } = useI18n()

const scope = ref<Scope>('global')
const saved = reactive<Record<Scope, RoutingTable>>({ global: { categories: [] }, project: { categories: [] } })
const drafts = reactive<Record<Scope, RoutingTable>>({ global: { categories: [] }, project: { categories: [] } })
const busy = ref(false)
const error = ref('')
const savedNote = ref(false)

const hasProject = computed(() => !!props.workspacePath)

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function toTable(raw: unknown): RoutingTable {
  const rows = (raw as { categories?: unknown } | null)?.categories
  if (!Array.isArray(rows)) return { categories: [] }
  return {
    categories: rows.map((row: Record<string, unknown>) => ({
      name: text(row.name),
      hint: text(row.hint),
      picks: (Array.isArray(row.picks) ? row.picks : []).map((p: Record<string, unknown>) => ({
        cli: text(p.cli), model: text(p.model), effort: text(p.effort), account: LIVE_ACCOUNT.has(text(p.account)) ? '' : text(p.account),
      })),
    })),
  }
}

const clone = (table: RoutingTable): RoutingTable => JSON.parse(JSON.stringify(table)) as RoutingTable
const key = (name: string): string => name.trim().toLowerCase()

interface Answer { ok: boolean; payload?: Record<string, unknown>; error?: { code?: string; message?: string; details?: Record<string, unknown> } }

async function call(type: string, payload: Record<string, unknown>): Promise<Answer> {
  try {
    return ((await props.backend.send(type, payload)) as Answer | null) ?? { ok: false }
  } catch (e) {
    return { ok: false, error: { message: e instanceof Error ? e.message : String(e) } }
  }
}

function adopt(payload: Record<string, unknown> | undefined, reset: Scope[]): void {
  if (!payload) return
  saved.global = toTable(payload.global)
  saved.project = toTable(payload.project)
  for (const s of reset) drafts[s] = clone(saved[s])
}

onMounted(async () => {
  const answer = await call('task_routing.get', { workspace_path: props.workspacePath ?? '' })
  if (answer.ok) adopt(answer.payload, ['global', 'project'])
})

const dirty = computed(() => JSON.stringify(drafts[scope.value]) !== JSON.stringify(saved[scope.value]))

async function save(): Promise<void> {
  const layer = scope.value
  busy.value = true
  savedNote.value = false
  try {
    const answer = await call('task_routing.save', {
      layer,
      workspace_path: props.workspacePath ?? '',
      table: clone(drafts[layer]),
    })
    if (answer.ok) {
      error.value = ''
      savedNote.value = true
      adopt(answer.payload, [layer])
      return
    }
    const reason = String(answer.error?.details?.reason ?? '')
    error.value = reason && te(`taskRouting.error.${reason}`) ? t(`taskRouting.error.${reason}`) : t('taskRouting.error.generic')
  } finally {
    busy.value = false
  }
}

function discard(): void {
  drafts[scope.value] = clone(saved[scope.value])
  error.value = ''
}

function edited(): void {
  savedNote.value = false
}

// ── Rows ─────────────────────────────────────────────────────────────────

interface Row {
  id: number
  cat: RoutingCategory
  /** Where the category lives: the list to move it in or delete it from. */
  list: RoutingCategory[] | null
  editable: boolean
  /** project view: a global row with a project row of the same name. */
  overrides: boolean
  /** project view: a global row the project has no row for. */
  inherited: boolean
}

const ids = new WeakMap<RoutingCategory, number>()
let nextId = 1
function idOf(cat: RoutingCategory): number {
  if (!ids.has(cat)) ids.set(cat, nextId++)
  return ids.get(cat)!
}

const globalKeys = computed(() => new Set(drafts.global.categories.map((c) => key(c.name))))

const rows = computed<Row[]>(() => {
  if (scope.value === 'global') {
    return drafts.global.categories.map((cat) => ({
      id: idOf(cat), cat, list: drafts.global.categories, editable: true, overrides: false, inherited: false,
    }))
  }
  // The project view in the order a commander reads it: every saved global
  // category (or the project's row in its place), then the project's own.
  const own = new Map(drafts.project.categories.map((c) => [key(c.name), c]))
  const out: Row[] = []
  for (const g of saved.global.categories) {
    const mine = own.get(key(g.name))
    if (mine) {
      own.delete(key(g.name))
      out.push({ id: idOf(mine), cat: mine, list: drafts.project.categories, editable: true, overrides: true, inherited: false })
    } else {
      out.push({ id: idOf(g), cat: g, list: null, editable: false, overrides: false, inherited: true })
    }
  }
  for (const cat of drafts.project.categories) {
    if (own.has(key(cat.name))) {
      out.push({ id: idOf(cat), cat, list: drafts.project.categories, editable: true, overrides: false, inherited: false })
    }
  }
  return out
})

const savedGlobalKeys = computed(() => new Set(saved.global.categories.map((c) => key(c.name))))

/** Rows that may move: all of them for every project; only the project's own
 *  new categories in the project view (the rest follow the global order). */
function movable(row: Row): boolean {
  return row.editable && (scope.value === 'global' || !savedGlobalKeys.value.has(key(row.cat.name)))
}

function siblings(row: Row): RoutingCategory[] {
  return rows.value.filter((r) => r.list === row.list && movable(r)).map((r) => r.cat)
}

function canMove(row: Row, step: -1 | 1): boolean {
  if (!movable(row)) return false
  const list = siblings(row)
  const at = list.indexOf(row.cat)
  return at + step >= 0 && at + step < list.length
}

function moveCategory(row: Row, step: -1 | 1): void {
  if (!row.list || !canMove(row, step)) return
  const list = siblings(row)
  const other = list[list.indexOf(row.cat) + step]
  const a = row.list.indexOf(row.cat)
  const b = row.list.indexOf(other)
  row.list.splice(a, 1, other)
  row.list.splice(b, 1, row.cat)
  edited()
}

function removeCategory(row: Row): void {
  if (!row.list) return
  row.list.splice(row.list.indexOf(row.cat), 1)
  edited()
}

function newPick(): RoutingPick {
  return { cli: CLI_AGENT_SPECS[0]?.agentKey ?? '', model: '', effort: '', account: '' }
}

function addCategory(): void {
  drafts[scope.value].categories.push({ name: '', hint: '', picks: [newPick()] })
  edited()
}

/** project view: give an inherited category this project's own row. */
function customize(row: Row): void {
  drafts.project.categories.push(clone({ categories: [row.cat] }).categories[0])
  edited()
}

function addPick(cat: RoutingCategory): void {
  if (cat.picks.length >= MAX_PICKS) return
  cat.picks.push(newPick())
  edited()
}

function movePick(cat: RoutingCategory, index: number, step: -1 | 1): void {
  const to = index + step
  if (to < 0 || to >= cat.picks.length) return
  const [pick] = cat.picks.splice(index, 1)
  cat.picks.splice(to, 0, pick)
  edited()
}

function removePick(cat: RoutingCategory, index: number): void {
  if (cat.picks.length <= 1) return
  cat.picks.splice(index, 1)
  edited()
}

// ── Pick fields ──────────────────────────────────────────────────────────

const specOf = (cli: string) => CLI_AGENT_SPECS.find((s) => s.agentKey === cli)

function setCli(pick: RoutingPick, cli: string): void {
  if (pick.cli === cli) return
  // A model, effort and account belong to one CLI.
  Object.assign(pick, { cli, model: '', effort: '', account: '' })
  edited()
}

function accountsFor(pick: RoutingPick): CliProfile[] {
  return props.accounts?.profilesForAgent(pick.cli) ?? []
}

/** The stored account when no listed account has it (removed, or another
 *  machine's), so the select still shows what is saved. */
function unlistedAccount(pick: RoutingPick): string {
  const account = pick.account
  if (!account) return ''
  return accountsFor(pick).some((p) => p.id === account) ? '' : account
}

function accountBlocked(pick: RoutingPick): boolean {
  const profile = accountsFor(pick).find((p) => p.id === pick.account)
  return isApiKeyProfile(profile) && profile.allowAgents !== true
}

function effortsFor(pick: RoutingPick): readonly string[] {
  const known = specOf(pick.cli)?.knownEfforts ?? []
  return pick.effort && !known.includes(pick.effort) ? [...known, pick.effort] : known
}

/** "Claude Code (Anthropic)" → "Claude Code": the vendor does not fit a narrow select. */
function cliLabel(cli: string): string {
  return (specOf(cli)?.label ?? cli).replace(/\s*\([^()]+\)$/, '')
}

function valueOf(event: Event): string {
  return (event.target as HTMLInputElement | HTMLSelectElement).value
}

function switchScope(next: Scope): void {
  scope.value = next
  error.value = ''
  savedNote.value = false
}
</script>

<template>
  <div class="task-routing" data-testid="task-routing">
    <div class="tr-toolbar">
      <div v-if="hasProject" class="tr-scopes" role="group">
        <button
          v-for="s in (['global', 'project'] as const)" :key="s" type="button" class="tr-scope"
          :class="{ on: scope === s }" :aria-pressed="scope === s" :data-testid="`task-routing-scope-${s}`"
          @click="switchScope(s)"
        >{{ t(`taskRouting.scope.${s}`) }}</button>
      </div>
      <span class="tr-spacer"></span>
      <button type="button" class="tr-btn" data-testid="task-routing-add" @click="addCategory">{{ t('taskRouting.add-category') }}</button>
    </div>

    <SettingsEmptyState v-if="!rows.length" :message="t('taskRouting.empty')" data-testid="task-routing-empty" />

    <SettingsCard v-for="row in rows" :key="row.id" class="tr-cat" :class="{ 'tr-cat--inherited': row.inherited }" data-testid="task-routing-category">
      <div class="tr-cat-head">
        <template v-if="row.editable">
          <label class="tr-field tr-name">
            <span class="tr-label">{{ t('taskRouting.name') }}</span>
            <input v-model="row.cat.name" type="text" spellcheck="false" maxlength="64" data-testid="task-routing-name" @input="edited" />
          </label>
          <label class="tr-field tr-hint">
            <span class="tr-label">{{ t('taskRouting.hint') }}</span>
            <input v-model="row.cat.hint" type="text" maxlength="500" :placeholder="t('taskRouting.hint-placeholder')" data-testid="task-routing-hint" @input="edited" />
          </label>
        </template>
        <div v-else class="tr-readonly">
          <strong>{{ row.cat.name }}</strong>
          <span v-if="row.cat.hint" class="tr-muted">{{ row.cat.hint }}</span>
        </div>
        <div class="tr-cat-actions">
          <span v-if="row.overrides" class="tr-tag tr-tag--own" data-testid="task-routing-overrides">{{ t('taskRouting.tag-project') }}</span>
          <span v-else-if="row.inherited" class="tr-tag">{{ t('taskRouting.tag-global') }}</span>
          <template v-if="movable(row)">
            <button type="button" class="tr-icon" :disabled="!canMove(row, -1)" :aria-label="t('taskRouting.move-up')" :title="t('taskRouting.move-up')" data-testid="task-routing-up" @click="moveCategory(row, -1)">↑</button>
            <button type="button" class="tr-icon" :disabled="!canMove(row, 1)" :aria-label="t('taskRouting.move-down')" :title="t('taskRouting.move-down')" data-testid="task-routing-down" @click="moveCategory(row, 1)">↓</button>
          </template>
          <button v-if="row.inherited" type="button" class="tr-btn" data-testid="task-routing-customize" @click="customize(row)">{{ t('taskRouting.customize') }}</button>
          <button v-else-if="row.overrides" type="button" class="tr-btn" data-testid="task-routing-use-global" @click="removeCategory(row)">{{ t('taskRouting.use-global') }}</button>
          <button v-else type="button" class="tr-btn tr-btn--danger" data-testid="task-routing-delete" @click="removeCategory(row)">{{ t('action.delete') }}</button>
        </div>
      </div>

      <ol class="tr-picks">
        <li v-for="(pick, index) in row.cat.picks" :key="index" class="tr-pick" data-testid="task-routing-pick">
          <span class="tr-rank">{{ t('taskRouting.rank', { rank: index + 1 }) }}</span>
          <template v-if="row.editable">
            <label class="tr-field">
              <span class="tr-label">{{ t('commander.create.cli') }}</span>
              <select :value="pick.cli" data-testid="task-routing-cli" @change="setCli(pick, valueOf($event))">
                <option v-if="!specOf(pick.cli)" :value="pick.cli">{{ pick.cli }}</option>
                <option v-for="s in CLI_AGENT_SPECS" :key="s.agentKey" :value="s.agentKey">{{ cliLabel(s.agentKey) }}</option>
              </select>
            </label>
            <label class="tr-field">
              <span class="tr-label">{{ t('commander.create.account') }}</span>
              <select v-model="pick.account" data-testid="task-routing-account" @change="edited">
                <option value="">{{ t('commander.create.account-default') }}</option>
                <option v-if="unlistedAccount(pick)" :value="unlistedAccount(pick)">{{ unlistedAccount(pick) }}</option>
                <option v-for="p in accountsFor(pick)" :key="p.id" :value="p.id">{{ p.name || p.id }}</option>
              </select>
            </label>
            <label class="tr-field">
              <span class="tr-label">{{ t('spawn.model.label') }}</span>
              <input
                v-model.trim="pick.model" type="text" spellcheck="false" :disabled="!supportsModel(specOf(pick.cli)) && !pick.model"
                :placeholder="t('spawn.model.placeholder')" data-testid="task-routing-model" @input="edited"
              />
            </label>
            <label class="tr-field">
              <span class="tr-label">{{ t('spawn.model.effort-label') }}</span>
              <select v-model="pick.effort" :disabled="!supportsEffort(specOf(pick.cli)) && !pick.effort" data-testid="task-routing-effort" @change="edited">
                <option value="">{{ t('spawn.model.effort-default') }}</option>
                <option v-for="e in effortsFor(pick)" :key="e" :value="e">{{ e }}</option>
              </select>
            </label>
            <span class="tr-pick-actions">
              <button type="button" class="tr-icon" :disabled="index === 0" :aria-label="t('taskRouting.move-up')" :title="t('taskRouting.move-up')" data-testid="task-routing-pick-up" @click="movePick(row.cat, index, -1)">↑</button>
              <button type="button" class="tr-icon" :disabled="index === row.cat.picks.length - 1" :aria-label="t('taskRouting.move-down')" :title="t('taskRouting.move-down')" data-testid="task-routing-pick-down" @click="movePick(row.cat, index, 1)">↓</button>
              <button type="button" class="tr-icon" :disabled="row.cat.picks.length <= 1" :aria-label="t('action.remove')" :title="t('action.remove')" data-testid="task-routing-pick-remove" @click="removePick(row.cat, index)">×</button>
            </span>
            <p v-if="accountBlocked(pick)" class="tr-note" data-testid="task-routing-account-note">{{ t('pane.routing.reason.agents-not-allowed') }}</p>
          </template>
          <span v-else class="tr-summary">{{ [cliLabel(pick.cli), pick.model, pick.effort].filter(Boolean).join(' · ') }}</span>
        </li>
      </ol>
      <button
        v-if="row.editable" type="button" class="tr-btn tr-add-pick" :disabled="row.cat.picks.length >= MAX_PICKS"
        data-testid="task-routing-add-pick" @click="addPick(row.cat)"
      >{{ t('taskRouting.add-pick') }}</button>
    </SettingsCard>

    <div class="tr-footer">
      <p v-if="error" class="tr-error" role="alert" data-testid="task-routing-error">{{ error }}</p>
      <span v-else-if="savedNote && !dirty" class="tr-muted" role="status">{{ t('taskRouting.saved') }}</span>
      <span class="tr-spacer"></span>
      <button type="button" class="tr-btn" :disabled="busy || !dirty" data-testid="task-routing-discard" @click="discard">{{ t('action.discard') }}</button>
      <button type="button" class="tr-btn tr-btn--primary" :disabled="busy || !dirty" data-testid="task-routing-save" @click="save">{{ t('action.save') }}</button>
    </div>
  </div>
</template>

<style scoped>
.task-routing { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.tr-toolbar, .tr-footer { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.tr-spacer { flex: 1; }
.tr-scopes { display: inline-flex; border: 1px solid var(--border-default); border-radius: 6px; overflow: hidden; }
.tr-scope {
  border: 0; background: transparent; color: var(--text-secondary); font-size: var(--font-xs);
  padding: 5px 12px; cursor: pointer;
}
.tr-scope + .tr-scope { border-left: 1px solid var(--border-default); }
.tr-scope.on { background: var(--bg-hover); color: var(--text-primary); font-weight: 600; }
.tr-btn {
  border-radius: 5px; font-size: var(--font-xs); padding: 5px 10px; cursor: pointer;
  border: 1px solid var(--border-default); background: transparent; color: var(--text-primary); white-space: nowrap;
}
.tr-btn:hover:not(:disabled) { border-color: var(--border-strong); }
.tr-btn:disabled { opacity: 0.55; cursor: not-allowed; }
.tr-btn--primary { background: var(--accent-emphasis); border-color: var(--accent-emphasis); color: var(--text-on-accent, #fff); }
.tr-btn--primary:hover:not(:disabled) { background: var(--accent-fg); border-color: var(--accent-fg); }
.tr-btn--primary:disabled { background: transparent; border-color: var(--border-default); color: var(--text-secondary); opacity: 1; }
.tr-btn--danger { color: var(--danger-fg, #d9534f); }
.tr-icon {
  width: 24px; height: 24px; padding: 0; border-radius: 4px; cursor: pointer; font-size: var(--font-xs);
  border: 1px solid var(--border-default); background: transparent; color: var(--text-secondary);
}
.tr-icon:hover:not(:disabled) { border-color: var(--border-strong); color: var(--text-primary); }
.tr-icon:disabled { opacity: 0.35; cursor: not-allowed; }
.tr-cat { padding: 12px 14px; }
.tr-cat--inherited { background: transparent; }
.tr-cat-head { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; }
.tr-cat-actions { display: flex; align-items: center; gap: 4px; margin-left: auto; flex-wrap: wrap; }
.tr-field { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.tr-label { font-size: 11px; color: var(--text-secondary); }
.tr-name { flex: 0 1 180px; }
.tr-hint { flex: 1 1 220px; }
.tr-field input, .tr-field select {
  background: var(--bg-base); border: 1px solid var(--border-default); border-radius: var(--radius-sm);
  color: var(--text-primary); font-size: var(--font-xs); padding: 4px 8px; min-width: 0; width: 100%; box-sizing: border-box;
}
.tr-field input:disabled, .tr-field select:disabled { opacity: 0.55; }
.tr-readonly { display: flex; flex-direction: column; gap: 2px; min-width: 0; font-size: var(--font-sm); color: var(--text-primary); }
.tr-muted { font-size: var(--font-xs); color: var(--text-secondary); }
.tr-tag {
  flex: none; padding: 1px 6px; border-radius: 4px; font-size: 11px; color: var(--text-secondary); background: var(--bg-hover);
}
.tr-tag--own { color: var(--accent-fg); }
.tr-picks { list-style: none; margin: 10px 0 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.tr-pick {
  display: grid; grid-template-columns: 78px repeat(4, minmax(0, 1fr)) auto; gap: 8px; align-items: end;
}
.tr-rank { font-size: var(--font-xs); color: var(--text-secondary); padding-bottom: 5px; }
.tr-pick-actions { display: inline-flex; gap: 2px; }
.tr-note { grid-column: 2 / -1; margin: 0; font-size: 11px; color: var(--warning-fg, #c08a1e); }
.tr-summary { grid-column: 2 / -1; font-size: var(--font-xs); color: var(--text-primary); padding-bottom: 5px; }
.tr-add-pick { margin-top: 10px; }
.tr-error { margin: 0; font-size: var(--font-xs); color: var(--danger-fg, #d9534f); }
@media (max-width: 960px) {
  .tr-pick { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .tr-rank, .tr-pick-actions, .tr-note, .tr-summary { grid-column: 1 / -1; }
}
</style>
