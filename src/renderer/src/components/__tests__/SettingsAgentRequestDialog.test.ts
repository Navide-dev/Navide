// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import SettingsAgentRequestDialog from '../SettingsAgentRequestDialog.vue'
import { createMockBackend } from '../../composables/__tests__/mockBackend'
import { agentSettingChangeText, formatAgentSettingValue } from '../../lib/settingsAgent'

// A tier b settings change an agent filled in (settings_set): nothing changes
// until the user confirms it here, and "Keep as is" is where focus starts.
function request(over: Record<string, unknown> = {}) {
  return {
    approval_id: 'r1',
    key: 'agentTeam.resources.autoReclaim',
    value: false,
    previous: true,
    reason: 'the user wants panes kept',
    status: 'pending',
    requester: { address: 'lead', pane_id: 'p-41' },
    setting: { key: 'agentTeam.resources.autoReclaim', title: 'x', label_key: 'settings.limits.memory-reclaim', settings_path: '' },
    ...over,
  }
}

let wrapper: VueWrapper | undefined
afterEach(() => { wrapper?.unmount(); wrapper = undefined })

async function open(mock: ReturnType<typeof createMockBackend>): Promise<VueWrapper> {
  wrapper = mount(SettingsAgentRequestDialog, {
    props: { backend: mock.backend },
    global: { plugins: [i18n] },
    attachTo: document.body,
  })
  await flushPromises()
  return wrapper
}

describe('SettingsAgentRequestDialog', () => {
  it('shows a pending request with its setting, values and reason, focused on keep', async () => {
    const mock = createMockBackend('connected')
    const w = await open(mock)
    expect(w.find('[role="alertdialog"]').exists()).toBe(false)
    mock.emit('settings.agent_request.changed', request())
    await flushPromises()
    expect(w.get('[data-testid="settings-agent-request-setting"]').text()).toBe(i18n.global.t('settings.limits.memory-reclaim'))
    expect(w.get('[data-testid="settings-agent-request-value"]').text()).toContain(i18n.global.t('settings-agent.off'))
    expect(w.get('[data-testid="settings-agent-request-reason"]').text()).toBe('the user wants panes kept')
    expect(w.text()).toContain(i18n.global.t('settings-agent.filled-by-agent'))
    expect(document.activeElement?.getAttribute('data-testid')).toBe('settings-agent-request-keep')
  })

  it.each([true, false, undefined])('says that nothing is sent yet when the backend says so: %s', async (unsent) => {
    const mock = createMockBackend('connected')
    const w = await open(mock)
    mock.emit('settings.agent_request.changed', request({ not_sent_yet: unsent }))
    await flushPromises()
    expect(w.text().includes(i18n.global.t('settings.privacy.not-sent-yet'))).toBe(unsent === true)
  })

  it('confirms or declines through the backend and then closes', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('settings.agent_request.decide', { ok: true, status: 'completed' })
    const w = await open(mock)
    mock.emit('settings.agent_request.changed', request())
    await flushPromises()
    await w.get('[data-testid="settings-agent-request-confirm"]').trigger('click')
    await flushPromises()
    expect(mock.sent.at(-1)).toMatchObject({ type: 'settings.agent_request.decide', payload: { approval_id: 'r1', approve: true } })
    expect(w.find('[role="alertdialog"]').exists()).toBe(false)

    mock.emit('settings.agent_request.changed', request({ approval_id: 'r2' }))
    await flushPromises()
    await w.get('[data-testid="settings-agent-request-keep"]').trigger('click')
    await flushPromises()
    expect(mock.sent.at(-1)).toMatchObject({ payload: { approval_id: 'r2', approve: false } })
  })

  it('drops a request settled elsewhere and picks up open ones on mount', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('settings.agent_request.list', { ok: true, requests: [request()] })
    const w = await open(mock)
    expect(w.find('[role="alertdialog"]').exists()).toBe(true)
    mock.emit('settings.agent_request.changed', request({ status: 'expired' }))
    await flushPromises()
    expect(w.find('[role="alertdialog"]').exists()).toBe(false)
  })
})

describe('settingsAgent notice text', () => {
  const t = i18n.global.t as (key: string, args?: Record<string, unknown>) => string

  it('names the pane, the setting by its Settings label and both values', () => {
    const text = agentSettingChangeText(t, {
      id: 'c1', key: 'agentTeam.resources.stuckChildTimeout', old: 20, new: 0, status: 'applied',
      actor: { address: 'ideator', pane_id: 'p-1' },
      setting: { key: '', title: '', label_key: 'settings.limits.stuck-child', settings_path: '' },
    })
    expect(text).toContain('ideator')
    expect(text).toContain(t('settings.limits.stuck-child'))
    expect(text).toContain('20')
  })

  it('says nothing for the user\'s own undo', () => {
    expect(agentSettingChangeText(t, { id: 'c2', key: 'k', old: 1, new: 2, status: 'reverted', actor: { kind: 'user' } })).toBeNull()
  })

  it('words no limit and switches', () => {
    expect(formatAgentSettingValue(t, null)).toBe(t('settings-agent.no-limit'))
    expect(formatAgentSettingValue(t, 'unlimited')).toBe(t('settings-agent.no-limit'))
    expect(formatAgentSettingValue(t, true)).toBe(t('settings-agent.on'))
  })
})
