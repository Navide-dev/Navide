<script setup lang="ts">
// The sidebar's Commanders tab (0.2.51): every commander with its dispatched
// panes and their detected states, plus the panes no commander owns. Clicking a
// commander opens its detail modal; clicking a pane focuses it.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { dispatchedNodes, useCommanders } from '../composables/useCommanders'
import { COMMANDER_STATES, type CommanderState, type CommanderSummary, type CommanderTreeNode } from '../lib/commander'
import { commanderStateClass } from '../lib/commanderView'

export interface CommanderListPane {
  id: string
  name: string
}

const props = defineProps<{
  /** The window's panes, for the "unassigned" list. */
  panes: CommanderListPane[]
  /** agent_key → the CLI's display name. */
  agentLabel: (agentKey: string) => string
}>()

const emit = defineEmits<{ (e: 'focus-pane', paneId: string): void }>()

const { t } = useI18n()
const store = useCommanders()

/** Folded commanders; unfolded by default so the dispatch tree shows. */
const folded = ref(new Set<string>())
function toggleFold(id: string): void {
  const next = new Set(folded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  folded.value = next
}

interface Row { node: CommanderTreeNode; depth: number }

function rowsOf(c: CommanderSummary): Row[] {
  const out: Row[] = []
  const walk = (nodes: CommanderTreeNode[], depth: number): void => {
    for (const node of nodes) {
      if (node.closed_at) continue
      out.push({ node, depth })
      walk(node.children, depth + 1)
    }
  }
  const tree = store.trees.value[c.id]
  if (tree) walk(tree.root.children, 0)
  return out
}

function workingCount(c: CommanderSummary): number {
  return dispatchedNodes(store.trees.value[c.id]).filter((n) => !n.closed_at && n.state !== 'gone').length
}

function subLine(c: CommanderSummary): string {
  const agent = props.agentLabel(c.agent_key)
  const count = workingCount(c)
  if (count > 0) return t('commander.list.sub-working', { agent, count })
  return c.body_live ? t('commander.list.sub-standby', { agent }) : t('commander.list.sub-no-body', { agent })
}

/** The commander's own light: the most urgent state among its dispatches. */
const URGENCY: CommanderState[] = ['stalled', 'waiting', 'working', 'idle', 'reported']
function commanderDot(c: CommanderSummary): string {
  const counts = c.dispatch_counts ?? {}
  const live = dispatchedNodes(store.trees.value[c.id]).filter((n) => !n.closed_at)
  for (const s of URGENCY) if (live.some((n) => n.state === s) || (counts[s] ?? 0) > 0) return commanderStateClass(s)
  return c.body_live ? 'is-idle' : 'is-gone'
}

/** Open dispatches per state, for the counts beside the commander's name. */
function stateCounts(c: CommanderSummary): { state: CommanderState; count: number }[] {
  const tree = store.trees.value[c.id]
  const live = dispatchedNodes(tree).filter((n) => !n.closed_at)
  return COMMANDER_STATES.filter((s) => s !== 'gone')
    .map((s) => ({ state: s, count: tree ? live.filter((n) => n.state === s).length : (c.dispatch_counts?.[s] ?? 0) }))
    .filter((x) => x.count > 0)
}

const unassigned = computed(() => {
  const owned = new Set<string>([...store.paneMarks.value.keys(), ...store.bodyPanes.value.keys()])
  return props.panes.filter((p) => !owned.has(p.id))
})
</script>

<template>
  <div class="cmd-list" data-testid="commander-list">
    <div class="cmd-list-head">
      <span class="cmd-list-title">{{ t('commander.list.title') }}</span>
      <button class="cmd-new" data-testid="commander-new" @click="store.openCreate()">{{ t('commander.list.new') }}</button>
    </div>
    <div v-if="store.listError.value" class="cmd-error">{{ t('commander.list.error', { error: store.listError.value }) }}</div>
    <div v-else-if="store.loaded.value && !store.commanders.value.length" class="cmd-empty">{{ t('commander.list.empty') }}</div>
    <ul class="cmd-items">
      <li
        v-for="c in store.commanders.value"
        :key="c.id"
        class="cmd-item"
        :class="{ active: store.detailId.value === c.id }"
        data-testid="commander-item"
      >
        <div class="cmd-row" role="button" :title="c.duty" @click="store.openDetail(c.id)">
          <span class="cmd-icon" :style="{ background: c.color || 'var(--accent-emphasis)' }" aria-hidden="true">{{ c.icon || '◎' }}</span>
          <span class="cmd-text">
            <span class="cmd-name" v-truncate>{{ c.name }}</span>
            <span class="cmd-sub" v-truncate>{{ subLine(c) }}</span>
          </span>
          <span v-if="stateCounts(c).length" class="cmd-counts" data-testid="commander-counts">
            <span
              v-for="x in stateCounts(c)"
              :key="x.state"
              class="cmd-count"
              :class="commanderStateClass(x.state)"
              :title="t(`commander.state.${x.state}`)"
            >{{ x.count }}</span>
          </span>
          <span v-else class="cmd-dot" :class="commanderDot(c)" aria-hidden="true"></span>
          <button
            v-if="rowsOf(c).length"
            class="cmd-fold"
            :title="folded.has(c.id) ? t('commander.list.expand') : t('commander.list.collapse')"
            :aria-expanded="!folded.has(c.id)"
            @click.stop="toggleFold(c.id)"
          >{{ folded.has(c.id) ? '▸' : '▾' }}</button>
        </div>
        <ul v-if="!folded.has(c.id)" class="cmd-children">
          <li
            v-for="{ node, depth } in rowsOf(c)"
            :key="node.pane_id"
            class="cmd-child"
            :style="depth ? { paddingLeft: 40 + depth * 16 + 'px' } : undefined"
            role="button"
            data-testid="commander-child"
            :title="node.task"
            @click="emit('focus-pane', node.pane_id)"
          >
            <span class="cmd-dot" :class="commanderStateClass(node.state)" aria-hidden="true"></span>
            <span class="cmd-child-name" v-truncate>{{ node.name || node.pane_id }}</span>
            <span class="cmd-state-chip" :class="commanderStateClass(node.state)">{{ t(`commander.state.${node.state}`) }}</span>
          </li>
        </ul>
      </li>
    </ul>
    <template v-if="unassigned.length">
      <div class="cmd-section">{{ t('commander.list.unassigned') }}</div>
      <ul class="cmd-items">
        <li
          v-for="p in unassigned"
          :key="p.id"
          class="cmd-child cmd-unassigned"
          role="button"
          data-testid="commander-unassigned"
          @click="emit('focus-pane', p.id)"
        >
          <span class="cmd-dot is-gone" aria-hidden="true"></span>
          <span class="cmd-child-name" v-truncate>{{ p.name }}</span>
        </li>
      </ul>
    </template>
  </div>
</template>

<style scoped>
.cmd-list { display: flex; flex-direction: column; gap: 8px; padding: 8px 12px 12px; overflow-y: auto; min-height: 0; flex: 1; }
.cmd-list-head { display: flex; align-items: center; justify-content: space-between; padding: 4px 2px 0; }
.cmd-list-title { font-size: var(--font-2xs); font-weight: 600; color: var(--text-secondary); letter-spacing: 0.3px; }
.cmd-new { display: inline-flex; align-items: center; height: 22px; box-sizing: border-box; background: var(--bg-base); border: 1px solid var(--border-default); border-radius: var(--radius-sm); color: var(--text-secondary); font-size: var(--font-2xs); cursor: pointer; padding: 0 8px; }
.cmd-new:hover { background: var(--bg-subtle); color: var(--text-bright); }
.cmd-error { color: var(--danger-fg); font-size: var(--font-xs); padding: 4px; }
.cmd-empty { color: var(--text-muted); font-size: var(--font-xs); padding: 12px; line-height: var(--lh-base); border: 1px dashed var(--border-default); border-radius: 10px; background: var(--bg-subtle); }
.cmd-items { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
/* Each commander is a card in the sidebar card's frame: the amber commander stripe on its left edge. */
.cmd-item {
  background: linear-gradient(var(--commander-accent), var(--commander-accent)) left top / 3px 100% no-repeat, var(--bg-elevated);
  border: 1px solid var(--border-default);
  border-radius: 10px;
  box-shadow: 0 1px 3px color-mix(in srgb, var(--shadow-overlay) 27%, transparent);
  overflow: hidden;
}
.cmd-item.active { border-color: var(--attention-muted); }
.cmd-row { display: flex; align-items: center; gap: 10px; padding: 10px 12px 10px 14px; cursor: pointer; }
.cmd-row:hover, .cmd-item.active .cmd-row { background: color-mix(in srgb, var(--commander-accent) 6%, transparent); }
.cmd-icon { width: 32px; height: 32px; border-radius: var(--radius-md); display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; color: var(--text-on-emphasis); font-size: var(--font-md); }
.cmd-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1; }
.cmd-name { color: var(--text-bright); font-size: var(--font-sm); font-weight: 600; }
.cmd-sub { color: var(--text-muted); font-size: var(--font-2xs); }
.cmd-name, .cmd-sub, .cmd-child-name { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cmd-counts { display: inline-flex; gap: 4px; flex-shrink: 0; }
.cmd-count { display: inline-flex; align-items: center; gap: 4px; height: 18px; padding: 0 6px; border-radius: var(--radius-sm); font-size: var(--font-2xs); font-weight: 600; font-variant-numeric: tabular-nums; background: color-mix(in srgb, currentColor 12%, transparent); }
.cmd-count::before { content: ""; width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.cmd-fold { width: 20px; height: 20px; flex-shrink: 0; display: inline-flex; align-items: center; justify-content: center; background: none; border: none; border-radius: var(--radius-sm); color: var(--text-muted); cursor: pointer; padding: 0; font-size: var(--font-2xs); }
.cmd-fold:hover { background: var(--bg-muted); }
.cmd-row > .cmd-dot { width: 8px; height: 8px; }
/* Dispatched panes under the card: a rail on the left ties them to the commander. */
.cmd-children { position: relative; list-style: none; margin: 0; padding: 4px 0 6px; border-top: 1px solid var(--border-muted); }
.cmd-children::before { content: ""; position: absolute; left: 30px; top: 8px; bottom: 12px; width: 1px; background: var(--border-muted); }
.cmd-children:empty { display: none; }
.cmd-child { position: relative; display: flex; align-items: center; gap: 8px; height: 28px; box-sizing: border-box; padding: 0 12px 0 40px; cursor: pointer; font-size: var(--font-xs); color: var(--text-primary); min-width: 0; }
.cmd-child:hover { background: var(--bg-muted); }
.cmd-child > .cmd-dot { position: relative; box-shadow: 0 0 0 2px var(--bg-elevated); }
/* A pane its own dispatch opened: the inline padding indents it, the elbow joins it to the rail. */
.cmd-children .cmd-child[style]::after { content: ""; position: absolute; left: 30px; top: 0; width: 14px; height: 14px; border-left: 1px solid var(--border-muted); border-bottom: 1px solid var(--border-muted); border-bottom-left-radius: var(--radius-sm); }
.cmd-unassigned { padding-left: 12px; background: var(--bg-elevated); border: 1px solid var(--border-muted); border-radius: var(--radius-md); }
.cmd-child-name { flex: 1; min-width: 0; }
.cmd-section { font-size: var(--font-2xs); font-weight: 600; color: var(--text-secondary); letter-spacing: 0.3px; padding: 8px 2px 0; }
</style>

<style>
/* Shared by the list, the detail modal, the sidebar rows and the pane header chips. */
.cmd-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; background: var(--text-muted); }
.cmd-state-chip { flex-shrink: 0; font-size: var(--font-2xs); padding: 0 6px; border-radius: 999px; border: 1px solid currentColor; line-height: 16px; white-space: nowrap; }
/* The commander screens' own chips: 20px tall with a soft frame, like the pane header's status badge. */
:is(.cmd-list, .cmd-detail, .cmd-dispatch-card) .cmd-state-chip { display: inline-flex; align-items: center; justify-content: center; box-sizing: border-box; height: 20px; line-height: 1; font-weight: 600; padding: 0 8px; border-radius: var(--radius-sm); border-color: color-mix(in srgb, currentColor 28%, transparent); }
.cmd-dot.is-working, .cmd-state-chip.is-working, .cmd-count.is-working { color: var(--success-fg); }
.cmd-dot.is-working { background: var(--success-fg); }
.cmd-state-chip.is-working { background: var(--success-subtle); }
.cmd-dot.is-waiting { background: var(--attention-fg); }
.cmd-state-chip.is-waiting, .cmd-count.is-waiting { color: var(--attention-fg); background: var(--attention-subtle); }
.cmd-dot.is-reported { background: var(--done-fg); }
.cmd-state-chip.is-reported, .cmd-count.is-reported { color: var(--done-fg); background: color-mix(in srgb, var(--done-fg) 14%, transparent); }
.cmd-dot.is-idle { background: var(--accent-fg); }
.cmd-state-chip.is-idle, .cmd-count.is-idle { color: var(--accent-fg); background: var(--accent-subtle); }
.cmd-dot.is-stalled { background: var(--danger-fg); }
.cmd-state-chip.is-stalled, .cmd-count.is-stalled { color: var(--danger-fg); background: var(--danger-subtle); }
.cmd-dot.is-gone { background: var(--text-muted); }
.cmd-state-chip.is-gone { color: var(--text-muted); background: transparent; }
</style>
