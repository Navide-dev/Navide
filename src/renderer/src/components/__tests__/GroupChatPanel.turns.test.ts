// @vitest-environment happy-dom
// The user in a moderated segment, private notes and plugin moderation (0.2.59):
// the user named "you" in the order, their turn with a skip button, a member's
// private note card, "moderated by <plugin>" and the moderating plugin not open.
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import GroupChatPanel from '../GroupChatPanel.vue'
import { resetGroupChatsForTest, useGroupChats } from '../../composables/useGroupChats'
import { fakeBackend } from '../../composables/__tests__/commanderFixtures'
import { chatView, message, segment } from '../../composables/__tests__/groupChatFixtures'
import { pluginCommands } from '../../lib/pluginCommands'
import { usePluginInventory } from '../../composables/usePluginInventory'
import type { GroupChatView } from '../../lib/groupChat'

const t = i18n.global.t
let wrapper: VueWrapper | null = null

async function setup(chat: GroupChatView, answers: Record<string, unknown> = {}, props: Record<string, unknown> = {}) {
  const store = useGroupChats()
  const backend = fakeBackend({
    'group_chat.list': { chats: [chat] },
    'group_chat.get': { chat, messages: [message(1, { segment_id: 's1', text: '我先說' })], segments: chat.segment ? [chat.segment] : [] },
    'group_chat.pass': { message: message(2, { kind: 'pass', sender: 'user', segment_id: 's1' }) },
    'group_chat.end_segment': { message: message(3, { kind: 'system', sender: '', segment_id: 's1', text: '結束' }) },
    'group_chat.get_brief': { text: '你是採購經理林先生。' },
    ...answers,
  })
  store.bind(backend)
  await flushPromises()
  wrapper = mount(GroupChatPanel, { attachTo: document.body, props, global: { plugins: [i18n] } })
  store.open('g1')
  await flushPromises()
  return { backend }
}

const q = (id: string) => document.querySelector(`[data-testid="${id}"]`) as HTMLElement | null
const input = () => q('group-chat-input') as HTMLTextAreaElement

const userTurn = () => chatView({ segment: segment({ order: ['p1', 'user'], turn: 1 }) })
const pluginLed = (over: Partial<GroupChatView> = {}) => chatView({
  commander_kind: 'plugin', commander_ref: 'acme.rehearsal', commander_plugin: 'acme.rehearsal',
  owner_plugin: 'acme.rehearsal', commander_pane: '', commander_online: true,
  segment: segment({ order: ['p1', 'user'] }), ...over,
})

describe('GroupChatPanel turns and moderation', () => {
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    pluginCommands.value = []
    usePluginInventory().installed.value = []
    Reflect.deleteProperty(window, 'agentTeam')
    resetGroupChatsForTest()
  })

  it('names the user "you" in the order line', async () => {
    await setup(userTurn())
    const order = document.querySelector('.gcp-seg-order')?.textContent ?? ''
    expect(order).toBe(t('groupChat.segment.order', { names: `alpha → ${t('groupChat.thread.you')}` }))
    expect(order).not.toContain('user')
  })

  it("on the user's turn: says so in the banner and the composer, and skips", async () => {
    const { backend } = await setup(userTurn())
    const banner = q('group-chat-segment-banner')?.textContent ?? ''
    expect(banner).toContain(t('groupChat.segment.your-turn'))
    expect(banner).not.toContain('—')
    expect(input().placeholder).toBe(t('groupChat.segment.your-turn'))
    expect(q('group-chat-converge')).not.toBeNull()
    q('group-chat-pass')!.click()
    await flushPromises()
    expect(backend.sent.find((s) => s.type === 'group_chat.pass')?.payload).toEqual({ id: 'g1' })
  })

  it("shows no skip and the usual placeholder on a member's turn", async () => {
    await setup(chatView({ segment: segment({ order: ['p1', 'user'], turn: 0 }) }))
    expect(q('group-chat-pass')).toBeNull()
    expect(input().placeholder).toBe(t('groupChat.composer.placeholder'))
    expect(q('group-chat-segment-banner')?.textContent).toContain(t('groupChat.segment.turn', { name: 'alpha' }))
  })

  it("opens a member's private note from its tag and closes it", async () => {
    const chat = chatView()
    chat.members[0] = { ...chat.members[0], has_brief: true }
    const { backend } = await setup(chat)
    const tags = document.querySelectorAll('[data-testid="group-chat-brief-tag"]')
    expect(tags).toHaveLength(1)
    expect(tags[0].textContent).toBe(t('groupChat.member.brief'))
    expect(q('group-chat-brief')).toBeNull()
    ;(tags[0] as HTMLElement).click()
    await flushPromises()
    expect(backend.sent.find((s) => s.type === 'group_chat.get_brief')?.payload).toEqual({ id: 'g1', pane_id: 'p1' })
    expect(q('group-chat-brief')?.textContent).toContain('你是採購經理林先生。')
    q('group-chat-brief-close')!.click()
    await flushPromises()
    expect(q('group-chat-brief')).toBeNull()
  })

  it('names the moderating plugin in the header, without the offline colour', async () => {
    pluginCommands.value = [{ commandId: 'acme.rehearsal.go', title: 'Go', pluginId: 'acme.rehearsal', pluginName: '對手排練' }]
    await setup(pluginLed({ commander_online: false }))
    const commander = q('group-chat-commander')!
    expect(commander.textContent).toBe(t('groupChat.panel.moderated-by', { name: '對手排練' }))
    expect(commander.classList.contains('gcp-warn')).toBe(false)
  })

  it("names the moderating plugin by its manifest's name first, in the header and the settings", async () => {
    usePluginInventory().installed.value = [{ id: 'acme.rehearsal', displayName: '對手排練', requires: [], sensitive: [] }]
    pluginCommands.value = [{ commandId: 'acme.rehearsal.go', title: 'Go', pluginId: 'acme.rehearsal', pluginName: 'Other' }]
    await setup(pluginLed({ commander_online: false }))
    expect(q('group-chat-commander')?.textContent).toBe(t('groupChat.panel.moderated-by', { name: '對手排練' }))
    q('group-chat-settings')!.click()
    await flushPromises()
    const select = q('group-chat-settings-commander') as HTMLSelectElement
    expect([...select.options].find((o) => o.value === 'plugin:acme.rehearsal')?.textContent).toBe('對手排練')
  })

  it('reads the installed list when the moderating plugin is not in it yet', async () => {
    const listInstalled = async () => [{ id: 'acme.rehearsal', displayName: '對手排練', requires: [], sensitive: [] }]
    Object.assign(window, { agentTeam: { plugins: { listInstalled, listFactoryPackages: async () => [] } } })
    await setup(pluginLed())
    await flushPromises()
    expect(q('group-chat-commander')?.textContent).toBe(t('groupChat.panel.moderated-by', { name: '對手排練' }))
  })

  it("falls back to the plugin's view title, then its id", async () => {
    await setup(pluginLed(), {}, { pluginContributions: [{ pluginId: 'acme.rehearsal', title: 'Rehearsal', contributionKey: 'k', location: 'left' }] as never })
    expect(q('group-chat-commander')?.textContent).toBe(t('groupChat.panel.moderated-by', { name: 'Rehearsal' }))
    wrapper?.unmount()
    resetGroupChatsForTest()
    await setup(pluginLed())
    expect(q('group-chat-commander')?.textContent).toBe(t('groupChat.panel.moderated-by', { name: 'acme.rehearsal' }))
  })

  it('when the moderating plugin is not open for a conclusion: opens it or ends the part', async () => {
    const { backend } = await setup(pluginLed({ commander_online: false, segment: segment({ state: 'closing' }) }))
    const banner = q('group-chat-segment-banner')!
    expect(banner.textContent).toContain(t('groupChat.segment.plugin-offline'))
    expect(banner.textContent).toContain(t('groupChat.segment.plugin-offline-hint'))
    expect(banner.classList.contains('is-plugin-away')).toBe(true)
    q('group-chat-open-plugin')!.click()
    expect(wrapper!.emitted('open-plugin')).toEqual([['acme.rehearsal']])
    q('group-chat-end-segment')!.click()
    await flushPromises()
    expect(backend.sent.find((s) => s.type === 'group_chat.end_segment')?.payload).toEqual({ id: 'g1' })
  })

  it('settings show the moderating plugin as the commander and save it unchanged', async () => {
    pluginCommands.value = [{ commandId: 'acme.rehearsal.go', title: 'Go', pluginId: 'acme.rehearsal', pluginName: '對手排練' }]
    const chat = pluginLed()
    const { backend } = await setup(chat, { 'group_chat.update': { chat } })
    q('group-chat-settings')!.click()
    await flushPromises()
    const select = q('group-chat-settings-commander') as HTMLSelectElement
    expect(select.value).toBe('plugin:acme.rehearsal')
    expect(select.selectedOptions[0].textContent).toBe('對手排練')
    q('group-chat-settings-save')!.click()
    await flushPromises()
    const changes = backend.sent.find((s) => s.type === 'group_chat.update')?.payload.changes as Record<string, unknown>
    expect(changes).toMatchObject({ commander_kind: 'plugin', commander_ref: 'acme.rehearsal' })
  })

  it('settings may hand a plugin-led chat to a member', async () => {
    const chat = pluginLed()
    const { backend } = await setup(chat, { 'group_chat.update': { chat } })
    q('group-chat-settings')!.click()
    await flushPromises()
    const select = q('group-chat-settings-commander') as HTMLSelectElement
    expect([...select.options].map((o) => o.value)).toEqual(['', 'plugin:acme.rehearsal', 'p1', 'p2'])
    select.value = 'p1'
    select.dispatchEvent(new Event('change'))
    q('group-chat-settings-save')!.click()
    await flushPromises()
    const changes = backend.sent.find((s) => s.type === 'group_chat.update')?.payload.changes as Record<string, unknown>
    expect(changes).toMatchObject({ commander_kind: 'pane', commander_ref: 'p1' })
  })

  it("lists no plugin commander for the user's own chat", async () => {
    await setup(userTurn())
    q('group-chat-settings')!.click()
    await flushPromises()
    const select = q('group-chat-settings-commander') as HTMLSelectElement
    expect([...select.options].some((o) => o.value.startsWith('plugin:'))).toBe(false)
    expect(select.value).toBe('p1')
  })

  it('keeps the usual banner while the plugin is open, or the part is still running', async () => {
    await setup(pluginLed({ commander_online: true, segment: segment({ state: 'closing' }) }))
    expect(q('group-chat-open-plugin')).toBeNull()
    expect(q('group-chat-segment-banner')?.textContent).toContain(t('groupChat.segment.closing'))
    wrapper?.unmount()
    resetGroupChatsForTest()
    await setup(pluginLed({ commander_online: false }))
    expect(q('group-chat-open-plugin')).toBeNull()
    expect(q('group-chat-end-segment')).toBeNull()
  })
})
