<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { useBackend } from '../../composables/useBackend'
import {
  NOTHING_TO_READ, hasHidden, rowTitle, rowValues, sideText, withDots,
  type ChangeDetail, type ChangeLogRow,
} from '../../lib/changeLog'
import SettingsEmptyState from './SettingsEmptyState.vue'
import SettingsSection from './SettingsSection.vue'

/**
 * What agents changed, newest first and by day. A row opens to what it was and
 * what it is now; one that can be taken back has a button for it.
 */
const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send' | 'status'>
}>()

const { t, locale } = useI18n()

const rows = ref<ChangeLogRow[]>([])
const total = ref(0)
const loaded = ref(false)
const loadFailed = ref(false)
const query = ref('')
const undoable = ref(false)

/** How far into the backend's list the page is: one taken back here is no longer among those that can be. */
const listed = computed(() => rows.value.filter((row) => !undoable.value || row.undo === 'yes').length)

/** Only the newest request may fill the list. */
let asked = 0

async function load(more = false): Promise<void> {
  const mine = ++asked
  const offset = more ? listed.value : 0
  let page: { changes: ChangeLogRow[]; total: number } | undefined
  try {
    const res = await props.backend.send<{ changes: ChangeLogRow[]; total: number }>('change_log.list', {
      lang: locale.value, query: query.value, undoable: undoable.value, offset,
    })
    if (res.ok) page = res.payload ?? undefined
  } catch {
    // Said below.
  }
  if (mine !== asked) return
  loaded.value = true
  loadFailed.value = !page
  if (!page) return
  // One made since moves the rest down: a row already here is not shown twice.
  const here = new Set(more ? rows.value.map(rowKey) : [])
  rows.value = [...(more ? rows.value : []), ...page.changes.filter((row) => !here.has(rowKey(row)))]
  total.value = page.total
}

watch(() => props.backend.status.value === 'connected', (up) => { if (up) void load() }, { immediate: true })
watch([undoable, locale], () => { void load() })

let typing: ReturnType<typeof setTimeout> | undefined
watch(query, () => {
  clearTimeout(typing)
  typing = setTimeout(() => { void load() }, 250)
})
onBeforeUnmount(() => {
  clearTimeout(typing)
  asked++
})

function rowKey(row: ChangeLogRow): string {
  return `${row.source}:${row.id}`
}

// ── Days and times ──────────────────────────────────────────────────────────
function dayStart(ms: number): number {
  return new Date(ms).setHours(0, 0, 0, 0)
}

function dayLabel(start: number): string {
  const ago = Math.round((dayStart(Date.now()) - start) / 86_400_000)
  if (ago === 0 || ago === 1) return new Intl.RelativeTimeFormat(locale.value, { numeric: 'auto' }).format(ago ? -1 : 0, 'day')
  return new Date(start).toLocaleDateString(locale.value, { year: 'numeric', month: 'long', day: 'numeric' })
}

function clock(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString(locale.value, { hour: '2-digit', minute: '2-digit' })
}

function undoneText(row: ChangeLogRow): string {
  if (!row.undone_ts) return t('changeLog.undone')
  const time = dayStart(row.undone_ts * 1000) === dayStart(Date.now())
    ? clock(row.undone_ts)
    : new Date(row.undone_ts * 1000).toLocaleString(locale.value, { dateStyle: 'short', timeStyle: 'short' })
  return row.undone_by ? t('changeLog.undoneBy', { who: row.undone_by, time }) : t('changeLog.undoneByYou', { time })
}

const days = computed(() => {
  const out: Array<{ start: number; rows: ChangeLogRow[] }> = []
  for (const row of rows.value) {
    const start = dayStart(row.ts * 1000)
    const last = out.at(-1)
    if (last?.start === start) last.rows.push(row)
    else out.push({ start, rows: [row] })
  }
  return out
})

// ── One row opened ──────────────────────────────────────────────────────────
const open = ref('')
const details = ref<Record<string, ChangeDetail | 'failed'>>({})

async function toggle(row: ChangeLogRow): Promise<void> {
  const key = rowKey(row)
  open.value = open.value === key ? '' : key
  if (!open.value || row.source === 'setting' || (details.value[key] && details.value[key] !== 'failed')) return
  let held: ChangeDetail | undefined
  try {
    const res = await props.backend.send<ChangeDetail & { ok: boolean }>('change_log.detail', { id: row.id })
    if (res.ok && res.payload?.ok) held = res.payload
  } catch {
    // Said in the row.
  }
  details.value[key] = held ?? 'failed'
}

function sides(row: ChangeLogRow): { before: string; after: string; hidden: boolean; missing: string } | null {
  const short = rowValues(t, row)
  if (row.source === 'setting') return { before: short.was, after: short.now, hidden: false, missing: '' }
  const held = details.value[rowKey(row)]
  if (!held || held === 'failed') return null
  // Nothing in it differs to the eye: all of it, as it was recorded.
  const before = sideText(t, held.before, held.after) || short.was || sideText(t, held.before, null)
  const after = sideText(t, held.after, held.before) || short.now
  return {
    before: withDots(before),
    after: withDots(after),
    hidden: hasHidden(before + after),
    // A chat's commander is recorded by its id, which says nothing here.
    missing: before || row.undo !== 'no' || (row.kind === 'group_chat.update' && held.before) ? '' : t(held.new ? 'changeLog.nothingBefore' : 'changeLog.noBefore'),
  }
}

const opened = computed(() => {
  const row = rows.value.find((r) => rowKey(r) === open.value)
  return row ? sides(row) : null
})

// ── Taking one back ─────────────────────────────────────────────────────────
const undoing = ref('')
const refused = ref<Record<string, string>>({})

async function undo(row: ChangeLogRow): Promise<void> {
  if (undoing.value) return
  const key = rowKey(row)
  undoing.value = key
  delete refused.value[key]
  let out: { ok: boolean; code?: string; error?: string } | undefined
  try {
    const res = await props.backend.send<{ ok: boolean; code?: string; error?: string }>(
      'change_log.undo', { source: row.source, id: row.id })
    if (res.ok) out = res.payload ?? undefined
  } catch {
    // Said in the row.
  }
  undoing.value = ''
  // The list may have been read again meanwhile.
  const shown = rows.value.find((r) => rowKey(r) === key)
  if (out?.ok) {
    if (shown?.undo === 'yes' && undoable.value) total.value--
    if (shown) Object.assign(shown, { undo: 'undone', undone_ts: Date.now() / 1000, undone_by: '' })
  } else {
    refused.value[key] = out?.code === 'changed' || out?.code === 'gone'
      ? t(`changeLog.${out.code}`)
      : t('changeLog.failed', { reason: out?.error || t('guard.error.generic') })
  }
}
</script>

<template>
  <section class="change-log">
    <div class="cl-bar">
      <div class="cl-filters" role="group" :aria-label="t('changeLog.title')">
        <button type="button" class="cl-chip" :class="{ on: !undoable }" :aria-pressed="!undoable" data-testid="change-log-all" @click="undoable = false">{{ t('changeLog.filterAll') }}</button>
        <button type="button" class="cl-chip" :class="{ on: undoable }" :aria-pressed="undoable" data-testid="change-log-undoable" @click="undoable = true">{{ t('changeLog.filterUndo') }}</button>
      </div>
      <input v-model="query" type="search" class="cl-search" name="query" maxlength="200" autocomplete="off" spellcheck="false" :placeholder="t('changeLog.search')" :aria-label="t('changeLog.search')" data-testid="change-log-search" />
    </div>

    <p v-if="loadFailed" class="cl-error" role="alert" data-testid="change-log-load-failed">{{ t('error.load-failed') }}</p>
    <SettingsEmptyState v-else-if="loaded && !rows.length" :message="t(query.trim() || undoable ? 'changeLog.noMatch' : 'changeLog.empty')" data-testid="change-log-empty" />

    <SettingsSection v-for="day in days" :key="day.start" :label="dayLabel(day.start)">
      <ul class="cl-list">
        <li v-for="row in day.rows" :key="rowKey(row)" class="cl-row" data-testid="change-log-row" :data-change="row.id">
          <div class="cl-head">
            <button type="button" class="cl-main" :disabled="NOTHING_TO_READ.has(row.kind)" :aria-expanded="open === rowKey(row)" data-testid="change-log-open" @click="toggle(row)">
              <span class="cl-time">{{ clock(row.ts) }}</span>
              <span class="cl-text">
                <span class="cl-title">{{ rowTitle(t, row).what }}<span v-if="rowTitle(t, row).name" class="cl-name">{{ rowTitle(t, row).name }}</span></span>
                <span class="cl-meta">
                  <span>{{ row.who || t('settings-agent.an-agent') }}</span>
                  <span v-if="rowValues(t, row).was || rowValues(t, row).now">{{ [rowValues(t, row).was, rowValues(t, row).now].filter(Boolean).join(' → ') }}</span>
                </span>
              </span>
            </button>
            <span v-if="row.broke_off" class="cl-pill" data-testid="change-log-broke-off">{{ t('changeLog.brokeOff') }}</span>
            <span v-if="row.read_outside" class="cl-pill">{{ t('changeLog.filterOutside') }}</span>
            <span v-if="row.cannot_undo" class="cl-pill" data-testid="change-log-cannot-undo">{{ row.cannot_undo }}</span>
            <button v-if="row.undo === 'yes'" type="button" class="cl-btn" :disabled="!!undoing" data-testid="change-log-undo" @click="undo(row)">{{ t('changeLog.undo') }}</button>
            <span v-else-if="row.undo === 'undone'" class="cl-undone" data-testid="change-log-undone">{{ undoneText(row) }}</span>
          </div>
          <p v-if="refused[rowKey(row)]" class="cl-error cl-inset" role="alert" data-testid="change-log-refused">{{ refused[rowKey(row)] }}</p>
          <div v-if="open === rowKey(row)" class="cl-detail" data-testid="change-log-detail">
            <template v-if="opened">
              <template v-if="opened.before">
                <span class="cl-label">{{ t('changeLog.before') }}</span>
                <pre class="cl-content" data-testid="change-log-before">{{ opened.before }}</pre>
              </template>
              <p v-else-if="opened.missing" class="cl-note" data-testid="change-log-missing">{{ opened.missing }}</p>
              <template v-if="opened.after">
                <span class="cl-label">{{ t('changeLog.after') }}</span>
                <pre class="cl-content" data-testid="change-log-after">{{ opened.after }}</pre>
              </template>
              <p v-if="opened.hidden" class="cl-note">{{ t('changeLog.hidden') }}</p>
              <p v-if="row.undo === 'no' && opened.before && !row.cannot_undo" class="cl-note" data-testid="change-log-no-undo">{{ t('changeLog.noUndo') }}</p>
            </template>
            <p v-else-if="details[rowKey(row)] === 'failed'" class="cl-error" role="alert">{{ t('error.load-failed') }}</p>
          </div>
        </li>
      </ul>
    </SettingsSection>

    <button v-if="rows.length && total > listed" type="button" class="cl-btn cl-more" data-testid="change-log-more" @click="load(true)">{{ t('announce.load-more', { count: total - listed }) }}</button>
  </section>
</template>

<style scoped>
.change-log { display: flex; flex-direction: column; }
.cl-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.cl-filters { display: flex; flex-wrap: wrap; gap: 8px; }
.cl-chip {
  border: 1px solid var(--border-default);
  border-radius: var(--radius-pill);
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--font-xs);
  padding: 4px 12px;
  cursor: pointer;
}
.cl-chip:hover { border-color: var(--border-strong); color: var(--text-primary); }
.cl-chip.on { border-color: var(--accent-emphasis); color: var(--accent-fg); font-weight: 600; }
.cl-search {
  flex: 0 1 240px;
  min-width: 140px;
  background: var(--bg-base);
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  color: var(--text-primary);
  font-size: var(--font-xs);
  padding: 5px 10px;
}
.cl-search:hover { border-color: var(--border-strong); }
.cl-search:focus { border-color: var(--accent-focus); }
.cl-search:focus:not(:focus-visible) { outline: none; }
.change-log > .settings-empty { margin-top: var(--space-group); }

.cl-list { display: flex; flex-direction: column; gap: 8px; margin: 0; padding: 0; list-style: none; }
.cl-row {
  border: 1px solid var(--settings-card-border, var(--border-default));
  border-radius: var(--radius-card);
  background: var(--bg-subtle);
}
.cl-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 10px; padding-right: var(--space-row-x); }
.cl-main {
  flex: 1 1 240px;
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 14px;
  padding: 10px 0 10px var(--space-row-x);
  border: none;
  border-radius: var(--radius-card);
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.cl-main:disabled { cursor: default; }
.cl-time { flex-shrink: 0; font-size: var(--font-xs); color: var(--text-secondary); font-variant-numeric: tabular-nums; }
.cl-text { min-width: 0; display: flex; flex-direction: column; gap: 2px; overflow-wrap: anywhere; }
.cl-title { font-size: var(--font-sm); font-weight: 600; color: var(--text-primary); }
.cl-name { margin-inline-start: 8px; }
.cl-meta { display: flex; flex-wrap: wrap; gap: 0 12px; font-size: var(--font-xs); color: var(--text-secondary); }
.cl-pill {
  font-size: var(--font-xs);
  font-weight: 600;
  border-radius: 999px;
  padding: 1px 8px;
  color: var(--attention-on-subtle);
  background: var(--attention-subtle);
  border: 1px solid var(--attention-muted);
}
.cl-undone { font-size: var(--font-xs); color: var(--text-secondary); }
.cl-btn {
  border: 1px solid var(--border-default);
  border-radius: 5px;
  background: transparent;
  color: var(--text-primary);
  font-size: var(--font-xs);
  padding: 5px 10px;
  cursor: pointer;
}
.cl-btn:hover:not(:disabled) { border-color: var(--border-strong); }
.cl-btn:disabled { opacity: 0.6; cursor: not-allowed; }
.cl-more { align-self: center; margin-top: var(--space-group); }

.cl-detail { display: flex; flex-direction: column; gap: 6px; padding: 10px var(--space-row-x); border-top: 1px solid var(--settings-card-divider, var(--border-muted)); }
.cl-label { font-size: var(--font-xs); font-weight: 600; color: var(--text-secondary); }
.cl-content {
  margin: 0;
  max-height: 260px;
  overflow: auto;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--bg-muted);
  color: var(--text-primary);
  font-family: var(--font-mono, monospace);
  font-size: var(--font-xs);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  user-select: text;
}
.cl-note { margin: 0; font-size: var(--font-xs); color: var(--text-secondary); line-height: 1.5; }
.cl-error { margin: 8px 0 0; font-size: var(--font-xs); color: var(--danger-fg); overflow-wrap: anywhere; }
.cl-inset { margin: 0; padding: 0 var(--space-row-x) 10px; }
</style>
