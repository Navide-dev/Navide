// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import CommanderDetail from '../CommanderDetail.vue'
import { resetCommandersForTest, useCommanders } from '../../composables/useCommanders'
import { commanderSummary, fakeBackend, refusal, tree } from '../../composables/__tests__/commanderFixtures'
import type { CommanderSwapPreview } from '../../lib/commander'

const t = i18n.global.t
let mounted: ReturnType<typeof mount> | null = null

const PREVIEW: CommanderSwapPreview = {
  commander_id: 'c1',
  current: { agent_key: 'claude', account_id: '', model: '' },
  carry: { name: 'Navide指揮', duty: true, memory_lines: 128, skills: ['verify', 'minimax-vision'], mcp: [], bindings: 3, dispatches: 4 },
  left_behind: [{ kind: 'session', agent_key: 'claude', pane_id: 'body-1', has_session: true }],
  body_live: true,
  agents: [{ agent_key: 'claude', label: 'Claude Code' }, { agent_key: 'codex', label: 'Codex' }],
  accounts: [{ id: 'acct-work', agent_key: 'claude', name: 'Work' }],
}

async function openSwap(swap: unknown, switched: unknown = { ok: true, pane_id: 'body-2', agent_key: 'codex' }, preview: CommanderSwapPreview = PREVIEW) {
  const summary = commanderSummary()
  const backend = fakeBackend({
    'commander.list': { commanders: [summary] },
    'commander.tree': tree('c1', []),
    'commander.get': { commander: summary, memory: '', tree: tree('c1', []) },
    'commander.swap_preview': preview,
    'commander.swap_cli': swap,
    'pane.switch_cli': switched,
    'pane.switch_cli_cancel': { ok: true },
  })
  const store = useCommanders()
  store.bind(backend)
  await flushPromises()
  store.openDetail('c1')
  // The real Teleport: the stub re-creates its children on every render,
  // which would remount the stateful dialog.
  mounted = mount(CommanderDetail, {
    props: { agentLabel: (k: string) => (k === 'codex' ? 'Codex' : 'Claude Code') },
    global: { plugins: [i18n] },
  })
  const wrapper = new DOMWrapper(document.body)
  await flushPromises()
  await wrapper.find('[data-testid="commander-swap-open"]').trigger('click')
  await flushPromises()
  return { wrapper, backend, store }
}

describe('CommanderSwapDialog', () => {
  afterEach(() => {
    mounted?.unmount()
    mounted = null
    resetCommandersForTest()
  })

  it('lists what comes along and what stays behind, defaulting to another CLI', async () => {
    const { wrapper } = await openSwap(undefined)
    await wrapper.find('[data-testid="commander-swap-newpane"]').setValue(true)
    const carry = wrapper.find('[data-testid="commander-swap-carry"]').text()
    expect(carry).toContain(t('commander.swap.carry-memory', { count: 128 }))
    expect(carry).toContain(t('commander.swap.carry-bindings', { count: 3 }))
    expect(carry).toContain(t('commander.swap.carry-dispatches', { count: 4 }))
    expect(wrapper.find('[data-testid="commander-swap-left"]').text())
      .toContain(t('commander.swap.left-session', { agent: 'Claude Code' }))
    expect(wrapper.find('[data-agent="codex"]').attributes('aria-checked')).toBe('true')
    // Codex runs on its own sign-in: no account to pick.
    expect(wrapper.find('[data-testid="commander-swap-account"]').attributes('disabled')).toBeDefined()
  })

  it('sends the chosen CLI, account id and old-pane choice, then reports the swap', async () => {
    const swapped = commanderSummary({ agent_key: 'claude', account_id: 'acct-work' })
    const { wrapper, backend } = await openSwap({
      pane_id: 'p2', name: 'Navide指揮', old_body: 'put_away', handoff_truncated: false, commander: swapped,
    })
    await wrapper.find('[data-testid="commander-swap-newpane"]').setValue(true)
    await wrapper.find('[data-agent="claude"]').trigger('click')
    await wrapper.find('[data-testid="commander-swap-account"]').setValue('acct-work')
    await wrapper.find('[data-testid="commander-swap-retire"]').setValue(true)
    await wrapper.find('[data-testid="commander-swap-submit"]').trigger('click')
    await flushPromises()

    expect(backend.sent.find((m) => m.type === 'commander.swap_cli')?.payload)
      .toEqual({ id: 'c1', agent_key: 'claude', account_id: 'acct-work', retire_old: true })
    expect(wrapper.find('[data-testid="commander-swap"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="commander-swap-notice"]').text())
      .toContain(t('commander.swap.done', { agent: 'Claude Code', name: 'Navide指揮' }))
  })

  it('keeps the dialog open with the error when the swap was undone', async () => {
    const { wrapper, store } = await openSwap(refusal('BAD_REQUEST', 'the swap was undone: boom'))
    await wrapper.find('[data-testid="commander-swap-newpane"]').setValue(true)
    await wrapper.find('[data-testid="commander-swap-submit"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="commander-swap-error"]').text()).toContain('the swap was undone')
    expect(store.byId('c1')?.agent_key).toBe('claude')
  })

  it('says where to allow the key when agents may not use it', async () => {
    const { wrapper } = await openSwap(refusal('AGENTS_NOT_ALLOWED', 'raw reason'))
    await wrapper.find('[data-testid="commander-swap-newpane"]').setValue(true)
    await wrapper.find('[data-testid="commander-swap-submit"]').trigger('click')
    await flushPromises()

    const told = wrapper.find('[data-testid="commander-swap-error"]').text()
    expect(told).toBe(t('commander.swap.key-not-allowed', { agent: 'Codex' }))
    expect(told).toContain('Codex')
    expect(told).toContain(t('settings.accounts.api-keys.detail.allow-agents'))
    expect(told).not.toContain('raw reason')
  })

  it('cannot submit the CLI and account the commander already has', async () => {
    const { wrapper } = await openSwap(undefined)
    await wrapper.find('[data-agent="claude"]').trigger('click')
    expect(wrapper.find('[data-testid="commander-swap-submit"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="commander-swap-unchanged"]').text()).toBe(t('commander.swap.unchanged-note'))
  })

  it('marks the CLI and the account in use now', async () => {
    const { wrapper } = await openSwap(undefined, undefined, { ...PREVIEW, current: { agent_key: 'claude', account_id: 'acct-work', model: '' } })
    const current = wrapper.find('[data-agent="claude"]')
    expect(current.attributes('data-current')).toBeDefined()
    expect(current.find('.cs-current').text()).toBe(t('commander.swap.current-tag'))
    expect(wrapper.find('[data-agent="codex"]').attributes('data-current')).toBeUndefined()
    // Another CLI is picked by default: no reason shown yet.
    expect(wrapper.find('[data-testid="commander-swap-unchanged"]').exists()).toBe(false)
    await current.trigger('click')
    const options = wrapper.findAll('[data-testid="commander-swap-account"] option').map((o) => o.text())
    expect(options).toEqual([t('commander.swap.account-live'), t('commander.swap.account-current', { name: 'Work' })])
    await wrapper.find('[data-testid="commander-swap-account"]').setValue('acct-work')
    expect(wrapper.find('[data-testid="commander-swap-unchanged"]').exists()).toBe(true)
    await wrapper.find('[data-testid="commander-swap-account"]').setValue('')
    expect(wrapper.find('[data-testid="commander-swap-unchanged"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="commander-swap-submit"]').attributes('disabled')).toBeUndefined()
  })

  it('switches the commander\'s own pane in place by default', async () => {
    const { wrapper, backend } = await openSwap(undefined)
    expect(wrapper.find('[data-testid="commander-swap-inplace"]').element).toHaveProperty('checked', true)
    // Nothing is left behind in place: the old conversation is handed over.
    expect(wrapper.find('[data-testid="commander-swap-left"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="commander-swap-retire"]').exists()).toBe(false)
    await wrapper.find('[data-testid="commander-swap-submit"]').trigger('click')
    await flushPromises()

    expect(backend.sent.find((m) => m.type === 'pane.switch_cli')?.payload)
      .toEqual({ pane_id: 'body-1', agent_key: 'codex', account_id: '' })
    expect(backend.sent.some((m) => m.type === 'commander.swap_cli')).toBe(false)
    expect(wrapper.find('[data-testid="commander-swap"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="commander-swap-notice"]').text())
      .toContain(t('commander.swap.done-inplace', { agent: 'Codex' }))
  })

  it('calls an in-place switch off while it is under way', async () => {
    let answer!: (payload: unknown) => void
    const { wrapper, backend, store } = await openSwap(undefined, () => new Promise((done) => { answer = done }))
    await wrapper.find('[data-testid="commander-swap-submit"]').trigger('click')
    const button = wrapper.find('[data-testid="commander-swap-cancel"]')
    expect(button.attributes('disabled')).toBeDefined()
    backend.emit('pane.switch_cli_asking', { pane_id: 'body-1', asking: true })
    await flushPromises()
    expect(wrapper.find('[data-testid="commander-swap-writing"]').text()).toBe(t('paneCliSwitch.writing', { agent: 'Claude Code' }))
    expect(button.attributes('disabled')).toBeUndefined()
    await button.trigger('click')
    await flushPromises()
    expect(backend.sent.filter((m) => m.type === 'pane.switch_cli_cancel').map((m) => m.payload)).toEqual([{ pane_id: 'body-1' }])
    expect(wrapper.find('[data-testid="commander-swap"]').exists()).toBe(false)
    answer({ ok: false, error_code: 'switch-cancelled' })
    await flushPromises()
    expect(store.opError.value).toBe('')
  })

  it.each([['asked', 'Codex', 'Claude Code'], ['itself', 'Claude Code', 'Codex']])(
    'says which CLI did not start again and which one the pane is on (%s)', async (not_back, old, agent) => {
      const { wrapper } = await openSwap(undefined, { ok: false, error: 'x', error_code: 'switch-spawn-failed', restored: false, not_back })
      await wrapper.find('[data-testid="commander-swap-submit"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-testid="commander-swap-error"]').text()).toBe(t('paneCliSwitch.not-back', { old, agent }))
    })

  it('says the handoff may be there already when it is not sent again', async () => {
    const { wrapper } = await openSwap(undefined, { ok: false, error: 'x', error_code: 'switch-spawn-failed', restored: false, not_back: 'asked', handoff_unsure: true })
    await flushPromises()
    await wrapper.find('[data-testid="commander-swap-submit"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="commander-swap-error"]').text()).toBe(t('paneCliSwitch.not-back-unsure', { old: 'Codex', agent: 'Claude Code' }))
  })

  it('keeps the dialog open with the reason when an in-place switch is refused', async () => {
    const { wrapper } = await openSwap(undefined, { ok: false, error: 'the pane is working', error_code: 'pane-busy' })
    await wrapper.find('[data-testid="commander-swap-submit"]').trigger('click')
    await flushPromises()
    const shown = wrapper.find('[data-testid="commander-swap-error"]').text()
    expect(shown).toBe(t('paneCliSwitch.refused', { reason: t('paneCliSwitch.reason.busy') }))
    expect(shown).not.toContain('the pane is working')
  })

  it('names the old CLI when its handoff was not finished in time', async () => {
    const { wrapper } = await openSwap(undefined, { ok: false, error_code: 'pane-busy', still_writing: true })
    await wrapper.find('[data-testid="commander-swap-submit"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="commander-swap-error"]').text())
      .toBe(t('paneCliSwitch.refused', { reason: t('paneCliSwitch.reason.still-writing', { agent: 'Claude Code' }) }))
  })

  it('greys out a CLI that is not installed and never picks it', async () => {
    const preview = { ...PREVIEW, agents: [
      { agent_key: 'claude', label: 'Claude Code', installed: true },
      { agent_key: 'aider', label: 'Aider', installed: true },
      { agent_key: 'codex', label: 'Codex', installed: false },
    ] }
    const { wrapper } = await openSwap(undefined, undefined, preview)
    const codex = wrapper.find('[data-testid="commander-swap"] [data-agent="codex"]')
    expect(codex.attributes('disabled')).toBeDefined()
    expect(codex.text()).toBe(t('label.agent-not-installed', { label: 'Codex' }))
    expect(wrapper.find('[data-testid="commander-swap"] [data-agent="aider"]').attributes('aria-checked')).toBe('true')
  })
})
