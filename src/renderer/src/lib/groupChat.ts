// Group chats (0.2.52): the shapes the backend's group_chat.* messages and
// events carry (backend/agent_team_backend/group_chat_ws.py).

export type GroupMessageKind = 'message' | 'pass' | 'system' | 'moderation' | 'conclusion' | 'summary'
export type GroupCommanderKind = '' | 'commander' | 'pane' | 'plugin'
export type GroupOfflinePolicy = 'free' | 'ask'
export type GroupMemberMode = 'all' | 'mention'

/** Sender id the backend uses for the user typing in the window. */
export const USER_SENDER = 'user'
/** Sender id prefix the backend uses for a Navide plugin's own lines. */
export const PLUGIN_SENDER = 'plugin:'

export interface GroupMessage {
  chat_id: string
  seq: number
  kind: GroupMessageKind
  /** A pane id, "user" for the user, "" for the system. */
  sender: string
  sender_name: string
  text: string
  tokens: number
  segment_id: string
  /** A moderation note's member, "" when it is for everyone. */
  to_pane: string
  created_at: number
}

export interface GroupMemberView {
  chat_id: string
  pane_id: string
  position: number
  mode: GroupMemberMode
  pass_streak: number
  seen_seq: number
  joined_at: number
  name: string
  online: boolean
  agent_key: string
  /** Working on a packet it has not answered yet. */
  busy: boolean
  used_tokens: number
  /** The member has a private note only it receives. */
  has_brief: boolean
}

export interface GroupSegment {
  id: string
  chat_id: string
  topic: string
  order: string[]
  word_limit: number
  max_rounds: number
  budget_tokens: number
  used_tokens: number
  round: number
  turn: number
  state: 'active' | 'paused' | 'closing' | 'ended'
  reason: string
  conclusion: string
  started_at: number
  ended_at: number
}

export interface GroupChatView {
  id: string
  name: string
  workspace: string
  commander_kind: GroupCommanderKind
  commander_ref: string
  /** A number, GROUP_BUDGET_AUTO or GROUP_BUDGET_UNLIMITED. */
  budget_per_hour: number
  /** 0: no round limit. */
  max_rounds: number
  offline_policy: GroupOfflinePolicy
  summary_writer: string
  summary: string
  summary_seq: number
  created_at: number
  updated_at: number
  /** The plugin that created the chat, "" for the user's own chats. */
  owner_plugin: string
  /** The commander's current pane, "" when none. */
  commander_pane: string
  /** The plugin moderating the chat (commander_kind "plugin"), "" otherwise. */
  commander_plugin: string
  commander_online: boolean
  members: GroupMemberView[]
  used_last_hour: number
  /** Tokens the chat may spend this hour ("auto" worked out); 0 = no budget. */
  budget_effective: number
  quiet: boolean
  segment: GroupSegment | null
}

export interface GroupChatCreateFields {
  name: string
  members: string[]
  workspace?: string
  commander_kind?: GroupCommanderKind
  commander_ref?: string
  budget_per_hour?: number
  max_rounds?: number
  offline_policy?: GroupOfflinePolicy
  summary_writer?: string
}

export type GroupChatChanges = Partial<Pick<GroupChatView,
  'name' | 'commander_kind' | 'commander_ref' | 'budget_per_hour' | 'max_rounds' | 'offline_policy' | 'summary_writer'>>

export interface GroupChatMessages {
  'group_chat.list': { request: Record<string, never>; response: { chats: GroupChatView[] } }
  'group_chat.get': {
    request: { id: string; after_seq?: number; limit?: number }
    response: { chat: GroupChatView; messages: GroupMessage[]; segments: GroupSegment[] }
  }
  'group_chat.create': { request: GroupChatCreateFields; response: { chat: GroupChatView } }
  'group_chat.update': { request: { id: string; changes: GroupChatChanges }; response: { chat: GroupChatView } }
  'group_chat.delete': { request: { id: string }; response: { id: string } }
  'group_chat.members': {
    request: { id: string; add?: string[]; remove?: string[]; modes?: Record<string, GroupMemberMode> }
    response: { chat: GroupChatView }
  }
  'group_chat.post': { request: { id: string; text: string }; response: { message: GroupMessage } }
  'group_chat.converge': { request: { id: string }; response: { id: string } }
  'group_chat.save_conclusion': { request: { id: string; segment_id: string }; response: { rel_path: string } }
  /** The user passes their turn in a moderated segment. */
  'group_chat.pass': { request: { id: string }; response: { message: GroupMessage } }
  /** The user ends the open segment without a conclusion. */
  'group_chat.end_segment': { request: { id: string }; response: { message: GroupMessage } }
  /** A member's private note. */
  'group_chat.get_brief': { request: { id: string; pane_id: string }; response: { text: string } }
}
export type GroupChatMessageType = keyof GroupChatMessages

export interface GroupChatEvents {
  'group_chat.message': { chat_id: string; message: GroupMessage }
  'group_chat.changed': { chat_id: string; chat: GroupChatView | null }
  'group_chat.budget_spent': { chat_id: string }
  'group_chat.commander_offline': { chat_id: string }
  /** A plugin's groupChat.open: show this chat (one the plugin created). */
  'group_chat.open_requested': { chat_id: string }
}

/** budget_per_hour values (group_chat_store.BUDGET_AUTO / BUDGET_UNLIMITED). */
export const GROUP_BUDGET_AUTO = -1
export const GROUP_BUDGET_UNLIMITED = 0
export const GROUP_BUDGET_DEFAULT_NUMBER = 50_000
export const GROUP_ROUNDS_DEFAULT = 3
export const GROUP_ROUNDS_UNLIMITED = 0

/** Fraction of the hour's budget used, 0..1; 0 when the chat has no budget. */
export function budgetRatio(chat: Pick<GroupChatView, 'used_last_hour' | 'budget_effective'>): number {
  if (!chat.budget_effective) return 0
  return Math.min(1, Math.max(0, chat.used_last_hour / chat.budget_effective))
}

/** The usage meter's tooltip. */
export function budgetUsageTitle(
  t: (key: string, params: Record<string, unknown>) => string,
  chat: Pick<GroupChatView, 'used_last_hour' | 'budget_effective'>,
): string {
  const used = chat.used_last_hour.toLocaleString()
  return chat.budget_effective
    ? t('groupChat.usage.title', { used, total: chat.budget_effective.toLocaleString() })
    : t('groupChat.usage.title-unlimited', { used })
}

/** The @handle being typed at the end of `text` (cursor at the end), or null. */
export function mentionQuery(text: string): string | null {
  const m = /(?:^|\s)@([^\s@]*)$/.exec(text)
  return m ? m[1] : null
}

/** `text` with the @handle being typed replaced by `@name `. */
export function completeMention(text: string, name: string): string {
  return text.replace(/@([^\s@]*)$/, `@${name} `)
}
