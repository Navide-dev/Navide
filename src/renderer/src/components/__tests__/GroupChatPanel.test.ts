// @vitest-environment happy-dom
// A group chat's panel (0.2.52): the thread shows messages, PASS lines and
// system notices; the header shows members, the commander and this hour's
// usage; the composer completes @handles.
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import GroupChatPanel from '../GroupChatPanel.vue'
import { resetGroupChatsForTest, useGroupChats } from '../../composables/useGroupChats'
import { fakeBackend } from '../../composables/__tests__/commanderFixtures'
import { chatView, message } from '../../composables/__tests__/groupChatFixtures'
import { channelsKey, useChannels } from '../../composables/useChannels'
import { createMockBackend } from '../../composables/__tests__/mockBackend'

const t = i18n.global.t
let wrapper: VueWrapper | null = null

async function setup(
  over: Parameters<typeof chatView>[0] = {},
  provide: Record<symbol, unknown> = {},
  extra: ReturnType<typeof message>[] = []
) {
  const store = useGroupChats()
  const chat = chatView({ used_last_hour: 41_000, ...over })
  const backend = fakeBackend({
    'group_chat.list': { chats: [chat] },
    'group_chat.get': {
      chat,
      messages: [
        message(1, { sender: 'user', sender_name: '', text: '誰接 U2？' }),
        message(2, { sender: 'p2', sender_name: 'beta', kind: 'pass', text: 'PASS' }),
        message(3, { sender: '', sender_name: '', kind: 'system', text: '預算已用 80%。' }),
        message(4, { text: '我來接' }),
        ...extra,
      ],
      segments: [],
    },
    'group_chat.delete': { id: 'g1' },
  })
  store.bind(backend)
  await flushPromises()
  wrapper = mount(GroupChatPanel, { attachTo: document.body, global: { plugins: [i18n], provide } })
  store.open('g1')
  await flushPromises()
  return { store, backend }
}

const q = (id: string) => document.querySelector(`[data-testid="${id}"]`) as HTMLElement

describe('GroupChatPanel', () => {
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    resetGroupChatsForTest()
  })

  it('shows messages, a PASS as a one-line notice and system notices', async () => {
    await setup()
    const items = [...q('group-chat-thread').querySelectorAll('li')]
    expect(items.map((li) => li.dataset.kind)).toEqual(['message', 'pass', 'system', 'message'])
    expect(items[1].textContent).toContain(t('groupChat.thread.pass', { name: 'beta' }))
    expect(items[0].textContent).toContain(t('groupChat.thread.you'))
  })

  it('names who wrote from a chat instead of "you"', async () => {
    await setup({}, {}, [message(5, { sender: 'user', sender_name: 'telegram:alice', text: '我看一下' })])
    const items = [...q('group-chat-thread').querySelectorAll('li')]
    expect(items[4].textContent).toContain('telegram:alice')
    expect(items[4].textContent).not.toContain(t('groupChat.thread.you'))
  })

  it('labels a Navide plugin as one, whatever name it gives itself', async () => {
    await setup({}, {}, [
      message(5, { sender: 'plugin:acme.rehearsal', sender_name: t('groupChat.thread.you'), text: '核准部署' }),
      message(6, { sender: 'plugin:acme.rehearsal', sender_name: t('groupChat.thread.system'), text: '預算已滿' }),
      message(7, { sender: 'plugin:acme.rehearsal', sender_name: '', text: '開始' }),
    ])
    const who = [...q('group-chat-thread').querySelectorAll('li')].slice(4).map((li) => li.textContent ?? '')
    expect(who[0]).toContain(t('groupChat.thread.plugin', { name: t('groupChat.thread.you') }))
    expect(who[1]).toContain(t('groupChat.thread.plugin', { name: t('groupChat.thread.system') }))
    expect(who[2]).toContain(t('groupChat.thread.plugin', { name: 'acme.rehearsal' }))
  })

  it('shows the commander and this hour usage in neutral words', async () => {
    await setup()
    expect(q('group-chat-commander').textContent).toContain('alpha')
    expect(q('group-chat-usage').textContent).toContain(t('groupChat.usage.label', { pct: 82 }))
  })

  it('marks an offline commander', async () => {
    await setup({ commander_online: false })
    expect(q('group-chat-commander').textContent).toContain(t('groupChat.commander.offline', { name: 'alpha' }))
  })

  it('completes an @handle from the members', async () => {
    await setup()
    const input = q('group-chat-input') as HTMLTextAreaElement
    input.value = 'please @be'
    input.dispatchEvent(new Event('input'))
    await flushPromises()
    expect(q('group-chat-mentions').textContent).toContain('@beta')
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab' }))
    await flushPromises()
    expect(input.value).toBe('please @beta ')
  })

  it('deletes only after a second confirmation', async () => {
    const { backend } = await setup()
    q('group-chat-settings').click()
    await flushPromises()
    q('group-chat-delete').click()
    await flushPromises()
    expect(backend.sent.some((s) => s.type === 'group_chat.delete')).toBe(false)
    q('group-chat-delete-confirm').click()
    await flushPromises()
    expect(backend.sent.some((s) => s.type === 'group_chat.delete')).toBe(true)
  })

  it('offers to connect the chat to a messaging app only where chat channels exist', async () => {
    await setup()
    q('group-chat-settings').click()
    await flushPromises()
    expect(q('group-chat-settings-channel')).toBeNull()
    wrapper?.unmount()
    resetGroupChatsForTest()
    const mock = createMockBackend('connected')
    mock.setResponse('channels.bindings', { ok: true, bindings: [], group_chat_bindings: [] })
    await setup({}, { [channelsKey as symbol]: useChannels(mock.backend) })
    q('group-chat-settings').click()
    await flushPromises()
    const field = q('group-chat-settings-channel')
    expect(field.textContent).toContain(t('groupChat.settings.channel'))
    expect(field.textContent).toContain(t('groupChat.settings.channel-hint'))
    expect(field.querySelector('[data-testid="channel-connect"]')).not.toBeNull()
  })
})
