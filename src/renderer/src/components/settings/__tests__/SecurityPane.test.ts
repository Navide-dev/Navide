// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import { createMockBackend } from '../../../composables/__tests__/mockBackend'
import SecurityPane from '../SecurityPane.vue'

let wrapper: VueWrapper | undefined
let mock: ReturnType<typeof createMockBackend>

async function render(): Promise<VueWrapper> {
  wrapper = mount(SecurityPane, { props: { backend: mock.backend }, global: { plugins: [i18n] } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  i18n.global.locale.value = 'en-US'
  mock = createMockBackend('connected')
  mock.setResponse('guard.status', {
    enabled: true,
    counts: { critical: 1, high: 2, asks: 3, denies_24h: 4 },
    hook_support: { claude: 'block', cursor: 'none' },
  })
  mock.setResponse('guard.taint.list', { panes: [{ pane_id: 'p9', sources: ['relay'], since: 1_700_000_000, detail: '' }] })
  mock.setResponse('guard.rules.list', { rules: [{ id: 7, kind: 'deny', pattern: 'terraform apply', note: 'prod' }] })
  mock.setResponse('guard.audit.list', {
    entries: [{ id: 1, ts: 1_700_000_000, pane_id: 'p9', vendor: 'claude', source: 'relay', tool: 'shell', excerpt: 'rm -rf ~', level: 'critical', action: 'deny', rule_ids: ['rm-home'], tainted: true }],
  })
})
afterEach(() => {
  wrapper?.unmount()
})

describe('SecurityPane', () => {
  it('loads everything the page shows', async () => {
    const w = await render()
    expect(mock.sent.map((s) => s.type)).toEqual(
      expect.arrayContaining(['guard.status', 'guard.taint.list', 'guard.rules.list', 'guard.audit.list'])
    )
    expect(w.find('[data-testid="guard-unavailable"]').exists()).toBe(false)
    expect(w.get('[data-testid="guard-counts"]').text()).toContain('Denied (24h) 4')
    expect(w.findAll('[data-testid="guard-rule-row"]')[0].text()).toContain('terraform apply')
    expect(w.findAll('[data-testid="guard-audit-row"]')[0].text()).toContain('rm -rf ~')
    expect(w.findAll('[data-testid="guard-taint-row"]')).toHaveLength(1)
  })

  it('shows the policy matrix with chat approvals denied for critical and high', async () => {
    const w = await render()
    const rows = w.get('[data-testid="guard-policy"]').findAll('tbody tr')
    const relay = rows.find((r) => r.text().includes('Approved in a group chat'))!
    expect(relay.findAll('td').map((c) => c.text())).toEqual(['Deny', 'Deny', 'Allow'])
    const direct = rows.find((r) => r.text().includes('Approved in a private chat'))!
    expect(direct.findAll('td').map((c) => c.text())).toEqual(['Allow + record', 'Allow + record', 'Allow'])
  })

  it('names a group-chat approval as such, and a chat taint as any chat', async () => {
    const w = await render()
    const metas = w.findAll('.gd-item-meta').map((m) => m.text())
    expect(metas.some((m) => m.startsWith('Chat app ·'))).toBe(true)
    expect(metas.some((m) => m.includes('Critical · Group chat ·'))).toBe(true)
  })

  it('labels which CLIs Guard can block', async () => {
    const w = await render()
    const row = (k: string) => w.get(`[data-testid="guard-vendor-row"][data-vendor="${k}"]`).text()
    expect(row('claude')).toContain('Can be blocked')
    expect(row('cursor')).toContain('Cannot be blocked')
  })

  it('toggles Guard, adds and removes rules, clears taint and runs a test', async () => {
    mock.setResponse('guard.test', {
      verdict: { level: 'critical', rule_ids: ['rm-home'], reasons: ['deletes home'], parseable: true },
      decision: { action: 'deny', level: 'critical', rule_ids: ['rm-home'], reason: 'needs local confirmation', tainted: false },
    })
    const w = await render()
    await w.get('[data-testid="guard-enabled-toggle"]').trigger('click')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'guard.set_enabled')?.payload).toEqual({ enabled: false })

    await w.get('input[name="pattern"]').setValue('rm -rf build')
    await w.get('[data-testid="guard-rule-add"]').trigger('submit')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'guard.rules.add')?.payload).toEqual({ kind: 'deny', pattern: 'rm -rf build', note: '', level: 'critical' })

    await w.get('[data-testid="guard-rule-remove"]').trigger('click')
    await flushPromises()
    // Removing a deny loosens Guard, so it carries a confirmation (none in a test window).
    expect(mock.sent.find((s) => s.type === 'guard.rules.remove')?.payload).toEqual({ id: 7, confirm: null })

    await w.get('[data-testid="guard-taint-clear-row"]').trigger('click')
    expect(mock.sent.find((s) => s.type === 'guard.taint.clear')?.payload).toEqual({ pane_id: 'p9' })

    await w.get('input[name="command"]').setValue('rm -rf ~')
    await w.get('select[name="source"]').setValue('relay')
    await w.get('[data-testid="guard-test-run"]').trigger('submit')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'guard.test')?.payload).toEqual({ command: 'rm -rf ~', source: 'relay', tainted: false })
    expect(w.get('[data-testid="guard-test-result"]').text()).toContain('needs local confirmation')
  })

  it('lists built-in rules by group, keeps floor rules above off, and edits levels and branches', async () => {
    const builtin = {
      rules: [
        { id: 'credential-access', group: 'critical', description: 'Credential store', example: 'cat ~/.ssh/id_rsa', default_level: 'critical', level: 'critical', floor: true },
        { id: 'git-push', group: 'high', description: 'Pushes to a remote', example: 'git push', default_level: 'high', level: 'high', floor: false },
      ],
      protected_branches: ['main', 'master'],
    }
    mock.setResponse('guard.builtin.get', builtin)
    mock.setResponse('guard.builtin.set_level', builtin)
    mock.setResponse('guard.branches.add', { ...builtin, protected_branches: ['main', 'master', 'release'] })
    const w = await render()
    const row = (id: string) => w.get(`[data-testid="guard-builtin-row"][data-rule="${id}"]`)
    expect(row('git-push').text()).toContain('Pushes to a remote')
    expect(row('credential-access').text()).toContain('Safety floor')
    expect(row('credential-access').get('option[value="normal"]').attributes('disabled')).toBeDefined()
    expect(row('git-push').get('option[value="normal"]').attributes('disabled')).toBeUndefined()

    await row('git-push').get('select').setValue('critical')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'guard.builtin.set_level')?.payload).toEqual({ id: 'git-push', level: 'critical' })

    expect(w.findAll('[data-testid="guard-branch-row"]').map((r) => r.text())).toEqual([
      expect.stringContaining('main'), expect.stringContaining('master'),
    ])
    await w.get('input[name="branch"]').setValue('release')
    await w.get('[data-testid="guard-branch-add"]').trigger('submit')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'guard.branches.add')?.payload).toEqual({ name: 'release' })
    expect(w.findAll('[data-testid="guard-branch-row"]')).toHaveLength(3)
  })

  it('shows which rules a tested command matched and how each was graded', async () => {
    mock.setResponse('guard.builtin.get', {
      rules: [{ id: 'git-push', group: 'high', description: 'Pushes to a remote', example: 'git push', default_level: 'high', level: 'critical', floor: false }],
      protected_branches: ['main'],
    })
    mock.setResponse('guard.test', {
      verdict: { level: 'high', rule_ids: ['git-push'], reasons: ['pushes to a remote'], parseable: true },
      decision: { action: 'ask', level: 'critical', rule_ids: ['git-push', 'user-deny:7'], reason: '', tainted: false },
      graded_level: 'critical',
      matched: [
        { id: 'git-push', reason: 'pushes to a remote', default_level: 'high', level: 'critical' },
        { id: 'user-deny:7', reason: 'origin', default_level: 'critical', level: 'high', user: 'user-deny' },
      ],
    })
    const w = await render()
    await w.get('input[name="command"]').setValue('git push origin')
    await w.get('[data-testid="guard-test-run"]').trigger('submit')
    await flushPromises()
    const rows = w.findAll('[data-testid="guard-test-matched-row"]')
    expect(rows[0].text()).toContain('Pushes to a remote')
    expect(rows[0].text()).toContain('High')
    expect(rows[0].text()).toContain('Critical')
    expect(rows[1].text()).toContain('Your deny pattern `origin`')
  })

  describe('the master switch and the protections under it', () => {
    let api: Record<string, ReturnType<typeof vi.fn>>
    beforeEach(() => {
      api = {
        listInstalled: vi.fn(async () => [{ id: 'acme.tool', requires: [], sensitive: [], disabled: false, networkStrict: true }]),
        listFactoryPackages: vi.fn(async () => []),
        setNetworkStrict: vi.fn(async (id: string, strict: boolean) => ({ id, networkStrict: strict })),
        setGuardMaster: vi.fn(async (on: boolean) => ({ on })),
      }
      ;(window as unknown as { agentTeam: unknown }).agentTeam = { plugins: api }
      mock.setResponse('webhook.status', { triggers: [{ id: 't1', name: 'CI', unattended: false }], unattended_supported: true })
    })
    afterEach(() => {
      delete (window as unknown as { agentTeam?: unknown }).agentTeam
    })

    it('tells the plugin Host the master switch', async () => {
      mock.setResponse('guard.status', { enabled: false, commands_enabled: true, counts: {}, hook_support: {} })
      await render()
      expect(api.setGuardMaster).toHaveBeenCalledWith(false)
    })

    it('greys out what the master covers while it is off, keeping each setting', async () => {
      mock.setResponse('guard.status', { enabled: false, commands_enabled: true, counts: {}, hook_support: {} })
      const w = await render()
      const under = w.get('[data-testid="guard-under-master"]')
      expect(under.classes()).toContain('gd-off')
      expect(under.attributes('inert')).toBeDefined()
      expect(w.get('[data-testid="guard-commands-toggle"]').attributes('aria-checked')).toBe('true')
      expect(w.get('[data-testid="guard-network-toggle"]').attributes('aria-checked')).toBe('true')
      const rules = w.get('[data-testid="guard-rules-under-master"]')
      expect(rules.classes()).toContain('gd-off')
      expect(rules.attributes('inert')).toBeDefined()
      expect(rules.find('[data-testid="guard-builtin"]').exists()).toBe(true)
      // What the master does not cover is in neither.
      for (const id of ['terminal-protection', 'guard-unattended-row', 'guard-audit-row']) {
        expect(w.get(`[data-testid="${id}"]`).element.closest('[inert], .gd-off') !== null, id).toBe(id === 'guard-unattended-row')
      }
    })

    it('puts the protections first and their rules last', async () => {
      i18n.global.locale.value = 'zh-TW'
      const w = await render()
      const labels = w.findAll('.settings-section-label').map((l) => l.text())
      const at = (text: string) => labels.findIndex((l) => l.startsWith(text))
      const order = ['AI 要動手時', '開啟別人的專案時', '資料傳出去時', 'Webhook 無人值守', 'guard.terminal.title', 'guard.test.title',
        'guard.taint.title', 'guard.audit.title', 'guard.policy.title', 'guard.vendors.title', 'guard.builtin.title', 'guard.rules.title']
        .map((k) => at(k.startsWith('guard.') ? i18n.global.t(k) : k))
      expect(order).not.toContain(-1)
      expect(order).toEqual([...order].sort((a, b) => a - b))
    })

    it('shows each switch in its group, as the backend has it', async () => {
      i18n.global.locale.value = 'zh-TW'
      mock.setResponse('guard.status', {
        enabled: true, commands_enabled: false, switches: { recheck: true, mask: false, git: false }, counts: {}, hook_support: {},
      })
      const w = await render()
      const rows = w.findAll('[data-testid="guard-switch-row"]')
      expect(rows.map((r) => r.attributes('data-switch'))).toEqual(['recheck', 'git', 'review', 'mask'])
      // review: the backend said nothing of it, which counts as on.
      expect(rows.map((r) => r.get('[data-testid="guard-switch-toggle"]').attributes('aria-checked'))).toEqual(['true', 'false', 'true', 'false'])
      expect(rows.map((r) => r.get('.gd-item-meta').text())).toEqual([
        '你交代的修改，動手前又收到別的訊息時。',
        '已關閉：查看 Git 時，可能會執行專案指定的程式。',
        '不套用專案帶來的設定，禁止規則除外。',
        '已關閉：傳到聊天軟體的文字，以及手機上的提問、回覆和確認卡，不會遮住金鑰和密碼。',
      ])
      expect(w.get('[data-testid="guard-commands-row"]').text()).toContain('已關閉：危險動作不會被擋。')
      expect(w.get('[data-testid="guard-network-row"]').text()).toContain('Navide 外掛網路：acme.tool')
    })

    it.each(['recheck', 'git', 'review', 'mask'])('switches %s alone', async (name) => {
      const w = await render()
      await w.get(`[data-switch="${name}"] [data-testid="guard-switch-toggle"]`).trigger('click')
      await flushPromises()
      expect(mock.sent.filter((m) => m.type.startsWith('guard.set_')).map((m) => [m.type, m.payload])).toEqual([
        ['guard.set_switch', { name, enabled: false }],
      ])
    })

    it('has no network row without a plugin to limit', async () => {
      api.listInstalled.mockResolvedValue([])
      const w = await render()
      expect(w.find('[data-testid="guard-network-row"]').exists()).toBe(false)
      expect(w.find('[data-switch="mask"]').exists()).toBe(true)
    })

    it('switches the command check on its own', async () => {
      mock.setResponse('guard.status', { enabled: true, commands_enabled: true, counts: {}, hook_support: {} })
      const w = await render()
      expect(w.get('[data-testid="guard-under-master"]').attributes('inert')).toBeUndefined()
      await w.get('[data-testid="guard-commands-toggle"]').trigger('click')
      await flushPromises()
      expect(mock.sent.find((m) => m.type === 'guard.set_commands_enabled')?.payload).toEqual({ enabled: false })
    })

    it('lists each plugin\'s network switch and sets it', async () => {
      const w = await render()
      const row = w.get('[data-testid="guard-network-row"][data-plugin="acme.tool"]')
      await row.get('[data-testid="guard-network-toggle"]').trigger('click')
      await flushPromises()
      expect(api.setNetworkStrict).toHaveBeenCalledWith('acme.tool', false)
    })

    it('turns a trigger unattended only once the disclosure is ticked', async () => {
      const w = await render()
      await w.get('[data-testid="guard-unattended-row"][data-trigger="t1"] [data-testid="guard-unattended-toggle"]').trigger('click')
      await flushPromises()
      expect(mock.sent.some((m) => m.type === 'webhook.trigger.set_unattended')).toBe(false)
      expect(w.get('[data-testid="guard-unattended-confirm"]').attributes('disabled')).toBeDefined()
      await w.get('[data-testid="guard-unattended-tick"]').setValue(true)
      await w.get('[data-testid="guard-unattended-confirm"]').trigger('click')
      await flushPromises()
      expect(mock.sent.find((m) => m.type === 'webhook.trigger.set_unattended')?.payload).toEqual({ id: 't1', unattended: true })
    })

    describe('unattended while the master is off', () => {
      const row = (w: VueWrapper, id: string) => w.get(`[data-testid="guard-unattended-row"][data-trigger="${id}"]`)
      const press = async (w: VueWrapper, id: string) => {
        await row(w, id).get('[data-testid="guard-unattended-toggle"]').trigger('click')
        await flushPromises()
      }
      const set = () => mock.sent.filter((m) => m.type === 'webhook.trigger.set_unattended').map((m) => m.payload)
      const triggers = (on: boolean) => mock.setResponse('webhook.status', {
        triggers: [{ id: 't1', name: 'CI', unattended: false }, { id: 't2', name: 'Daily', unattended: on }], unattended_supported: true,
      })
      // A change is read back only once the backend has answered it.
      beforeEach(() => mock.setResponse('guard.set_enabled', { ok: true }))
      const master = (on: boolean) => mock.setResponse('guard.status', { enabled: on, commands_enabled: true, counts: {}, hook_support: {} })

      it('can be turned off, and not on', async () => {
        master(false)
        triggers(true)
        const w = await render()
        expect(row(w, 't2').attributes('inert')).toBeUndefined()
        expect(row(w, 't2').classes()).not.toContain('gd-off')
        expect(row(w, 't1').attributes('inert')).toBeDefined()
        expect(row(w, 't1').classes()).toContain('gd-off')
        await press(w, 't1')
        expect(w.find('[data-testid="guard-unattended-disclose"]').exists()).toBe(false)
        expect(set()).toEqual([])
        triggers(false)
        await press(w, 't2')
        expect(set()).toEqual([{ id: 't2', unattended: false }])
        expect(row(w, 't2').attributes('inert')).toBeDefined()
        await press(w, 't2')
        expect(w.find('[data-testid="guard-unattended-disclose"]').exists()).toBe(false)
        expect(set()).toHaveLength(1)
      })

      it('can be turned on again once Guard is on, asking first', async () => {
        master(false)
        triggers(false)
        const w = await render()
        master(true)
        await w.get('[data-testid="guard-enabled-toggle"]').trigger('click')
        await flushPromises()
        expect(row(w, 't2').attributes('inert')).toBeUndefined()
        await press(w, 't2')
        expect(w.find('[data-testid="guard-unattended-disclose"]').exists()).toBe(true)
        expect(set()).toEqual([])
      })

      it('closes the question when the master goes off', async () => {
        master(true)
        triggers(false)
        const w = await render()
        await press(w, 't1')
        expect(w.find('[data-testid="guard-unattended-disclose"]').exists()).toBe(true)
        master(false)
        await w.get('[data-testid="guard-enabled-toggle"]').trigger('click')
        await flushPromises()
        expect(w.find('[data-testid="guard-unattended-disclose"]').exists()).toBe(false)
        expect(row(w, 't1').get('[data-testid="guard-unattended-toggle"]').attributes('aria-checked')).toBe('false')
      })

      it.each([
        [true, false, true, '「檢查危險指令」關閉中：這項工作沒有任何檢查。'],
        [true, true, true, '執行時不會停下來等你確認。'],
        [false, false, true, '執行時不會停下來等你確認。'],
        [true, true, false, null],
        [true, false, false, null],
        [false, true, false, null],
      ])('Guard %s, command check %s, unattended %s: says %s', async (on, commands, unattended, says) => {
        i18n.global.locale.value = 'zh-TW'
        mock.setResponse('guard.status', { enabled: on, commands_enabled: commands, counts: {}, hook_support: {} })
        triggers(unattended)
        const w = await render()
        const meta = row(w, 't2').find('.gd-item-meta')
        expect(meta.exists() ? meta.text() : null).toBe(says)
      })

      it('says when the platform has none, and lets nothing be switched', async () => {
        mock.setResponse('webhook.status', { triggers: [{ id: 't1', name: 'CI', unattended: false }], unattended_supported: false })
        const w = await render()
        expect(w.text()).toContain('Not available on Windows yet.')
        expect(row(w, 't1').get('[data-testid="guard-unattended-toggle"]').attributes('disabled')).toBeDefined()
      })
    })
  })

  it('explains itself when the backend has no Guard yet', async () => {
    mock.setResponse('guard.status', null, { ok: false, error: { code: 'unknown_type', message: 'unknown type' } })
    const w = await render()
    expect(w.find('[data-testid="guard-unavailable"]').exists()).toBe(true)
    expect(w.get('[data-testid="guard-enabled-toggle"]').attributes('disabled')).toBeDefined()
  })
})
