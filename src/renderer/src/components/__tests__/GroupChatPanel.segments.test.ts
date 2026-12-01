// @vitest-environment happy-dom
// Moderated segments in the chat panel (0.2.52 U8): the banner while one runs,
// one foldable block per segment with its order and conclusion card, saving a
// conclusion as a plan, and the user's "ask the commander to converge".
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import GroupChatPanel from '../GroupChatPanel.vue'
import { resetGroupChatsForTest, useGroupChats } from '../../composables/useGroupChats'
import { fakeBackend } from '../../composables/__tests__/commanderFixtures'
import { chatView, message, segment } from '../../composables/__tests__/groupChatFixtures'

const t = i18n.global.t
let wrapper: VueWrapper | null = null

async function setup() {
  const store = useGroupChats()
  const done = segment({ id: 's0', topic: '先做哪個', state: 'ended', conclusion: '先做後端', ended_at: 5 })
  const live = segment()
  const chat = chatView({ segment: live })
  const backend = fakeBackend({
    'group_chat.list': { chats: [chat] },
    'group_chat.get': {
      chat,
      messages: [
        message(1, { sender: 'user', sender_name: '', text: '先做哪個？' }),
        message(2, { kind: 'moderation', segment_id: 's0', text: '🎙 指揮：開主持段「先做哪個」｜理由：需要表態' }),
        message(3, { segment_id: 's0', text: '後端' }),
        message(4, { kind: 'conclusion', segment_id: 's0', text: '先做後端' }),
        message(5, { text: '自由討論' }),
        message(6, { segment_id: 's1', sender: 'p1', text: '我先說' }),
      ],
      segments: [done, live],
    },
    'group_chat.save_conclusion': { rel_path: '.agent-team/plans/team_abc123.html' },
    'group_chat.converge': { id: 'g1' },
  })
  store.bind(backend)
  await flushPromises()
  wrapper = mount(GroupChatPanel, { attachTo: document.body, global: { plugins: [i18n] } })
  store.open('g1')
  await flushPromises()
  return { backend }
}

const q = (id: string) => document.querySelector(`[data-testid="${id}"]`) as HTMLElement
const all = (id: string) => [...document.querySelectorAll(`[data-testid="${id}"]`)] as HTMLElement[]

describe('GroupChatPanel segments', () => {
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    resetGroupChatsForTest()
  })

  it('shows the running segment: topic, whose turn, round and segment usage', async () => {
    await setup()
    const banner = q('group-chat-segment-banner').textContent ?? ''
    expect(banner).toContain(t('groupChat.segment.banner', { topic: '誰接 U2' }))
    expect(banner).toContain(t('groupChat.segment.turn', { name: 'beta' }))
    expect(banner).toContain(t('groupChat.segment.usage', { pct: 25 }))
  })

  it('groups each segment into one block where it began, an ended one folded with its conclusion', async () => {
    await setup()
    const blocks = all('group-chat-segment')
    expect(blocks).toHaveLength(2)
    const thread = [...q('group-chat-thread').children].map((el) => (el as HTMLElement).dataset.kind ?? (el as HTMLElement).dataset.testid)
    expect(thread).toEqual(['message', 'group-chat-segment', 'message', 'group-chat-segment'])
    expect(blocks[0].textContent).toContain('先做後端')
    expect(blocks[0].textContent).not.toContain('後端\n')
    expect(blocks[0].querySelector('.gcp-seg-lines')).toBeNull()
    expect(blocks[1].querySelector('.gcp-seg-lines')?.textContent).toContain('我先說')
    ;(blocks[0].querySelector('.gcp-seg-head') as HTMLElement).click()
    await flushPromises()
    expect(blocks[0].querySelector('.gcp-seg-lines')?.textContent).toContain('🎙 指揮：開主持段')
  })

  it('saves a conclusion as a plan and says where', async () => {
    const { backend } = await setup()
    q('group-chat-save-plan').click()
    await flushPromises()
    expect(backend.sent.find((s) => s.type === 'group_chat.save_conclusion')?.payload).toEqual({ id: 'g1', segment_id: 's0' })
    expect(q('group-chat-saved').textContent).toContain('.agent-team/plans/team_abc123.html')
  })

  it('asks the commander to converge', async () => {
    const { backend } = await setup()
    q('group-chat-converge').click()
    await flushPromises()
    expect(backend.sent.some((s) => s.type === 'group_chat.converge')).toBe(true)
  })
})
