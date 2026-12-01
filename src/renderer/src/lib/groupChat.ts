// Group chats (0.2.52): the shapes the backend's group_chat.* messages and
// events carry (backend/agent_team_backend/group_chat_ws.py).

export type GroupMessageKind = 'message' | 'pass' | 'system' | 'moderation' | 'conclusion' | 'summary'
export type GroupCommanderKind = '' | 'commander' | 'pane'
export type GroupOfflinePolicy = 'free' | 'ask'
export type GroupMemberMode = 'all' | 'mention'

/** Sender id the backend uses for the user typing in the window. */
export const USER_SENDER = 'user'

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
  budget_per_hour: number
  max_rounds: number
  offline_policy: GroupOfflinePolicy
  summary_writer: string
  summary: string
  summary_seq: number
  created_at: number
  updated_at: number
  /** The commander's current pane, "" when none. */
  commander_pane: string
  commander_online: boolean
  members: GroupMemberView[]
  used_last_hour: number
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
}
export type GroupChatMessageType = keyof GroupChatMessages

export interface GroupChatEvents {
  'group_chat.message': { chat_id: string; message: GroupMessage }
  'group_chat.changed': { chat_id: string; chat: GroupChatView | null }
  'group_chat.budget_spent': { chat_id: string }
  'group_chat.commander_offline': { chat_id: string }
}

/** Fraction of the hourly budget used, 0..1. */
export function budgetRatio(chat: Pick<GroupChatView, 'used_last_hour' | 'budget_per_hour'>): number {
  if (!chat.budget_per_hour) return 0
  return Math.min(1, Math.max(0, chat.used_last_hour / chat.budget_per_hour))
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
