// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createGroupChatStore, resetGroupChatsForTest } from '../useGroupChats'
import { completeMention, mentionQuery, budgetRatio } from '../../lib/groupChat'
import { chatView, message } from './groupChatFixtures'
import { fakeBackend, refusal } from './commanderFixtures'

function backend() {
  return fakeBackend({
    'group_chat.list': { chats: [chatView()] },
    'group_chat.get': { chat: chatView(), messages: [message(1)], segments: [] },
    'group_chat.post': (p: Record<string, unknown>) => ({ message: message(2, { sender: 'user', sender_name: '', text: String(p.text) }) }),
    'group_chat.delete': { id: 'g1' },
  })
}

describe('useGroupChats', () => {
  afterEach(() => resetGroupChatsForTest())

  it('lists the chats once bound and loads the thread when one opens', async () => {
    const store = createGroupChatStore()
    const be = backend()
    store.bind(be)
    await flushPromises()
    expect(store.chats.value.map((c) => c.id)).toEqual(['g1'])
    store.open('g1')
    await flushPromises()
    expect(store.current.value?.name).toBe('team')
    expect(store.thread.value.map((m) => m.seq)).toEqual([1])
    store.unbind()
  })

  it('appends live messages for the open chat only, once each', async () => {
    const store = createGroupChatStore()
    const be = backend()
    store.bind(be)
    store.open('g1')
    await flushPromises()
    be.emit('group_chat.message', { chat_id: 'g1', message: message(3) })
    be.emit('group_chat.message', { chat_id: 'g1', message: message(3) })
    be.emit('group_chat.message', { chat_id: 'other', message: message(9) })
    expect(store.thread.value.map((m) => m.seq)).toEqual([1, 3])
    store.unbind()
  })

  it('posts the user message and shows it right away', async () => {
    const store = createGroupChatStore()
    const be = backend()
    store.bind(be)
    store.open('g1')
    await flushPromises()
    expect(await store.post('g1', '  hello @beta ')).toBe(true)
    expect(be.sent.find((s) => s.type === 'group_chat.post')?.payload).toEqual({ id: 'g1', text: 'hello @beta' })
    expect(store.thread.value.at(-1)?.sender).toBe('user')
    expect(await store.post('g1', '   ')).toBe(false)
    store.unbind()
  })

  it("opens the chat a plugin's groupChat.open asks for", async () => {
    const store = createGroupChatStore()
    const be = backend()
    store.bind(be)
    await flushPromises()
    be.emit('group_chat.open_requested', { chat_id: 'g1' })
    await flushPromises()
    expect(store.openId.value).toBe('g1')
    expect(store.thread.value.map((m) => m.seq)).toEqual([1])
    be.emit('group_chat.open_requested', { chat_id: 7 })
    expect(store.openId.value).toBe('g1')
    store.unbind()
  })

  it("passes the user's turn, ends a part and reads a private note", async () => {
    const store = createGroupChatStore()
    const be = fakeBackend({
      'group_chat.list': { chats: [chatView()] },
      'group_chat.get': { chat: chatView(), messages: [message(1)], segments: [] },
      'group_chat.pass': { message: message(2, { kind: 'pass', sender: 'user' }) },
      'group_chat.end_segment': { message: message(3, { kind: 'system', sender: '' }) },
      'group_chat.get_brief': (p: Record<string, unknown>) => (p.pane_id === 'p1' ? { text: 'note' } : refusal('NOT_FOUND')),
    })
    store.bind(be)
    store.open('g1')
    await flushPromises()
    expect(await store.pass('g1')).toBe(true)
    expect(await store.endSegment('g1')).toBe(true)
    expect(store.thread.value.map((m) => m.seq)).toEqual([1, 2, 3])
    expect(await store.getBrief('g1', 'p1')).toBe('note')
    expect(await store.getBrief('g1', 'p9')).toBeNull()
    expect(store.opError.value).not.toBe('')
    expect(be.sent.filter((s) => s.type.startsWith('group_chat.') && s.type !== 'group_chat.list' && s.type !== 'group_chat.get').map((s) => s.payload)).toEqual([
      { id: 'g1' }, { id: 'g1' }, { id: 'g1', pane_id: 'p1' }, { id: 'g1', pane_id: 'p9' },
    ])
    store.unbind()
  })

  it('drops a deleted chat and closes its panel', async () => {
    const store = createGroupChatStore()
    const be = backend()
    store.bind(be)
    store.open('g1')
    await flushPromises()
    be.emit('group_chat.changed', { chat_id: 'g1', chat: null })
    expect(store.chats.value).toEqual([])
    expect(store.openId.value).toBe('')
    store.unbind()
  })
})

describe('groupChat helpers', () => {
  it('finds and completes the @handle being typed', () => {
    expect(mentionQuery('hi @be')).toBe('be')
    expect(mentionQuery('@')).toBe('')
    expect(mentionQuery('mail a@b')).toBeNull()
    expect(mentionQuery('hi @beta done')).toBeNull()
    expect(completeMention('hi @be', 'beta')).toBe('hi @beta ')
  })

  it('reports usage as a 0..1 ratio', () => {
    expect(budgetRatio({ used_last_hour: 40_000, budget_effective: 50_000 })).toBe(0.8)
    expect(budgetRatio({ used_last_hour: 90_000, budget_effective: 50_000 })).toBe(1)
    // No budget: the meter stays empty however much was used.
    expect(budgetRatio({ used_last_hour: 9_000_000, budget_effective: 0 })).toBe(0)
  })

  it('keeps a refused save-as-plan reason so the panel can word it', async () => {
    const store = createGroupChatStore()
    const be = backend()
    const send = be.send.bind(be)
    be.send = (async (type: string, payload?: Record<string, unknown>) => type === 'group_chat.save_conclusion'
      ? { id: '1', type, ok: false, payload: null, timestamp: '',
          error: { code: 'PLAN_FAILED', message: 'Navide Host is not connected', details: { reason: 'host_unavailable' } } }
      : send(type, payload)) as typeof be.send
    store.bind(be)
    store.open('g1')
    await flushPromises()
    expect(await store.saveConclusion('g1', 's1')).toBe('')
    expect(store.planErrorCode.value).toBe('host_unavailable')
    expect(store.opError.value).toBe('Navide Host is not connected')
    expect(await store.post('g1', 'next')).toBe(true)
    expect(store.planErrorCode.value).toBe('')
    store.unbind()
  })
})
