/** Group chats a plugin creates and moderates, declared with `groupChat` in
 *  `permissions.system` (API 1.6.0, Navide 0.2.59). Disclosed at install as a
 *  high-risk namespace.
 *
 *  A plugin reaches only the chats it created in the bound workspace: any
 *  other chat id is `NOT_FOUND`, whether or not it exists. The plugin is the
 *  chat's commander: it opens moderated segments, sets the speaking order
 *  (members and the user, `'user'`), skips, converges and writes the
 *  conclusion. A member's private brief goes only into that member's own
 *  turns; `read`, `get` and the events never carry it.
 *
 *  Events go to the plugin's views only, declared one by one under
 *  `permissions.agents.events`. Moderation goes on while no view is open;
 *  only a conclusion waits for one. A view that opens again reads
 *  `get` (segment state) and `read({afterSeq})`: missed events are not resent. */

export const GROUP_CHAT_CAPABILITY_OPERATIONS = {
  'groupChat.create': 'create',
  'groupChat.get': 'get',
  'groupChat.setMembers': 'set_members',
  'groupChat.delete': 'delete',
  'groupChat.setPrivateBrief': 'set_private_brief',
  'groupChat.read': 'read',
  'groupChat.say': 'say',
  'groupChat.moderateStart': 'moderate_start',
  'groupChat.moderateNext': 'moderate_next',
  'groupChat.moderateConverge': 'moderate_converge',
  'groupChat.moderateEnd': 'moderate_end',
  'groupChat.intervene': 'intervene',
  'groupChat.summary': 'summary',
  'groupChat.open': 'open',
} as const

export type GroupChatCapabilityAddress = keyof typeof GROUP_CHAT_CAPABILITY_OPERATIONS

/** `groupChat.open` is the window's: views only, never a package backend. */
export const GROUP_CHAT_VIEW_ONLY_METHODS = ['groupChat.open'] as const

/** Longest chat name, in characters. */
export const GROUP_CHAT_NAME_MAX_LENGTH = 64
/** Most members (panes) one chat may have through this API. */
export const GROUP_CHAT_MAX_MEMBERS = 32
/** Longest pane id or chat id, in characters. */
export const GROUP_CHAT_ID_MAX_LENGTH = 256
/** Longest message, brief, conclusion, summary or note, in characters. */
export const GROUP_CHAT_TEXT_MAX_LENGTH = 20_000
/** Longest segment topic or reason, in characters. */
export const GROUP_CHAT_TOPIC_MAX_LENGTH = 500
/** Most messages one `groupChat.read` returns. */
export const GROUP_CHAT_READ_MAX_LIMIT = 100
/** Longest per-turn word limit of a segment. */
export const GROUP_CHAT_WORD_LIMIT_MAX = 2000
/** Most rounds a chat or a segment may be set to (0 = no limit / the chat's). */
export const GROUP_CHAT_MAX_ROUNDS = 100
/** The user's place in a segment's `order`. */
export const GROUP_CHAT_USER_SPEAKER = 'user'

export type GroupChatSenderType = 'pane' | 'user' | 'plugin' | 'system'

export interface GroupChatMember {
  paneId: string
  name: string
  online: boolean
  /** This member has a private brief (its text is never returned). */
  hasBrief: boolean
}

export interface GroupChatSegment {
  segmentId: string
  topic: string
  /** Pane ids and `'user'`, in speaking order. */
  order: string[]
  /** Index into `order` of the speaker whose turn it is. */
  turn: number
  round: number
  /** `active` (turns going round), `closing` (waiting for the conclusion) or `paused`. */
  state: 'active' | 'closing' | 'paused'
  maxRounds: number
  wordLimit: number
}

export interface GroupChatInfo {
  chatId: string
  name: string
  members: GroupChatMember[]
  /** The open moderated segment, or null in free discussion. */
  segment: GroupChatSegment | null
  /** The user mirrors this chat to a chat app (Telegram and the like). */
  boundToChannel: boolean
  maxRounds: number
  budgetPerHour: number
  createdAt: number
}

export interface GroupChatMessage {
  seq: number
  kind: 'message' | 'pass' | 'system' | 'moderation' | 'conclusion' | 'summary'
  senderType: GroupChatSenderType
  /** Pane id, `'user'`, `'plugin:<id>'`, or '' for the system. */
  sender: string
  senderName: string
  text: string
  /** The moderated segment it belongs to, or ''. */
  segmentId: string
  /** Epoch seconds. */
  createdAt: number
}

export interface GroupChatParams {
  /** `quiet`: members hear only messages that @-mention them outside a
   *  moderated segment (each member joins in "mention" mode). */
  'groupChat.create': { name: string; members: string[]; maxRounds?: number; budgetPerHour?: number; quiet?: boolean }
  'groupChat.get': { chatId: string }
  'groupChat.setMembers': { chatId: string; members: string[] }
  'groupChat.delete': { chatId: string }
  /** Empty text clears the brief. */
  'groupChat.setPrivateBrief': { chatId: string; paneId: string; text: string }
  'groupChat.read': { chatId: string; afterSeq?: number; limit?: number }
  'groupChat.say': { chatId: string; text: string }
  'groupChat.moderateStart': { chatId: string; topic: string; order: string[]; wordLimit?: number; maxRounds?: number }
  'groupChat.moderateNext': { chatId: string; reason?: string }
  'groupChat.moderateConverge': { chatId: string; reason?: string }
  'groupChat.moderateEnd': { chatId: string; conclusion: string }
  'groupChat.intervene': { chatId: string; text: string; to?: string }
  'groupChat.summary': { chatId: string; text: string }
  'groupChat.open': { chatId: string }
}

export interface GroupChatResults {
  'groupChat.create': { chatId: string }
  'groupChat.get': { chat: GroupChatInfo }
  'groupChat.setMembers': { ok: true }
  'groupChat.delete': { ok: true }
  'groupChat.setPrivateBrief': { ok: true }
  'groupChat.read': { messages: GroupChatMessage[] }
  'groupChat.say': { seq: number }
  'groupChat.moderateStart': { segmentId: string }
  'groupChat.moderateNext': { ok: true }
  'groupChat.moderateConverge': { ok: true }
  'groupChat.moderateEnd': { ok: true }
  /** The panes the note was handed to now (none on the user's turn). */
  'groupChat.intervene': { deliveredTo: string[] }
  'groupChat.summary': { ok: true }
  'groupChat.open': { ok: true }
}

/** Events about the plugin's own chats, each declared under
 *  `permissions.agents.events`; all need `groupChat` in `permissions.system`. */
export const GROUP_CHAT_EVENTS = [
  'groupChat.message',
  'groupChat.turn',
  'groupChat.conclusionRequested',
  'groupChat.segmentEnded',
] as const

export type GroupChatEventAddress = (typeof GROUP_CHAT_EVENTS)[number]

export interface GroupChatEventPayloads {
  /** No text: read it with `groupChat.read({afterSeq})`. */
  'groupChat.message': { chatId: string; seq: number; kind: string; senderType: GroupChatSenderType; sender: string }
  /** `speaker` is a pane id or `'user'`. */
  'groupChat.turn': { chatId: string; segmentId: string; speaker: string; round: number; turn: number }
  /** Answer with `groupChat.moderateEnd`. `reason`: maxRounds, budget or converged. */
  'groupChat.conclusionRequested': { chatId: string; segmentId: string; reason: string }
  'groupChat.segmentEnded': {
    chatId: string
    segmentId: string
    reason: 'maxRounds' | 'converged' | 'budget' | 'user' | 'plugin'
  }
}
