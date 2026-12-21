// The window's view of the group chats (0.2.52): the list, the open chat's
// thread, and the window-only actions (create, settings, members, delete, the
// user's own posts). The backend owns all of it (group_chat.* WS,
// lib/groupChat.ts); this mirrors it so the sidebar list and the chat panel
// read one copy.
//
// One shared store per renderer, like useCommanders: ControlPane — mounted
// once per main window — binds the backend to it.
import { computed, ref, watch, type Ref } from 'vue'
import type { WsResponse } from '../../../shared/wsClient'
import type {
  GroupChatChanges,
  GroupChatCreateFields,
  GroupChatEvents,
  GroupChatMessages,
  GroupChatMessageType,
  GroupChatView,
  GroupMemberMode,
  GroupMessage,
  GroupSegment,
} from '../lib/groupChat'

const RPC_TIMEOUT_MS = 15_000
/** group_chat.* answers FORBIDDEN until the window has proven itself. */
const FORBIDDEN_RETRIES = 6
const FORBIDDEN_RETRY_MS = 400
/** The thread the panel loads when a chat opens. */
const THREAD_LIMIT = 300

class GroupChatCallError extends Error {
  constructor(message: string, readonly code: string, readonly reason = '') {
    super(message)
  }
}

/** The slice of useBackend this store needs; tests pass a fake. */
export interface GroupChatBackend {
  status: Ref<string>
  send<T = unknown>(type: string, payload?: Record<string, unknown>, timeoutMs?: number): Promise<WsResponse<T>>
  on(type: string, cb: (payload: unknown) => void): () => void
}

type Request<K extends GroupChatMessageType> = GroupChatMessages[K]['request']
type Response<K extends GroupChatMessageType> = GroupChatMessages[K]['response']

export function createGroupChatStore() {
  const chats = ref<GroupChatView[]>([])
  const loaded = ref(false)
  const listError = ref('')
  const opError = ref('')
  /** With opError from a refused "save as plan": the Plans route's error code
   *  (host_unavailable, ...), which the panel words; '' otherwise. */
  const planErrorCode = ref('')
  const busy = ref(false)
  /** The chat whose panel is open; '' for none. */
  const openId = ref('')
  const thread = ref<GroupMessage[]>([])
  const segments = ref<GroupSegment[]>([])
  const createOpen = ref(false)

  let backend: GroupChatBackend | null = null
  let offs: (() => void)[] = []
  let stopStatusWatch: (() => void) | null = null
  let retryTimer: ReturnType<typeof setTimeout> | null = null
  let listSeq = 0
  let threadSeq = 0

  async function call<K extends GroupChatMessageType>(type: K, payload: Request<K>): Promise<Response<K> | null> {
    if (!backend) return null
    const resp = await backend.send<Response<K>>(type, payload as Record<string, unknown>, RPC_TIMEOUT_MS)
    if (!resp.ok || !resp.payload) {
      const reason = resp.error?.details?.reason
      throw new GroupChatCallError(resp.error?.message || `${type} failed`, resp.error?.code ?? '',
        typeof reason === 'string' ? reason : '')
    }
    return resp.payload
  }

  async function refresh(attempt = 0): Promise<void> {
    if (!backend || backend.status.value !== 'connected') return
    if (retryTimer !== null) clearTimeout(retryTimer)
    retryTimer = null
    const seq = ++listSeq
    try {
      const answer = await call('group_chat.list', {})
      if (seq !== listSeq || !answer) return
      chats.value = answer.chats
      listError.value = ''
      loaded.value = true
      if (openId.value && !answer.chats.some((c) => c.id === openId.value)) close()
      else if (openId.value) void loadThread(openId.value)
    } catch (err) {
      if (seq !== listSeq) return
      if (err instanceof GroupChatCallError && err.code === 'FORBIDDEN' && attempt < FORBIDDEN_RETRIES) {
        retryTimer = setTimeout(() => void refresh(attempt + 1), FORBIDDEN_RETRY_MS * (attempt + 1))
        return
      }
      listError.value = err instanceof Error ? err.message : String(err)
    }
  }

  async function loadThread(id: string): Promise<void> {
    const seq = ++threadSeq
    try {
      const answer = await call('group_chat.get', { id, limit: THREAD_LIMIT })
      if (seq !== threadSeq || !answer || openId.value !== id) return
      applyChat(answer.chat)
      thread.value = answer.messages
      segments.value = answer.segments
    } catch (err) {
      if (seq === threadSeq) {
        opError.value = err instanceof Error ? err.message : String(err)
        planErrorCode.value = ''
      }
    }
  }

  function applyChat(chat: GroupChatView): void {
    const at = chats.value.findIndex((c) => c.id === chat.id)
    const next = [...chats.value]
    if (at < 0) next.push(chat)
    else next.splice(at, 1, chat)
    chats.value = next
  }

  function applyChanged(p: GroupChatEvents['group_chat.changed']): void {
    if (!p || typeof p.chat_id !== 'string') return
    if (p.chat) {
      applyChat(p.chat)
      // Segments only travel with a full read.
      if (openId.value === p.chat_id && (p.chat.segment?.id ?? '') !== (segments.value.at(-1)?.id ?? '')) {
        void loadThread(p.chat_id)
      }
      return
    }
    chats.value = chats.value.filter((c) => c.id !== p.chat_id)
    if (openId.value === p.chat_id) close()
  }

  function applyMessage(p: GroupChatEvents['group_chat.message']): void {
    if (!p || p.chat_id !== openId.value || !p.message) return
    if (thread.value.some((m) => m.seq === p.message.seq)) return
    thread.value = [...thread.value, p.message].sort((a, b) => a.seq - b.seq)
  }

  /** Attach the window's backend. Idempotent for the same backend. */
  function bind(next: GroupChatBackend): void {
    if (backend === next) return
    unbind()
    backend = next
    offs = [
      next.on('group_chat.changed', (p) => applyChanged(p as GroupChatEvents['group_chat.changed'])),
      next.on('group_chat.message', (p) => applyMessage(p as GroupChatEvents['group_chat.message'])),
      next.on('group_chat.open_requested', (p) => {
        const id = (p as Partial<GroupChatEvents['group_chat.open_requested']> | null)?.chat_id
        if (typeof id === 'string' && id) open(id)
      }),
    ]
    stopStatusWatch = watch(
      () => next.status.value,
      (status, previous) => {
        if (status === 'connected' && previous !== 'connected') void refresh()
      },
    )
    void refresh()
  }

  function unbind(): void {
    for (const off of offs) off()
    offs = []
    stopStatusWatch?.()
    stopStatusWatch = null
    if (retryTimer !== null) clearTimeout(retryTimer)
    retryTimer = null
    backend = null
  }

  async function mutate<K extends GroupChatMessageType>(type: K, payload: Request<K>): Promise<Response<K> | null> {
    opError.value = ''
    planErrorCode.value = ''
    busy.value = true
    try {
      return await call(type, payload)
    } catch (err) {
      opError.value = err instanceof Error ? err.message : String(err)
      if (err instanceof GroupChatCallError && err.code === 'PLAN_FAILED') planErrorCode.value = err.reason || err.code
      return null
    } finally {
      busy.value = false
    }
  }

  const current = computed(() => chats.value.find((c) => c.id === openId.value) ?? null)

  function open(id: string): void {
    opError.value = ''
    planErrorCode.value = ''
    if (openId.value !== id) {
      thread.value = []
      segments.value = []
    }
    openId.value = id
    void loadThread(id)
  }

  function close(): void {
    openId.value = ''
    thread.value = []
    segments.value = []
  }

  function openCreate(): void {
    opError.value = ''
    planErrorCode.value = ''
    createOpen.value = true
  }

  async function create(fields: GroupChatCreateFields): Promise<GroupChatView | null> {
    const answer = await mutate('group_chat.create', fields)
    if (answer) applyChat(answer.chat)
    return answer?.chat ?? null
  }

  async function update(id: string, changes: GroupChatChanges): Promise<GroupChatView | null> {
    const answer = await mutate('group_chat.update', { id, changes })
    if (answer) applyChat(answer.chat)
    return answer?.chat ?? null
  }

  async function setMembers(id: string, change: { add?: string[]; remove?: string[]; modes?: Record<string, GroupMemberMode> }): Promise<boolean> {
    const answer = await mutate('group_chat.members', { id, ...change })
    if (answer) applyChat(answer.chat)
    return !!answer
  }

  async function remove(id: string): Promise<boolean> {
    const answer = await mutate('group_chat.delete', { id })
    if (answer) applyChanged({ chat_id: id, chat: null })
    return !!answer
  }

  /** The user's "converge now": sent to the commander as the user's words. */
  async function askConverge(id: string): Promise<boolean> {
    return !!(await mutate('group_chat.converge', { id }))
  }

  /** A concluded segment as a finished plan; its path, or '' when refused (see opError). */
  async function saveConclusion(id: string, segmentId: string): Promise<string> {
    const answer = await mutate('group_chat.save_conclusion', { id, segment_id: segmentId })
    return answer?.rel_path ?? ''
  }

  /** The user passes their turn in the moderated segment. */
  async function pass(id: string): Promise<boolean> {
    const answer = await mutate('group_chat.pass', { id })
    if (answer) applyMessage({ chat_id: id, message: answer.message })
    return !!answer
  }

  /** The user ends the open segment without a conclusion. */
  async function endSegment(id: string): Promise<boolean> {
    const answer = await mutate('group_chat.end_segment', { id })
    if (answer) applyMessage({ chat_id: id, message: answer.message })
    return !!answer
  }

  /** A member's private note; null when it could not be read (see opError). */
  async function getBrief(id: string, paneId: string): Promise<string | null> {
    opError.value = ''
    planErrorCode.value = ''
    try {
      const answer = await call('group_chat.get_brief', { id, pane_id: paneId })
      return answer ? answer.text : null
    } catch (err) {
      opError.value = err instanceof Error ? err.message : String(err)
      return null
    }
  }

  async function post(id: string, text: string): Promise<boolean> {
    const body = text.trim()
    if (!body) return false
    const answer = await mutate('group_chat.post', { id, text: body })
    if (answer) applyMessage({ chat_id: id, message: answer.message })
    return !!answer
  }

  return {
    chats, loaded, listError, opError, planErrorCode, busy, openId, thread, segments, createOpen, current,
    bind, unbind, refresh, open, close, openCreate, create, update, setMembers, remove, post, askConverge,
    saveConclusion, pass, endSegment, getBrief,
  }
}

export type GroupChatStore = ReturnType<typeof createGroupChatStore>

let shared: GroupChatStore | null = null

/** The renderer's one group chat store. */
export function useGroupChats(): GroupChatStore {
  if (!shared) shared = createGroupChatStore()
  return shared
}

/** Tests only: drop the shared store. */
export function resetGroupChatsForTest(): void {
  shared?.unbind()
  shared = null
}
