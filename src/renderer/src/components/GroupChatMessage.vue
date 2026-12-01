<script setup lang="ts">
// One line of a group chat's thread (0.2.52): a message, a PASS notice, a
// system or summary notice, or a commander's moderation line. Shared by the
// free thread and the moderated segment blocks of GroupChatPanel.
import { useI18n } from 'vue-i18n'
import { USER_SENDER, type GroupMessage } from '../lib/groupChat'

const props = defineProps<{
  message: GroupMessage
  /** The sender as the panel names it (you / system / a member). */
  who: string
}>()

const { t } = useI18n()

function time(): string {
  const d = new Date(props.message.created_at * 1000)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}
</script>

<template>
  <li
    class="gcm"
    :class="[`kind-${message.kind}`, { mine: message.sender === USER_SENDER }]"
    :data-kind="message.kind"
  >
    <span v-if="message.kind === 'pass'" class="gcm-pass">{{ t('groupChat.thread.pass', { name: who }) }}</span>
    <span v-else-if="message.kind === 'system'" class="gcm-system">{{ message.text }}</span>
    <span v-else-if="message.kind === 'summary'" class="gcm-system">{{ t('groupChat.thread.summary-updated', { name: who }) }}</span>
    <span v-else-if="message.kind === 'moderation'" class="gcm-moderation">{{ message.text }}</span>
    <template v-else>
      <div class="gcm-head">
        <span class="gcm-who">{{ who }}</span>
        <span class="gcm-time">{{ time() }}</span>
      </div>
      <div class="gcm-body">{{ message.text }}</div>
    </template>
  </li>
</template>

<style scoped>
.gcm { display: flex; flex-direction: column; gap: 2px; max-width: 88%; list-style: none; }
.gcm.mine { align-self: flex-end; }
.gcm.kind-pass, .gcm.kind-system, .gcm.kind-summary, .gcm.kind-moderation { align-self: center; max-width: 100%; }
.gcm-head { display: flex; gap: 8px; align-items: baseline; }
.gcm-who { font-size: var(--font-2xs); font-weight: 600; color: var(--text-secondary); }
.gcm-time { font-size: var(--font-3xs); color: var(--text-muted); }
.gcm-body { padding: 7px 10px; border-radius: var(--radius-md); background: var(--bg-muted); color: var(--text-bright); font-size: var(--font-xs); line-height: var(--lh-base); white-space: pre-wrap; word-break: break-word; }
.gcm.mine .gcm-body { background: var(--accent-subtle); }
.gcm-pass { font-size: var(--font-2xs); color: var(--text-muted); }
.gcm-system { font-size: var(--font-2xs); color: var(--text-secondary); padding: 2px 10px; border-radius: 999px; background: var(--bg-subtle); border: 1px solid var(--border-muted); }
.gcm-moderation { font-size: var(--font-2xs); color: var(--done-fg); padding: 3px 10px; border-radius: 999px; border: 1px solid currentColor; background: color-mix(in srgb, var(--done-fg) 8%, transparent); }
</style>
