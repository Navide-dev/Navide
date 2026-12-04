// @vitest-environment happy-dom
// New group chat (0.2.52): members join in the order they are ticked, the
// first member is the commander unless the user picks another (or none), and a
// member that is a commander's body is bound by its commander id.
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import GroupChatCreateDialog from '../GroupChatCreateDialog.vue'
import { resetGroupChatsForTest, useGroupChats } from '../../composables/useGroupChats'
import { resetCommandersForTest, useCommanders } from '../../composables/useCommanders'
import { commanderSummary, fakeBackend } from '../../composables/__tests__/commanderFixtures'
import { chatView } from '../../composables/__tests__/groupChatFixtures'

const PANES = [
  { id: 'p1', name: 'alpha', agentKey: 'claude' },
  { id: 'p2', name: 'beta', agentKey: 'codex' },
  { id: 'body-1', name: 'lead', agentKey: 'claude' },
  { id: 'sh', name: 'shell', agentKey: 'terminal' },
]

let wrapper: VueWrapper | null = null

async function setup() {
  const store = useGroupChats()
  const backend = fakeBackend({
    'group_chat.list': { chats: [] },
    'group_chat.create': () => ({ chat: chatView() }),
    'group_chat.get': { chat: chatView(), messages: [], segments: [] },
    'commander.list': { commanders: [commanderSummary()] },
    'commander.tree': { root: { pane_id: 'body-1', name: 'lead', children: [] } },
  })
  store.bind(backend)
  useCommanders().bind(backend)
  await flushPromises()
  wrapper = mount(GroupChatCreateDialog, {
    attachTo: document.body,
    props: { panes: PANES, defaultWorkspace: '/ws' },
    global: { plugins: [i18n] },
  })
  store.openCreate()
  await flushPromises()
  return { store, backend }
}

const q = (id: string) => document.querySelector(`[data-testid="${id}"]`) as HTMLElement
function boxes(): HTMLInputElement[] {
  return [...q('group-chat-create-members').querySelectorAll('input[type="checkbox"]')] as HTMLInputElement[]
}
async function tick(index: number): Promise<void> {
  const box = boxes()[index]
  box.checked = !box.checked
  box.dispatchEvent(new Event('change'))
  await flushPromises()
}
async function name(value: string): Promise<void> {
  const el = q('group-chat-create-name') as HTMLInputElement
  el.value = value
  el.dispatchEvent(new Event('input'))
  await flushPromises()
}
async function submit(): Promise<void> {
  ;(q('group-chat-create-submit').closest('form') as HTMLFormElement).dispatchEvent(new Event('submit'))
  await flushPromises()
}

describe('GroupChatCreateDialog', () => {
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    resetGroupChatsForTest()
    resetCommandersForTest()
  })

  it('leaves plain terminals out of the member list', async () => {
    await setup()
    expect(boxes()).toHaveLength(3)
  })

  it('makes the first ticked member the commander by default', async () => {
    const { backend } = await setup()
    await name('design')
    await tick(1)
    await tick(0)
    expect((q('group-chat-create-commander') as HTMLSelectElement).value).toBe('p2')
    await submit()
    const sent = backend.sent.find((s) => s.type === 'group_chat.create')?.payload
    expect(sent).toMatchObject({ name: 'design', members: ['p2', 'p1'], commander_kind: 'pane', commander_ref: 'p2' })
  })

  it('binds a commander body by its commander id, and allows no commander', async () => {
    const { backend } = await setup()
    await name('ops')
    await tick(2)
    await tick(0)
    await submit()
    expect(backend.sent.find((s) => s.type === 'group_chat.create')?.payload).toMatchObject({
      members: ['body-1', 'p1'], commander_kind: 'commander', commander_ref: 'c1',
    })
  })

  it('creates a chat without a commander when the user picks none', async () => {
    const { backend } = await setup()
    await name('free')
    await tick(0)
    const select = q('group-chat-create-commander') as HTMLSelectElement
    select.value = ''
    select.dispatchEvent(new Event('change'))
    await flushPromises()
    await tick(1)
    await submit()
    expect(backend.sent.find((s) => s.type === 'group_chat.create')?.payload).toMatchObject({
      members: ['p1', 'p2'], commander_kind: '', commander_ref: '',
    })
  })

  it('asks for a name before creating', async () => {
    const { backend } = await setup()
    await tick(0)
    await submit()
    expect(backend.sent.some((s) => s.type === 'group_chat.create')).toBe(false)
  })

  it('starts on the auto budget and three rounds, and takes no round limit', async () => {
    const { backend } = await setup()
    await name('limits')
    await tick(0)
    expect((q('group-chat-create-budget-kind') as HTMLSelectElement).value).toBe('auto')
    expect((q('group-chat-create-rounds-number') as HTMLInputElement).value).toBe('3')
    const rounds = q('group-chat-create-rounds-kind') as HTMLSelectElement
    rounds.value = 'unlimited'
    rounds.dispatchEvent(new Event('change'))
    await flushPromises()
    expect(q('group-chat-create-rounds-number')).toBeNull()
    await submit()
    expect(backend.sent.find((s) => s.type === 'group_chat.create')?.payload).toMatchObject({
      budget_per_hour: -1, max_rounds: 0,
    })
  })
})
