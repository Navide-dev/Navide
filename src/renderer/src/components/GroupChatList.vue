<script setup lang="ts">
// The Commanders tab's "Group chats" section (0.2.52): every group chat with
// its members, its commander and this hour's usage. Clicking one opens the
// chat panel; ＋ opens the create dialog.
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { useGroupChats } from '../composables/useGroupChats'
import { budgetRatio, type GroupChatView } from '../lib/groupChat'

const { t } = useI18n()
const store = useGroupChats()

function commanderName(c: GroupChatView): string {
  if (!c.commander_kind) return ''
  const member = c.members.find((m) => m.pane_id === c.commander_pane)
  return member?.name || ''
}

function subLine(c: GroupChatView): string {
  const count = c.members.length
  const lead = commanderName(c)
  if (!c.commander_kind) return t('groupChat.list.sub-free', { count })
  if (!c.commander_online) return t('groupChat.list.sub-commander-offline', { count })
  return t('groupChat.list.sub', { count, name: lead || t('groupChat.commander.title') })
}
</script>

<template>
  <div class="gc-list" data-testid="group-chat-list">
    <div class="gc-list-head">
      <span class="gc-list-title">{{ t('groupChat.list.title') }}</span>
      <button class="gc-new" data-testid="group-chat-new" @click="store.openCreate()">{{ t('groupChat.list.new') }}</button>
    </div>
    <div v-if="store.listError.value" class="gc-error">{{ t('groupChat.list.error', { error: store.listError.value }) }}</div>
    <div v-else-if="store.loaded.value && !store.chats.value.length" class="gc-empty">{{ t('groupChat.list.empty') }}</div>
    <ul class="gc-items">
      <li
        v-for="c in store.chats.value"
        :key="c.id"
        class="gc-item"
        :class="{ active: store.openId.value === c.id }"
        role="button"
        data-testid="group-chat-item"
        @click="store.open(c.id)"
      >
        <span class="gc-icon" aria-hidden="true">#</span>
        <span class="gc-text">
          <span class="gc-name" v-truncate>{{ c.name }}</span>
          <span class="gc-sub" v-truncate>{{ subLine(c) }}</span>
          <span class="gc-meter" :title="t('groupChat.usage.title', { used: c.used_last_hour.toLocaleString(), total: c.budget_per_hour.toLocaleString() })">
            <span class="gc-meter-fill" :class="{ high: budgetRatio(c) >= 0.8 }" :style="{ width: Math.round(budgetRatio(c) * 100) + '%' }"></span>
          </span>
        </span>
        <span v-if="c.segment && c.segment.state !== 'ended'" class="gc-tag gc-tag--seg">{{ t('groupChat.segment.tag') }}</span>
        <span v-else-if="c.quiet" class="gc-tag">{{ t('groupChat.quiet') }}</span>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.gc-list { display: flex; flex-direction: column; gap: 4px; padding: 4px 10px 8px; flex-shrink: 0; max-height: 45%; overflow-y: auto; }
.gc-list-head { display: flex; align-items: center; justify-content: space-between; padding: 8px 4px 6px; border-top: 1px solid var(--border-muted); }
.gc-list-title { font-size: var(--font-xs); color: var(--text-secondary); }
.gc-new { background: none; border: none; color: var(--accent-fg); font-size: var(--font-xs); cursor: pointer; padding: 2px 4px; }
.gc-new:hover { text-decoration: underline; }
.gc-error { color: var(--danger-fg); font-size: var(--font-xs); padding: 4px; }
.gc-empty { color: var(--text-muted); font-size: var(--font-xs); padding: 4px; line-height: var(--lh-base); }
.gc-items { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 2px; }
.gc-item { display: flex; align-items: center; gap: 10px; padding: 8px; border-radius: var(--radius-md); cursor: pointer; min-width: 0; }
.gc-item:hover, .gc-item.active { background: var(--bg-muted); }
.gc-icon { width: 30px; height: 30px; border-radius: var(--radius-md); display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; background: var(--accent-subtle); color: var(--accent-fg); font-weight: 700; font-size: var(--font-md); }
.gc-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1; }
.gc-name { color: var(--text-bright); font-size: var(--font-sm); font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.gc-sub { color: var(--text-muted); font-size: var(--font-2xs); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.gc-meter { display: block; height: 3px; border-radius: 2px; background: var(--bg-subtle); overflow: hidden; }
.gc-meter-fill { display: block; height: 100%; background: var(--accent-fg); }
.gc-meter-fill.high { background: var(--attention-fg); }
.gc-tag { flex-shrink: 0; font-size: var(--font-2xs); padding: 0 6px; border-radius: 999px; line-height: 16px; color: var(--text-muted); border: 1px solid var(--border-default); white-space: nowrap; }
.gc-tag--seg { color: var(--done-fg); border-color: currentColor; }
</style>
