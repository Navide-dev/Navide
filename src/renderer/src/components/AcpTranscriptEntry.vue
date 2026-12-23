<script setup lang="ts">
// One transcript entry of an ACP pane. Its own component so a streamed chunk
// re-renders only the entry it lands in, never the whole transcript; the
// entry's text arrives in bounded parts (lib/acpPane.ts ACP_PART_MAX), so a
// long reply grows by appending, not by rewriting one ever-longer node.
//
// Besides text it draws what the agent reports about its work, in place in
// the conversation: the turn's plan (one card, updated in place), a mode
// change (a divider), and the files a tool call changes (a row each, opening
// onto its diff). What the agent did not send is not drawn.
import { computed, reactive } from 'vue'
import { vTruncate } from '@navide/plugin-ui/foundation'
import {
  diffStat,
  displayPath,
  entryText,
  lineDiff,
  modeName,
  planProgress,
  type AcpMode,
  type TranscriptEntry,
} from '../lib/acpPane'
import AcpStatusIcon from './AcpStatusIcon.vue'

const props = withDefaults(defineProps<{ entry: TranscriptEntry; modes?: AcpMode[]; cwd?: string }>(), {
  modes: () => [],
  cwd: '',
})

/** Diff lines shown per step when a file is open: a long diff loads in parts. */
const DIFF_PAGE_LINES = 400

const progress = computed(() => planProgress(props.entry.plan ?? []))

const files = computed(() => (props.entry.diffs ?? []).map((d) => {
  const lines = lineDiff(d.oldText, d.newText)
  return { path: d.path, shown: displayPath(d.path, props.cwd), created: d.oldText === null, lines, stat: diffStat(lines) }
}))

// Per file (by index): how many diff lines are shown; absent = closed.
const open = reactive<Record<number, number>>({})
function toggle(k: number): void {
  if (open[k]) delete open[k]
  else open[k] = DIFF_PAGE_LINES
}

const fileVerb = computed(() => {
  const s = props.entry.status
  if (s === 'completed') return 'pane.acp.file-changed'
  if (s === 'failed') return 'pane.acp.file-failed'
  return 'pane.acp.file-changing'
})
</script>

<template>
  <div class="acp-entry" :data-role="entry.role">
    <div v-if="entry.role === 'plan'" class="acp-plan" data-testid="acp-plan">
      <div class="acp-plan-head">
        <span>{{ $t('pane.acp.plan') }}</span>
        <span class="acp-plan-count" data-testid="acp-plan-count">{{ progress.done }}/{{ progress.total }}</span>
      </div>
      <ol class="acp-plan-steps">
        <li v-for="(step, k) in entry.plan" :key="k" :data-status="step.status">
          <AcpStatusIcon :status="step.status" />
          <span class="acp-plan-step">{{ step.content }}</span>
        </li>
      </ol>
    </div>
    <div v-else-if="entry.role === 'mode'" class="acp-mode-divider" data-testid="acp-mode-divider">
      <span>{{ $t('pane.acp.mode-changed', { mode: modeName(modes, entry.modeId ?? '') }) }}</span>
    </div>
    <template v-else-if="entry.role === 'tool' && files.length">
      <div v-for="(file, k) in files" :key="k" class="acp-file" :data-open="!!open[k]" data-testid="acp-file">
        <button type="button" class="acp-file-row" :aria-expanded="!!open[k]" @click="toggle(k)">
          <span class="acp-chevron" aria-hidden="true">{{ open[k] ? '▾' : '▸' }}</span>
          <span class="acp-file-verb">{{ $t(fileVerb) }}</span>
          <span v-truncate class="acp-file-path">{{ file.shown }}</span>
          <span v-if="file.created" class="acp-file-new">{{ $t('pane.acp.file-new') }}</span>
          <span class="acp-added">+{{ file.stat.added }}</span>
          <span class="acp-removed">−{{ file.stat.removed }}</span>
          <AcpStatusIcon v-if="entry.status" :status="entry.status" />
        </button>
        <div v-if="open[k]" class="acp-diff" data-testid="acp-diff">
          <div
            v-for="(line, n) in file.lines.slice(0, open[k])"
            :key="n"
            class="acp-diff-line"
            :data-op="line.op"
          ><span class="acp-diff-op" aria-hidden="true">{{ line.op }}</span>{{ line.text }}</div>
          <button
            v-if="file.lines.length > open[k]"
            type="button"
            class="acp-diff-more"
            data-testid="acp-diff-more"
            @click="open[k] += DIFF_PAGE_LINES"
          >{{ $t('pane.acp.diff-more', { count: file.lines.length - open[k] }) }}</button>
        </div>
      </div>
    </template>
    <span v-else-if="entry.role === 'picked'" data-testid="acp-picked">{{ $t('pane.acp.picked', { label: entry.parts.join('') }) }}</span>
    <template v-else-if="entry.role === 'tool'">
      <span class="acp-tool">{{ entryText(entry) }}</span>
      <AcpStatusIcon v-if="entry.status" :status="entry.status" class="acp-tool-status" />
    </template>
    <template v-else>
      <span v-for="(part, j) in entry.parts" :key="j">{{ part }}</span>
      <small v-if="entry.delivery === 'unsent'" class="acp-delivery" data-testid="acp-unsent">{{ $t('pane.acp.unsent') }}</small>
      <small v-else-if="entry.delivery === 'unconfirmed'" class="acp-delivery" data-testid="acp-unconfirmed">{{ $t('pane.acp.unconfirmed') }}</small>
    </template>
  </div>
</template>

<style scoped>
.acp-entry { white-space: pre-wrap; word-break: break-word; margin-bottom: 8px; }
.acp-entry[data-role='user'] { color: var(--text-secondary); border-left: 2px solid var(--border-default); padding-left: 6px; }
.acp-entry[data-role='thought'] { color: var(--text-secondary); font-style: italic; }
.acp-entry[data-role='notice'] { color: var(--danger-fg); }
.acp-entry[data-role='picked'] { color: var(--text-secondary); }
.acp-entry[data-role='plan'],
.acp-entry[data-role='mode'] { white-space: normal; }
.acp-tool { font-size: var(--font-xs); }
.acp-delivery {
  margin-left: 6px;
  color: var(--danger-fg);
  font-size: var(--font-2xs);
}

.acp-tool-status { margin-left: 6px; vertical-align: -1px; }

.acp-plan {
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  padding: 6px 10px;
  background: var(--bg-elevated);
  font-size: var(--font-xs);
}
.acp-plan-head { display: flex; gap: 6px; font-weight: 600; margin-bottom: 4px; }
.acp-plan-count { color: var(--text-secondary); font-weight: 400; font-variant-numeric: tabular-nums; }
.acp-plan-steps { list-style: none; margin: 0; padding: 0; }
.acp-plan-steps li { display: flex; align-items: baseline; gap: 6px; padding: 1px 0; }
.acp-plan-steps li[data-status='completed'] .acp-plan-step { color: var(--text-secondary); text-decoration: line-through; }
.acp-plan-steps li[data-status='in_progress'] .acp-plan-step { font-weight: 600; }

.acp-mode-divider {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--font-2xs);
  color: var(--text-secondary);
}
.acp-mode-divider::before,
.acp-mode-divider::after { content: ''; flex: 1; border-top: 1px dashed var(--border-muted); }

.acp-file { white-space: normal; }
.acp-file + .acp-file { margin-top: 4px; }
.acp-file-row {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  min-width: 0;
  padding: 3px 8px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  background: none;
  color: var(--text-primary);
  font: inherit;
  font-size: var(--font-xs);
  text-align: left;
  cursor: pointer;
}
.acp-file-row:hover { background: var(--bg-elevated); }
.acp-file[data-open='true'] .acp-file-row { border-bottom-left-radius: 0; border-bottom-right-radius: 0; }
.acp-chevron { width: 10px; flex: none; color: var(--text-secondary); }
.acp-file-verb { flex: none; color: var(--text-secondary); }
.acp-file-path {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-family: var(--font-mono, monospace);
}
.acp-file-new { flex: none; color: var(--text-secondary); font-size: var(--font-2xs); }
.acp-added, .acp-removed { flex: none; font-family: var(--font-mono, monospace); font-variant-numeric: tabular-nums; }
.acp-added { color: var(--success-fg); }
.acp-removed { color: var(--danger-fg); }
.acp-diff {
  max-height: 360px;
  overflow: auto;
  padding: 4px 0;
  border: 1px solid var(--border-muted);
  border-top: none;
  border-radius: 0 0 var(--radius-sm) var(--radius-sm);
  background: var(--bg-elevated);
  font-family: var(--font-mono, monospace);
  font-size: var(--font-2xs);
}
.acp-diff-line { padding: 0 8px; white-space: pre; min-width: max-content; }
.acp-diff-line[data-op='+'] { background: color-mix(in srgb, var(--success-fg) 14%, transparent); }
.acp-diff-line[data-op='-'] { background: color-mix(in srgb, var(--danger-fg) 14%, transparent); }
.acp-diff-op { display: inline-block; width: 1.5ch; color: var(--text-secondary); user-select: none; }
.acp-diff-more {
  margin: 4px 8px 0;
  padding: 0;
  border: none;
  background: none;
  color: var(--accent-focus);
  font: inherit;
  cursor: pointer;
}
</style>
