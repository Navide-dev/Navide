// @vitest-environment happy-dom
// Create Navide bot (plan navide-bot-0-2-51_4cb970): the one dialog for making
// a commander. A new bot gets a body pane through the window's spawn, which is
// then upgraded through the existing commander.upgrade_pane; a pane handed in
// is upgraded in place, as before.
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import CommanderCreateDialog, { type CommanderCreatePane } from '../CommanderCreateDialog.vue'
import { resetCommandersForTest, useCommanders } from '../../composables/useCommanders'
import { commanderSummary, fakeBackend, refusal, type FakeBackend } from '../../composables/__tests__/commanderFixtures'

const t = i18n.global.t
const WS = '/work/Agent-Team'
const SPECS = [
  { agentKey: 'claude', label: 'Claude Code', modelArgs: ['--model', '{model}'], effortArgs: ['--effort', '{effort}'], knownEfforts: ['low', 'high'] },
  { agentKey: 'aider', label: 'Aider' },
]
const SHELL_PANE: CommanderCreatePane = { id: 'shell', name: 'shell', agentKey: 'claude', workspacePath: WS }

let wrapper: VueWrapper | null = null

function setup(answers: Record<string, unknown> = {}, opts: { bodyTimeoutMs?: number } = {}) {
  const store = useCommanders()
  const backend: FakeBackend = fakeBackend({ 'commander.list': { commanders: [] }, ...answers })
  store.bind(backend)
  wrapper = mount(CommanderCreateDialog, {
    attachTo: document.body,
    props: {
      agentSpecs: SPECS as never,
      panes: [SHELL_PANE],
      defaultWorkspace: WS,
      loadAccounts: async () => [
        { id: 'acc-work', agentKey: 'claude', name: 'Work' },
        { id: 'acc-other', agentKey: 'aider', name: 'Other CLI' },
      ],
      bodyTimeoutMs: opts.bodyTimeoutMs ?? 5_000,
    },
    global: { plugins: [i18n] },
  })
  return { store, backend, w: wrapper }
}

const q = (id: string) => document.querySelector(`[data-testid="${id}"]`) as HTMLElement | null
function setValue(id: string, value: string): void {
  const el = q(id) as HTMLInputElement | HTMLSelectElement
  el.value = value
  el.dispatchEvent(new Event(el.tagName === 'SELECT' ? 'change' : 'input'))
}

describe('CommanderCreateDialog – Create Navide bot', () => {
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    resetCommandersForTest()
  })

  it('shows the bot fields under the Navide bot title, with this machine as the only pickable one', async () => {
    const { store } = setup()
    store.openCreate()
    await flushPromises()
    expect(q('commander-create')?.getAttribute('aria-label')).toBe(t('commander.create.title'))
    for (const id of ['avatar', 'name', 'duty', 'cli', 'model', 'effort', 'account', 'machine', 'workspace', 'bindings', 'template']) {
      expect(q(`commander-create-${id}`), id).not.toBeNull()
    }
    expect(q('commander-create-pane')).toBeNull()
    const machine = q('commander-create-machine') as HTMLSelectElement
    expect([...machine.options].map((o) => [o.value, o.disabled])).toEqual([['local', false], ['remote', true]])
    expect(machine.value).toBe('local')
    expect((q('commander-create-workspace') as HTMLInputElement).value).toBe(WS)
    // Every CLI on offer, and only the picked CLI's accounts.
    expect([...(q('commander-create-cli') as HTMLSelectElement).options].map((o) => o.value)).toEqual(['claude', 'aider'])
    expect([...(q('commander-create-account') as HTMLSelectElement).options].map((o) => o.value)).toEqual(['', 'acc-work'])
  })

  it('hides model and effort for a CLI that cannot take them', async () => {
    const { store } = setup()
    store.openCreate()
    await flushPromises()
    setValue('commander-create-cli', 'aider')
    await flushPromises()
    expect(q('commander-create-model')).toBeNull()
    expect(q('commander-create-effort')).toBeNull()
    expect(q('commander-create-account')).not.toBeNull()
  })

  it('opens a hidden avatar picker for the icon and colour', async () => {
    const { store } = setup()
    store.openCreate()
    await flushPromises()
    expect(q('commander-create-avatar-picker')).toBeNull()
    q('commander-create-avatar')!.click()
    await flushPromises()
    expect(q('commander-create-avatar-picker')).not.toBeNull()
  })

  it('a template fills the name and duty and suggests bindings, and sends nothing', async () => {
    const { store, backend } = setup()
    store.openCreate()
    await flushPromises()
    const sentBefore = backend.sent.length
    setValue('commander-create-template', 'release')
    await flushPromises()
    expect((q('commander-create-name') as HTMLInputElement).value).toBe(t('commander.create.tpl.release.name'))
    expect((q('commander-create-duty') as HTMLTextAreaElement).value).toBe(t('commander.create.tpl.release.duty'))
    expect(q('commander-create-binding-hint')?.textContent).toBe(t('commander.create.tpl.release.binding'))

    // Switching template replaces a name the template wrote, not one the user typed.
    setValue('commander-create-template', 'daily')
    await flushPromises()
    expect((q('commander-create-name') as HTMLInputElement).value).toBe(t('commander.create.tpl.daily.name'))
    setValue('commander-create-name', 'My bot')
    setValue('commander-create-template', 'support')
    await flushPromises()
    expect((q('commander-create-name') as HTMLInputElement).value).toBe('My bot')
    expect(backend.sent.length).toBe(sentBefore)
  })

  it('needs a name', async () => {
    const { store, w } = setup()
    store.openCreate()
    await flushPromises()
    q('commander-create-submit')!.click()
    await flushPromises()
    expect(document.body.textContent).toContain(t('commander.create.name-required'))
    expect(w.emitted('spawn')).toBeUndefined()
  })

  it('spawns the body pane, upgrades it once it appears, then opens the detail', async () => {
    const made = commanderSummary({ id: 'c9', name: 'Release bot' })
    const { store, backend, w } = setup({
      'commander.upgrade_pane': { commander: made },
    })
    store.openCreate()
    await flushPromises()
    setValue('commander-create-name', 'Release bot')
    setValue('commander-create-duty', 'Runs releases')
    setValue('commander-create-model', 'opus-5')
    setValue('commander-create-effort', 'high')
    setValue('commander-create-account', 'acc-work')
    await flushPromises()
    q('commander-create-submit')!.click()
    await flushPromises()

    expect(w.emitted('spawn')?.[0]?.[0]).toEqual({
      agentKey: 'claude', roleKey: '', stageId: '', workspacePath: WS, customName: 'Release bot',
      model: 'opus-5', effort: 'high', profileId: 'acc-work',
    })
    expect(q('commander-create-opening')).not.toBeNull()
    expect(backend.sent.some((s) => s.type === 'commander.upgrade_pane')).toBe(false)

    await w.setProps({ panes: [SHELL_PANE, { id: 'body-new', name: 'Release bot', agentKey: 'claude', workspacePath: WS }] })
    await new Promise((r) => setTimeout(r, 600))
    await flushPromises()

    const upgrade = backend.sent.find((s) => s.type === 'commander.upgrade_pane')
    expect(upgrade?.payload).toMatchObject({
      pane_id: 'body-new', name: 'Release bot', duty: 'Runs releases', agent_key: 'claude',
      account_id: 'acc-work', model: 'opus-5', workspaces: [WS],
    })
    expect(backend.sent.some((s) => s.type === 'commander.create')).toBe(false)
    expect(store.createOpen.value).toBe(false)
    expect(store.detailId.value).toBe('c9')
  })

  it('retries the upgrade while the backend does not know the new pane yet', async () => {
    let calls = 0
    const { store, backend, w } = setup({
      'commander.upgrade_pane': () => (++calls === 1 ? refusal('BAD_REQUEST', 'no such pane') : { commander: commanderSummary({ id: 'c9' }) }),
    })
    store.openCreate()
    await flushPromises()
    setValue('commander-create-name', 'Bot')
    q('commander-create-submit')!.click()
    await w.setProps({ panes: [SHELL_PANE, { id: 'b', name: 'Bot', agentKey: 'claude', workspacePath: WS }] })
    await new Promise((r) => setTimeout(r, 1_300))
    await flushPromises()
    expect(backend.sent.filter((s) => s.type === 'commander.upgrade_pane')).toHaveLength(2)
    expect(store.detailId.value).toBe('c9')
  })

  it('does not take a same-named pane on another CLI or in another workspace as the body', async () => {
    const { store, backend, w } = setup({ 'commander.upgrade_pane': { commander: commanderSummary({ id: 'c9' }) } }, { bodyTimeoutMs: 700 })
    store.openCreate()
    await flushPromises()
    setValue('commander-create-name', 'Bot')
    q('commander-create-submit')!.click()
    await w.setProps({ panes: [
      SHELL_PANE,
      { id: 'other-cli', name: 'Bot', agentKey: 'aider', workspacePath: WS },
      { id: 'other-ws', name: 'Bot', agentKey: 'claude', workspacePath: '/elsewhere' },
    ] })
    await new Promise((r) => setTimeout(r, 1_300))
    await flushPromises()
    expect(backend.sent.some((s) => s.type === 'commander.upgrade_pane')).toBe(false)
    expect(q('commander-create-open-error')?.textContent).toBe(t('commander.create.body-timeout'))
  })

  it('upgrades nothing when more than one new pane could be the body', async () => {
    const { store, backend, w } = setup({ 'commander.upgrade_pane': { commander: commanderSummary({ id: 'c9' }) } })
    store.openCreate()
    await flushPromises()
    setValue('commander-create-name', 'Bot')
    q('commander-create-submit')!.click()
    await w.setProps({ panes: [
      SHELL_PANE,
      { id: 'b1', name: 'Bot', agentKey: 'claude', workspacePath: WS },
      { id: 'b2', name: 'Bot', agentKey: 'claude', workspacePath: WS },
    ] })
    await new Promise((r) => setTimeout(r, 700))
    await flushPromises()
    expect(backend.sent.some((s) => s.type === 'commander.upgrade_pane')).toBe(false)
    expect(q('commander-create-open-error')?.textContent).toBe(t('commander.create.body-ambiguous'))
    expect(store.createOpen.value).toBe(true)
  })

  it('says so when the body pane never shows up', async () => {
    const { store, w } = setup({}, { bodyTimeoutMs: 300 })
    store.openCreate()
    await flushPromises()
    setValue('commander-create-name', 'Bot')
    q('commander-create-submit')!.click()
    await new Promise((r) => setTimeout(r, 900))
    await flushPromises()
    expect(q('commander-create-open-error')?.textContent).toBe(t('commander.create.body-timeout'))
    expect(store.createOpen.value).toBe(true)
    expect(w.emitted('spawn')).toHaveLength(1)
  })

  it('upgrades a pane in place when opened on one, without spawning', async () => {
    const { store, backend, w } = setup({ 'commander.upgrade_pane': { commander: commanderSummary({ id: 'c2' }) } })
    store.openCreate('shell')
    await flushPromises()
    expect(q('commander-create')?.getAttribute('aria-label')).toBe(t('commander.create.upgrade-title'))
    expect((q('commander-create-pane') as HTMLSelectElement).value).toBe('shell')
    expect(q('commander-create-effort')).toBeNull()
    expect(q('commander-create-account')).toBeNull()
    q('commander-create-submit')!.click()
    await flushPromises()
    expect(w.emitted('spawn')).toBeUndefined()
    expect(backend.sent.find((s) => s.type === 'commander.upgrade_pane')?.payload).toMatchObject({ pane_id: 'shell', name: 'shell' })
    expect(store.detailId.value).toBe('c2')
  })
})
