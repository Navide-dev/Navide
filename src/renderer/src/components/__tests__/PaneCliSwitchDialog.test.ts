// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import PaneCliSwitchDialog from '../PaneCliSwitchDialog.vue'
import { cliSwitchReason } from '../../lib/cliSwitchReason'

const t = i18n.global.t
let mounted: ReturnType<typeof mount> | null = null

const OPTIONS = {
  agents: [{ agent_key: 'claude', label: 'Claude Code' }, { agent_key: 'codex', label: 'Codex' }],
  accounts: [{ id: 'acct-work', agent_key: 'claude', name: 'Work' }],
}

function open(answer: unknown, agentKey = 'claude') {
  const sent: { type: string; payload: Record<string, unknown> }[] = []
  const send = async (type: string, payload: Record<string, unknown>) => {
    sent.push({ type, payload })
    return { ok: true, payload: type === 'pane.switch_cli_options' ? OPTIONS : answer, error: null }
  }
  mounted = mount(PaneCliSwitchDialog, {
    props: { paneId: 'p1', paneName: 'Lead', agentKey, send },
    global: { plugins: [i18n] },
  })
  return { wrapper: mounted, sent }
}

describe('PaneCliSwitchDialog', () => {
  afterEach(() => {
    mounted?.unmount()
    mounted = null
  })

  it('defaults to another CLI and sends the pane, CLI and account id', async () => {
    const { wrapper, sent } = open({ ok: true })
    await flushPromises()
    expect(wrapper.text()).toContain(t('paneCliSwitch.current', { agent: 'Claude Code' }))
    expect(wrapper.find('[data-agent="codex"]').attributes('aria-checked')).toBe('true')
    // Codex runs on its own sign-in: no account to pick.
    expect(wrapper.find('[data-testid="pane-cli-switch-account"]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-testid="pane-cli-switch-submit"]').trigger('click')
    await flushPromises()
    expect(sent[1]).toEqual({ type: 'pane.switch_cli', payload: { pane_id: 'p1', agent_key: 'codex', account_id: '' } })
    expect(wrapper.emitted('done')?.[0]).toEqual(['Codex'])
  })

  // 0.2.55 screenshot report ⑥: the pane's own CLI was listed like any other.
  it('marks the current CLI and greys it out when there is no other account to move to', async () => {
    const { wrapper } = open({ ok: true }, 'codex')
    await flushPromises()
    const chip = wrapper.find('[data-agent="codex"]')
    expect(chip.text()).toBe(t('paneCliSwitch.current-chip', { label: 'Codex' }))
    expect(chip.attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-agent="claude"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-agent="claude"]').attributes('aria-checked')).toBe('true')
  })

  it('keeps the current Claude Code pickable, marked, for a move to another account', async () => {
    const { wrapper } = open({ ok: true })
    await flushPromises()
    const chip = wrapper.find('[data-agent="claude"]')
    expect(chip.text()).toBe(t('paneCliSwitch.current-chip', { label: 'Claude Code' }))
    expect(chip.attributes('disabled')).toBeUndefined()
  })

  it('may move to another account of the same CLI, but not to nothing new', async () => {
    const { wrapper, sent } = open({ ok: true })
    await flushPromises()
    await wrapper.find('[data-agent="claude"]').trigger('click')
    expect(wrapper.find('[data-testid="pane-cli-switch-submit"]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-testid="pane-cli-switch-account"]').setValue('acct-work')
    await wrapper.find('[data-testid="pane-cli-switch-submit"]').trigger('click')
    await flushPromises()
    expect(sent[1].payload).toEqual({ pane_id: 'p1', agent_key: 'claude', account_id: 'acct-work' })
  })

  it('says the old CLI is back when the new one did not start', async () => {
    const { wrapper } = open({ ok: false, error: 'did not start', error_code: 'switch-spawn-failed', restored: true })
    await flushPromises()
    await wrapper.find('[data-testid="pane-cli-switch-submit"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="pane-cli-switch-error"]').text())
      .toBe(t('paneCliSwitch.restored', { agent: 'Claude Code', reason: t('paneCliSwitch.reason.spawn-failed') }))
    expect(wrapper.emitted('done')).toBeUndefined()
  })

  it('says why a switch was refused', async () => {
    const { wrapper } = open({ ok: false, error: 'the pane is working', error_code: 'pane-busy' })
    await flushPromises()
    await wrapper.find('[data-testid="pane-cli-switch-submit"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="pane-cli-switch-error"]').text())
      .toBe(t('paneCliSwitch.refused', { reason: t('paneCliSwitch.reason.busy') }))
    // The raw error is for MCP callers, never shown.
    expect(wrapper.text()).not.toContain('the pane is working')
  })

  it('takes focus when it opens, so Escape closes it', async () => {
    mounted = mount(PaneCliSwitchDialog, {
      props: { paneId: 'p1', paneName: 'Lead', agentKey: 'claude', send: async () => ({ ok: true, payload: OPTIONS, error: null }) },
      global: { plugins: [i18n] },
      attachTo: document.body,
    })
    await flushPromises()
    expect(document.activeElement?.classList.contains('pcs-dialog')).toBe(true)
    await mounted.find('[data-testid="pane-cli-switch"]').trigger('keydown', { key: 'Escape' })
    expect(mounted.emitted('close')).toHaveLength(1)
  })

  it('shows a CLI that is not installed greyed out and never picks it', async () => {
    const options = {
      agents: [
        { agent_key: 'claude', label: 'Claude Code', installed: true },
        { agent_key: 'aider', label: 'Aider', installed: true },
        { agent_key: 'codex', label: 'Codex', installed: false },
      ],
      accounts: [],
    }
    mounted = mount(PaneCliSwitchDialog, {
      props: { paneId: 'p1', paneName: 'Lead', agentKey: 'claude', send: async () => ({ ok: true, payload: options, error: null }) },
      global: { plugins: [i18n] },
    })
    await flushPromises()
    const codex = mounted.find('[data-agent="codex"]')
    expect(codex.attributes('disabled')).toBeDefined()
    expect(codex.text()).toBe(i18n.global.t('label.agent-not-installed', { label: 'Codex' }))
    expect(mounted.find('[data-agent="aider"]').attributes('aria-checked')).toBe('true')
  })

  it('gives a closed pane and an unknown CLI their own short reason', () => {
    expect(cliSwitchReason('pane-gone')).toBe(t('paneCliSwitch.reason.gone'))
    expect(cliSwitchReason('unknown-cli')).toBe(t('paneCliSwitch.reason.unknown-cli'))
    expect(cliSwitchReason('something-new')).toBe(t('paneCliSwitch.reason.generic'))
  })
})
