// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import { createMockBackend } from '../../composables/__tests__/mockBackend'
import ChannelsPane from '../settings/ChannelsPane.vue'

const mac = vi.hoisted(() => ({ value: true }))
vi.mock('@navide/plugin-ui/shared', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@navide/plugin-ui/shared')>()),
  isMacPlatform: () => mac.value,
}))

let wrapper: VueWrapper | undefined
let mock: ReturnType<typeof createMockBackend>
// The clipboard quick add may read, and what the link guide copies.
const clip = { text: '', written: [] as string[], reads: 0 }
const openExternal = vi.fn(async (_url: string) => ({ ok: true }))

function seed(): void {
  mock.setResponse('channels.list', {
    ok: true,
    enabled: true,
    platforms: [
      {
        platform: 'telegram',
        configured: true,
        enabled: true,
        status: { lifecycle: 'blocked', connected: false, identity: '@navide_bot', last_error: 'token rejected' },
        config: { permission_relay: false },
        capabilities: null,
      },
    ],
  })
  mock.setResponse('channels.bindings', { ok: true, bindings: [] })
  mock.setResponse('channels.overview', { ok: true, bots: [] })
  mock.setResponse('channels.pairing.list', {
    ok: true,
    requests: [{ platform: 'telegram', code: 'K7Q2M9XA', sender_id: '42', sender_name: 'neil', created_at: 1 }],
  })
  mock.setResponse('channels.allow.list', {
    ok: true,
    entries: [{ platform: 'telegram', sender_id: '7', sender_name: 'amy', added_at: 1 }],
  })
}

/** `channels.overview` for one bot knowing `chats` (no panes bound unless given). */
function ov(chats: Record<string, unknown>[], account = 'default', platform = 'telegram') {
  return { ok: true, bots: chats.length ? [{ platform, account, orphans: [], chats: chats.map((c) => ({ bindings: [], ...c })) }] : [] }
}

async function render(): Promise<VueWrapper> {
  wrapper = mount(ChannelsPane, { props: { backend: mock.backend }, global: { plugins: [i18n] } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  i18n.global.locale.value = 'en-US'
  mac.value = true
  mock = createMockBackend('connected')
  seed()
  clip.text = ''
  clip.written = []
  clip.reads = 0
  Object.defineProperty(navigator, 'clipboard', {
    value: {
      readText: async () => {
        clip.reads += 1
        return clip.text
      },
      writeText: async (text: string) => {
        clip.written.push(text)
      },
    },
    configurable: true,
  })
  openExternal.mockClear()
  ;(window as unknown as { agentTeam?: unknown }).agentTeam = { openExternal }
})
afterEach(() => {
  wrapper?.unmount()
  delete (window as unknown as { agentTeam?: unknown }).agentTeam
})

describe('ChannelsPane', () => {
  it('renders every platform in order, with iMessage only on macOS', async () => {
    const w = await render()
    expect(w.findAll('[data-platform]').map((c) => c.attributes('data-platform'))).toEqual([
      'telegram', 'discord', 'slack', 'feishu', 'dingtalk', 'matrix', 'mattermost', 'imessage',
    ])
    w.unmount()
    mac.value = false
    mock = createMockBackend('connected')
    seed()
    const w2 = await render()
    expect(w2.find('[data-platform="imessage"]').exists()).toBe(false)
  })

  it('shows a status pill and the last error on the collapsed card, no global banner', async () => {
    const w = await render()
    const tg = w.get('[data-platform="telegram"]')
    expect(tg.get('[data-testid="channel-status"]').text()).toContain('Blocked')
    expect(tg.get('[data-testid="channel-status"]').classes()).toContain('bad')
    expect(tg.get('[data-testid="channel-last-error"]').text()).toBe('token rejected')
    const slack = w.get('[data-platform="slack"]')
    expect(slack.get('[data-testid="channel-status"]').text()).toBe('Not set up')
    expect(slack.text()).not.toContain('App-level token + Bot token')
    expect(w.text()).not.toContain('Claude Code --channels')
  })

  it('shows the connected bot identity in the pill', async () => {
    mock.setResponse('channels.list', {
      ok: true,
      enabled: true,
      platforms: [{
        platform: 'telegram', configured: true, enabled: true,
        status: { lifecycle: 'ready', connected: true, identity: '@navide_bot', last_error: '' },
        config: {}, capabilities: null,
      }],
    })
    const w = await render()
    const pill = w.get('[data-platform="telegram"] [data-testid="channel-status"]')
    expect(pill.text()).toBe('Connected @navide_bot')
    expect(pill.classes()).toContain('ok')
    expect(w.find('[data-platform="telegram"] [data-testid="channel-last-error"]').exists()).toBe(false)
  })

  it('shows when a blocked bot checks its token next, and when it came back', async () => {
    const at = (ts: number): string => new Date(ts * 1000).toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' })
    const next = 1_800_000_000
    const tgRow = (status: Record<string, unknown>) => ({
      ok: true,
      enabled: true,
      platforms: [{ platform: 'telegram', configured: true, enabled: true, status, config: {}, capabilities: null }],
    })
    mock.setResponse('channels.list', tgRow({
      lifecycle: 'blocked', connected: false, identity: '', last_error: 'Telegram rejected the bot token (401: Unauthorized)',
      blocked_at: next - 600, next_auth_check_at: next, recovered_at: null,
    }))
    const w = await render()
    expect(w.get('[data-platform="telegram"] [data-testid="channel-auth-check"]').text())
      .toBe(`Token rejected — checking again automatically at ${at(next)}`)
    w.unmount()
    mock = createMockBackend('connected')
    seed()
    mock.setResponse('channels.list', tgRow({
      lifecycle: 'ready', connected: true, identity: '@navide_bot', last_error: '',
      blocked_at: null, next_auth_check_at: null, recovered_at: next,
    }))
    const w2 = await render()
    expect(w2.get('[data-platform="telegram"] [data-testid="channel-auth-check"]').text())
      .toBe(`Reconnected automatically at ${at(next)}`)
  })

  it('the connect form reveals what the platform needs, its hint and the single-receiver note', async () => {
    const w = await render()
    const slack = w.get('[data-platform="slack"]')
    expect(slack.find('[data-testid="channel-needs"]').exists()).toBe(false)
    await slack.get('[data-testid="channel-manage"]').trigger('click')
    expect(slack.get('[data-testid="channel-needs"]').text()).toContain('App-level token + Bot token')
    expect(slack.get('[data-testid="channel-hint"]').text()).toContain('xapp-')
    expect(slack.get('[data-testid="channel-single-receiver"]').text()).toContain('Claude Code --channels')
    const mx = w.get('[data-platform="matrix"]')
    await mx.get('[data-testid="channel-manage"]').trigger('click')
    expect(mx.find('[data-testid="channel-single-receiver"]').exists()).toBe(false)
  })

  it('sorts configured platforms first', async () => {
    mock.setResponse('channels.list', {
      ok: true,
      enabled: true,
      platforms: [{
        platform: 'matrix', configured: true, enabled: false,
        status: { lifecycle: 'stopped', connected: false, identity: '', last_error: '' },
        config: {}, capabilities: null,
      }],
    })
    const w = await render()
    expect(w.findAll('[data-platform]').map((c) => c.attributes('data-platform')).slice(0, 2)).toEqual(['matrix', 'telegram'])
    expect(w.get('[data-platform="matrix"] [data-testid="channel-status"]').text()).toBe('Off')
  })

  it('badges a platform with pending pairing requests', async () => {
    const w = await render()
    expect(w.get('[data-platform="telegram"] [data-testid="channel-pending"]').text()).toBe('1 pending')
    expect(w.find('[data-platform="slack"] [data-testid="channel-pending"]').exists()).toBe(false)
  })

  it('hides an empty pending block on a bot but always shows its people, saying when no one is allowed', async () => {
    mock.setResponse('channels.pairing.list', { ok: true, requests: [] })
    mock.setResponse('channels.allow.list', { ok: true, entries: [] })
    const w = await render()
    expect(w.find('[data-testid="channel-bot-pending"]').exists()).toBe(false)
    expect(w.get('[data-testid="channel-bot-people"]').text()).toContain('People who can talk')
    expect(w.get('[data-testid="allow-empty"]').text()).toBe('No one is allowed yet.')
    expect(w.find('[data-testid="allow-row"]').exists()).toBe(false)
    expect(w.find('[data-testid="channel-pending"]').exists()).toBe(false)
  })

  it('says how and when each allowed sender was added, with a dash for older rows', async () => {
    mock.setResponse('channels.allow.list', {
      ok: true,
      entries: [
        { platform: 'telegram', sender_id: '7', sender_name: 'amy', added_at: 1_700_000_000, source: 'pairing', shared: false },
        { platform: 'telegram', sender_id: '8', sender_name: 'bob', added_at: 1_700_000_100, source: 'invite', shared: false },
        { platform: 'telegram', sender_id: '9', sender_name: 'cy', added_at: 0, source: null, shared: false },
      ],
    })
    const w = await render()
    const sources = w.findAll('[data-testid="allow-source"]').map((e) => e.text())
    const added = w.findAll('[data-testid="allow-added"]').map((e) => e.text())
    expect(sources).toEqual(['Pairing code', 'Link code', '—'])
    expect(added).toEqual([new Date(1_700_000_000_000).toLocaleString(), new Date(1_700_000_100_000).toLocaleString(), '—'])
    expect(w.find('[data-testid="allow-shared"]').exists()).toBe(false)
  })

  it('flags a shared Telegram id on the allowlist and offers the usual remove', async () => {
    mock.setResponse('channels.allow.list', {
      ok: true,
      entries: [{ platform: 'telegram', sender_id: '1087968824', sender_name: 'GroupAnonymousBot', added_at: 1, shared: true }],
    })
    const w = await render()
    const row = w.get('[data-testid="allow-row"]')
    expect(row.get('[data-testid="allow-shared"]').text()).toBe('Shared ID')
    expect(row.get('[data-testid="allow-shared-hint"]').text()).toContain('always refused')
    await row.get('[data-testid="allow-remove"]').trigger('click')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'channels.allow.remove')?.payload).toEqual({ platform: 'telegram', sender_id: '1087968824' })
  })

  it('labels a pending request made by a link code apart from a pairing code', async () => {
    mock.setResponse('channels.pairing.list', {
      ok: true,
      requests: [
        { platform: 'telegram', code: 'K7Q2M9XA', sender_id: '42', sender_name: 'neil', created_at: 1, source: 'invite' },
        { platform: 'telegram', code: 'Q2M9XAK7', sender_id: '43', sender_name: 'ann', created_at: 1, source: 'pairing' },
        { platform: 'telegram', code: 'M9XAK7Q2', sender_id: '44', sender_name: 'old', created_at: 1 },
      ],
    })
    const w = await render()
    expect(w.findAll('[data-testid="pairing-source"]').map((e) => e.text())).toEqual(['Link code', 'Pairing code', 'Pairing code'])
  })

  it('never shows a stored secret — only a masked placeholder — and omits an unchanged secret on save', async () => {
    const w = await render()
    const tg = w.get('[data-platform="telegram"]')
    await tg.get('[data-testid="channel-manage"]').trigger('click')
    const input = tg.get('input[name="token"]')
    expect(input.attributes('type')).toBe('password')
    expect((input.element as HTMLInputElement).value).toBe('')
    expect(input.attributes('placeholder')).toContain('••••')
    await tg.get('form').trigger('submit')
    await flushPromises()
    const sent = mock.sent.find((s) => s.type === 'channels.configure')
    expect(sent?.payload).toEqual({ platform: 'telegram', config: {} })
  })

  it('requires the secret for a new platform and sends it once, through quick add', async () => {
    mock.setResponse('channels.quick_add', { ok: true, account: 'default', name: '', identity: '', link: null })
    const w = await render()
    const card = w.get('[data-platform="feishu"]')
    await card.get('[data-testid="channel-manage"]').trigger('click')
    expect(card.get('[data-testid="channel-hint"]').text()).toContain('@mention')
    await card.get('form').trigger('submit')
    await flushPromises()
    expect(mock.sent.some((s) => s.type === 'channels.quick_add' || s.type === 'channels.configure')).toBe(false)
    expect(card.text()).toContain('Fill in')
    await card.get('input[name="app_id"]').setValue('cli_x')
    await card.get('input[name="app_secret"]').setValue('s3cret')
    await card.get('form').trigger('submit')
    await flushPromises()
    // Feishu's link guide has no link to open: no invite is asked for, the guide shows once connected.
    expect(mock.sent.find((s) => s.type === 'channels.quick_add')?.payload).toEqual({
      platform: 'feishu',
      config: { domain: 'feishu' },
      secret: { app_id: 'cli_x', app_secret: 's3cret' },
    })
    expect(mock.sent.some((s) => s.type === 'channels.configure')).toBe(false)
    expect(card.find('form').exists()).toBe(false)
    expect(card.find('[data-testid="channel-quick-steps"]').exists()).toBe(false)
  })

  it('sends an empty secret for iMessage, which has no token', async () => {
    const w = await render()
    const card = w.get('[data-platform="imessage"]')
    await card.get('[data-testid="channel-manage"]').trigger('click')
    await card.get('form').trigger('submit')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'channels.configure')?.payload).toEqual({
      platform: 'imessage',
      config: {},
      secret: {},
    })
  })

  it('approves and rejects pairing requests and removes allowlist entries', async () => {
    const w = await render()
    await w.get('[data-testid="pairing-approve"]').trigger('click')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'channels.pairing.approve')?.payload).toEqual({ platform: 'telegram', code: 'K7Q2M9XA' })
    await w.get('[data-testid="pairing-reject"]').trigger('click')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'channels.pairing.reject')?.payload).toEqual({ platform: 'telegram', code: 'K7Q2M9XA' })
    await w.get('[data-testid="allow-remove"]').trigger('click')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'channels.allow.remove')?.payload).toEqual({ platform: 'telegram', sender_id: '7' })
  })

  it('names no bot on pairing requests or allowed senders under their own bot', async () => {
    const w = await render()
    expect(w.find('[data-testid="pairing-bot"]').exists()).toBe(false)
    expect(w.find('[data-testid="allow-bot"]').exists()).toBe(false)
    expect(w.get('[data-testid="allow-row"]').text()).toContain('7 · —')
  })

  it('the kill switch turns every channel off', async () => {
    const w = await render()
    await w.get('[data-testid="channels-global-toggle"]').trigger('click')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'channels.set_global_enabled')?.payload).toEqual({ enabled: false })
  })

  it('has no permission-relay switch: the relay is always on', async () => {
    const w = await render()
    const tg = w.get('[data-platform="telegram"]')
    await tg.get('[data-testid="channel-manage"]').trigger('click')
    expect(tg.find('[data-testid="channel-relay"]').exists()).toBe(false)
  })

  describe('several bots on one platform', () => {
    const ready = { lifecycle: 'ready', connected: true, identity: '' }

    function seedTwoBots(): void {
      mock.setResponse('channels.list', {
        ok: true,
        enabled: true,
        platforms: [{
          platform: 'telegram', configured: true, enabled: true, status: { ...ready, identity: '@main_bot' }, config: {}, capabilities: null,
          accounts: [
            { account: 'default', name: '', configured: true, enabled: true, status: { ...ready, identity: '@main_bot' }, config: {}, capabilities: null },
            { account: 'bot-b1', name: 'Ops', configured: true, enabled: false, status: { ...ready, lifecycle: 'stopped', connected: false }, config: { name: 'Ops' }, capabilities: null },
          ],
        }],
      })
      mock.setResponse('channels.bindings', {
        ok: true,
        bindings: [
          { pane_id: 'p1', platform: 'telegram', account: 'bot-b1', chat_id: '-1', thread_id: '', title: 'a' },
          { pane_id: 'p2', platform: 'telegram', account: 'bot-b1', chat_id: '-2', thread_id: '', title: 'b' },
          { pane_id: 'p3', platform: 'telegram', account: 'default', chat_id: '-3', thread_id: '', title: 'c' },
        ],
      })
      mock.setResponse('channels.overview', ov([]))
    }

    const bot = (w: VueWrapper, account: string) => w.get(`[data-platform="telegram"] [data-account="${account}"]`)

    it('lists every bot under its platform with its own status and switch', async () => {
      seedTwoBots()
      const w = await render()
      expect(w.findAll('[data-platform="telegram"] [data-testid="channel-bot"]').map((b) => b.attributes('data-account')))
        .toEqual(['default', 'bot-b1'])
      expect(bot(w, 'default').get('[data-testid="channel-bot-name"]').text()).toBe('Main bot')
      expect(bot(w, 'default').get('[data-testid="channel-status"]').text()).toBe('Connected @main_bot')
      expect(bot(w, 'bot-b1').get('[data-testid="channel-bot-name"]').text()).toBe('Ops')
      expect(bot(w, 'bot-b1').get('[data-testid="channel-status"]').text()).toBe('Off')
      await bot(w, 'bot-b1').get('button[role="switch"]').trigger('click')
      await flushPromises()
      expect(mock.sent.find((s) => s.type === 'channels.set_enabled')?.payload).toEqual({
        platform: 'telegram', account: 'bot-b1', enabled: true,
      })
    })

    it("names an unnamed bot by the platform's display name, as every channel label does", async () => {
      seedTwoBots()
      mock.setResponse('channels.list', {
        ok: true,
        enabled: true,
        platforms: [{
          platform: 'telegram', configured: true, enabled: true, status: { ...ready, identity: '@main_bot' }, config: {}, capabilities: null,
          accounts: [
            { account: 'default', name: '', configured: true, enabled: true, status: { ...ready, identity: '@main_bot', display_name: 'Neil M4' }, config: {}, capabilities: null },
          ],
        }],
      })
      const w = await render()
      expect(bot(w, 'default').get('[data-testid="channel-bot-name"]').text()).toBe('Neil M4')
      expect(bot(w, 'default').get('[data-testid="channel-status"]').text()).toBe('Connected @main_bot')
    })

    it('adds a bot with its own id, name (under Advanced) and token', async () => {
      seedTwoBots()
      mock.setResponse('channels.quick_add', { ok: false, error: 'nope', reason: 'invalid' })
      const w = await render()
      await w.get('[data-platform="telegram"] [data-testid="channel-add-bot"]').trigger('click')
      const added = w.findAll('[data-platform="telegram"] [data-testid="channel-bot"]')[2]
      expect(added.attributes('data-account')).toMatch(/^bot-[0-9a-f]{6}$/)
      await added.get('form').trigger('submit')
      await flushPromises()
      expect(mock.sent.some((s) => s.type === 'channels.quick_add')).toBe(false)
      expect(added.text()).toContain('Fill in')
      expect(added.get('[data-testid="channel-advanced"]').find('input[name="name"]').exists()).toBe(true)
      await added.get('input[name="name"]').setValue('  Night shift ')
      await added.get('input[name="token"]').setValue('123:abc')
      await added.get('form').trigger('submit')
      await flushPromises()
      expect(mock.sent.find((s) => s.type === 'channels.quick_add')?.payload).toEqual({
        platform: 'telegram', account: added.attributes('data-account'),
        config: { name: 'Night shift' }, secret: { token: '123:abc' }, link_target: 'direct',
      })
      expect(mock.sent.some((s) => s.type === 'channels.configure')).toBe(false)
    })

    it('renames a bot without touching its credential', async () => {
      seedTwoBots()
      const w = await render()
      await bot(w, 'bot-b1').get('[data-testid="channel-rename"]').trigger('click')
      await bot(w, 'bot-b1').get('input[name="bot-name"]').setValue('Night shift')
      await bot(w, 'bot-b1').get('.ch-rename').trigger('submit')
      await flushPromises()
      expect(mock.sent.find((s) => s.type === 'channels.rename_account')?.payload).toEqual({
        platform: 'telegram', account: 'bot-b1', name: 'Night shift',
      })
      expect(mock.sent.some((s) => s.type === 'channels.configure')).toBe(false)
    })

    it('holds a plugin bot whose plugin now sends its token to other hosts until the user allows them', async () => {
      const platform = 'ext.acme.chat.probe'
      const plugin = {
        plugin_id: 'acme.chat', plugin_version: '1.1.0', adapter_id: 'probe', display_name: 'Probe Chat',
        fields: [{ key: 'token', label: 'Bot token', secret: true }], hosts: ['chat.example.com', 'new.example.net'],
      }
      const held = {
        account: 'default', name: '', configured: true, enabled: true, config: {}, capabilities: null,
        status: { ...ready, lifecycle: 'stopped', connected: false }, plugin_hosts_pending: ['chat.example.com', 'new.example.net'],
      }
      mock.setResponse('channels.list', {
        ok: true,
        enabled: true,
        platforms: [{ platform, configured: true, enabled: true, status: held.status, config: {}, capabilities: null, accounts: [held], plugin }],
      })
      mock.setResponse('channels.overview', ov([]))
      const w = await render()
      const pending = w.get(`[data-platform="${platform}"] [data-testid="channel-plugin-hosts-pending"]`)
      expect(pending.text()).toContain('chat.example.com, new.example.net')
      await pending.get('[data-testid="channel-plugin-hosts-confirm"]').trigger('click')
      await flushPromises()
      expect(mock.sent.find((s) => s.type === 'channels.confirm_plugin_hosts')?.payload).toEqual({ platform, account: 'default' })
    })

    it('names the group chats removing a bot disconnects, alone or beside its panes', async () => {
      seedTwoBots()
      const group = (id: string, acct: string) => ({
        pane_id: `groupchat:${id}`, group_chat_id: id, platform: 'telegram', account: acct, chat_id: `-${id}`, thread_id: '', title: id, verbosity: 'standard',
      })
      mock.setResponse('channels.bindings', {
        ok: true,
        bindings: [{ pane_id: 'p1', platform: 'telegram', account: 'bot-b1', chat_id: '-1', thread_id: '', title: 'a' }],
        group_chat_bindings: [group('g1', 'bot-b1'), group('g2', 'default')],
      })
      const w = await render()
      await bot(w, 'bot-b1').get('[data-testid="channel-manage"]').trigger('click')
      await bot(w, 'bot-b1').get('[data-testid="channel-remove"]').trigger('click')
      expect(bot(w, 'bot-b1').get('[data-testid="channel-remove-ask"]').text()).toContain('(panes: 1, group chats: 1)')
      await bot(w, 'default').get('[data-testid="channel-manage"]').trigger('click')
      await bot(w, 'default').get('[data-testid="channel-remove"]').trigger('click')
      expect(bot(w, 'default').get('[data-testid="channel-remove-ask"]').text()).toContain('1 group chat connected through it')
    })

    it('removes one bot only after confirming, naming how many panes it disconnects', async () => {
      seedTwoBots()
      const w = await render()
      await bot(w, 'bot-b1').get('[data-testid="channel-manage"]').trigger('click')
      await bot(w, 'bot-b1').get('[data-testid="channel-remove"]').trigger('click')
      expect(mock.sent.some((s) => s.type === 'channels.remove')).toBe(false)
      expect(bot(w, 'bot-b1').get('[data-testid="channel-remove-ask"]').text()).toContain('2 panes')
      await bot(w, 'bot-b1').get('[data-testid="channel-remove-confirm"]').trigger('click')
      await flushPromises()
      expect(mock.sent.find((s) => s.type === 'channels.remove')?.payload).toEqual({ platform: 'telegram', account: 'bot-b1' })
    })

    it('lists each pairing request and allowed sender under its bot, and removes per bot', async () => {
      seedTwoBots()
      mock.setResponse('channels.pairing.list', {
        ok: true,
        requests: [{ platform: 'telegram', account: 'bot-b1', code: 'K7Q2M9XA', sender_id: '42', sender_name: 'neil', created_at: 1 }],
      })
      mock.setResponse('channels.allow.list', {
        ok: true,
        entries: [
          { platform: 'telegram', account: 'default', sender_id: '7', sender_name: 'amy', added_at: 1 },
          { platform: 'telegram', account: 'bot-b1', sender_id: '8', sender_name: 'bob', added_at: 2 },
        ],
      })
      const w = await render()
      expect(bot(w, 'bot-b1').get('[data-testid="pairing-row"]').text()).toContain('neil')
      expect(bot(w, 'default').get('[data-testid="allow-row"]').text()).toContain('amy')
      await bot(w, 'bot-b1').get('[data-testid="allow-remove"]').trigger('click')
      await flushPromises()
      expect(mock.sent.find((s) => s.type === 'channels.allow.remove')?.payload).toEqual({
        platform: 'telegram', sender_id: '8', account: 'bot-b1',
      })
    })

    it('removing the only bot removes the platform, as before', async () => {
      const w = await render()
      const tg = w.get('[data-platform="telegram"]')
      await tg.get('[data-testid="channel-manage"]').trigger('click')
      await tg.get('[data-testid="channel-remove"]').trigger('click')
      await tg.get('[data-testid="channel-remove-confirm"]').trigger('click')
      await flushPromises()
      expect(mock.sent.find((s) => s.type === 'channels.remove')?.payload).toEqual({ platform: 'telegram' })
    })
  })

  describe('linking guide on a connected card', () => {
    function seedConnected(locations: Record<string, unknown>[]): void {
      mock.setResponse('channels.list', {
        ok: true,
        enabled: true,
        platforms: [{
          platform: 'telegram', configured: true, enabled: true,
          status: { lifecycle: 'ready', connected: true, identity: '@navide_bot' }, config: {}, capabilities: null,
        }],
      })
      mock.setResponse('channels.pairing.list', { ok: true, requests: [] })
      mock.setResponse('channels.overview', ov(locations))
    }

    it('shows the next step while the bot knows no chat', async () => {
      seedConnected([])
      const w = await render()
      const tg = w.get('[data-platform="telegram"]')
      expect(tg.get('[data-testid="channel-next-step"]').text()).toBe('Next: link your chat account')
      expect(tg.findAll('[data-testid="channel-link-action"]').map((a) => a.text())).toEqual(['Open in Telegram (DM)', 'Add to a Group'])
      // Platforms that are not connected get no guide.
      expect(w.get('[data-platform="slack"]').find('[data-testid="channel-link-block"]').exists()).toBe(false)
    })

    it('shows why the chats could not be loaded, and retries', async () => {
      seedConnected([])
      mock.setResponse('channels.overview', { ok: false, error: 'adapter exploded' })
      const w = await render()
      const tg = w.get('[data-platform="telegram"]')
      expect(tg.get('[data-testid="channel-link-block"] [role="alert"]').text()).toContain('adapter exploded')
      mock.setResponse('channels.overview', ov([]))
      await tg.get('[data-testid="channel-link-retry"]').trigger('click')
      await flushPromises()
      expect(tg.find('[role="alert"]').exists()).toBe(false)
      expect(tg.get('[data-testid="channel-next-step"]').text()).toBe('Next: link your chat account')
    })

    it('collapses to a summary once a chat is linked, with a button to link another', async () => {
      seedConnected([])
      const w = await render()
      mock.setResponse('channels.overview', ov([{ chat_id: '42', title: 'neil', kind: 'private', supports_topics: false }]))
      mock.emit('channels.linked', { platform: 'telegram', chat_id: '42', title: 'neil', kind: 'direct' })
      await flushPromises()
      const tg = w.get('[data-platform="telegram"]')
      expect(tg.find('[data-testid="channel-next-step"]').exists()).toBe(false)
      expect(tg.get('[data-testid="channel-chat-title"]').text()).toBe('neil')
      expect(tg.find('[data-testid="channel-chat-unbound"]').exists()).toBe(true)
      expect(tg.find('[data-testid="channel-link-guide"]').exists()).toBe(false)
      mock.setResponse('channels.link.create', { ok: true, code: 'ABCD2345', target: 'group', expires_at: Date.now() / 1000 + 600, url: null })
      await tg.get('[data-testid="channel-link-account"]').trigger('click')
      await tg.findAll('[data-testid="channel-link-action"]')[1].trigger('click')
      await flushPromises()
      expect(mock.sent.find((m) => m.type === 'channels.link.create')?.payload).toEqual({ platform: 'telegram', target: 'group' })
      expect(tg.get('[data-testid="channel-link-code"]').text()).toBe('/start ABCD2345')
    })
  })

  describe('quick add', () => {
    // Made up, and assembled at runtime so secret scanners do not flag it.
    const TG_TOKEN = ['123456789', ['AAHk3x', 'ZyQwErTyUiOpAsDfGhJkLzXcVbNm'].join('-')].join(':')
    const expires = () => Date.now() / 1000 + 600

    /** Telegram (or `platform`) not set up yet, with nothing else configured. */
    function seedEmpty(): void {
      mock.setResponse('channels.list', { ok: true, enabled: true, platforms: [] })
      mock.setResponse('channels.pairing.list', { ok: true, requests: [] })
      mock.setResponse('channels.allow.list', { ok: true, entries: [] })
    }

    /** After the quick add: the backend lists the bot connected, knowing no chat yet. */
    function seedAdded(platform: string, identity: string): void {
      mock.setResponse('channels.list', {
        ok: true,
        enabled: true,
        platforms: [{
          platform, configured: true, enabled: true,
          status: { lifecycle: 'ready', connected: true, identity }, config: { name: identity }, capabilities: null,
          accounts: [{
            account: 'default', name: identity, configured: true, enabled: true,
            status: { lifecycle: 'ready', connected: true, identity }, config: { name: identity }, capabilities: null,
          }],
        }],
      })
      mock.setResponse('channels.overview', ov([]))
    }

    /** Hold `channels.quick_add` until the returned release() is called. */
    function holdQuickAdd(): () => void {
      const send = mock.backend.send
      let release!: () => void
      const gate = new Promise<void>((r) => { release = r })
      ;(mock.backend as { send: typeof send }).send = (async (type: string, payload?: Record<string, unknown>, timeoutMs?: number) => {
        if (type === 'channels.quick_add') await gate
        return send(type, payload, timeoutMs)
      }) as typeof send
      return release
    }

    const steps = (card: ReturnType<VueWrapper['get']>) => card.get('[data-testid="channel-quick-steps"]')

    it('Telegram: verifies, opens the deep link, waits for Start, then shows done', async () => {
      seedEmpty()
      clip.text = `  ${TG_TOKEN}\n`
      const w = await render()
      expect(clip.reads).toBe(0) // never read until a button is pressed
      const tg = w.get('[data-platform="telegram"]')
      await tg.get('[data-testid="channel-manage"]').trigger('click')
      await flushPromises()
      expect(clip.reads).toBe(1)
      expect((tg.get('input[name="token"]').element as HTMLInputElement).value).toBe(TG_TOKEN)
      expect(tg.find('[data-testid="channel-save"]').exists()).toBe(false)
      expect(tg.get('[data-testid="channel-quick-add"]').text()).toBe('Quick Add')

      const release = holdQuickAdd()
      mock.setResponse('channels.quick_add', {
        ok: true, platform: 'telegram', account: 'default', name: '@quick_bot', identity: '@quick_bot',
        link: { platform: 'telegram', code: 'QK7M2XAB', target: 'direct', expires_at: expires(), url: 'https://t.me/quick_bot?start=QK7M2XAB' },
      })
      await tg.get('form').trigger('submit')
      await flushPromises()
      expect(tg.get('[data-testid="channel-quick-add"]').text()).toBe('Verifying…')
      expect(steps(tg).attributes('data-step')).toBe('verifying')
      expect(steps(tg).get('li.current').text()).toBe('Verifying')

      seedAdded('telegram', '@quick_bot')
      release()
      await flushPromises()
      const sent = mock.sent.find((m) => m.type === 'channels.quick_add')
      expect(sent?.payload).toEqual({ platform: 'telegram', config: {}, secret: { token: TG_TOKEN }, link_target: 'direct' })
      expect(sent?.timeoutMs).toBe(60_000) // outlasts the backend's worst case (see QUICK_ADD_TIMEOUT_MS)
      expect(mock.sent.some((m) => m.type === 'channels.configure' || m.type === 'channels.link.create')).toBe(false)
      expect(openExternal).toHaveBeenCalledWith('https://t.me/quick_bot?start=QK7M2XAB')
      expect(clip.written).toEqual([]) // the deep link carries the code: nothing to paste
      expect(steps(tg).attributes('data-step')).toBe('waiting')
      expect(steps(tg).get('li.current').text()).toBe('Waiting for you to tap Start in the app')
      expect(steps(tg).findAll('li.past').map((l) => l.text())).toEqual(['Verifying', 'Opening Telegram'])
      expect(tg.get('[data-testid="channel-link-code"]').text()).toBe('/start QK7M2XAB')
      expect(tg.get('[data-testid="channel-bot-name"]').text()).toBe('@quick_bot')

      mock.setResponse('channels.overview', ov([{ chat_id: '42', title: 'neil', kind: 'private', supports_topics: false }]))
      mock.emit('channels.linked', { platform: 'telegram', code: 'QK7M2XAB', chat_id: '42', title: 'neil', kind: 'direct', confirmed: true })
      await flushPromises()
      expect(steps(tg).attributes('data-step')).toBe('done')
      expect(steps(tg).get('li.current').text()).toBe('Done')
      expect(tg.get('[data-testid="channel-chat-title"]').text()).toBe('neil')
      expect(openExternal).toHaveBeenCalledTimes(1)
    })

    it('Discord: copies the link command before opening the install link, and says to paste it', async () => {
      seedEmpty()
      const w = await render()
      const dc = w.get('[data-platform="discord"]')
      await dc.get('[data-testid="channel-manage"]').trigger('click')
      await dc.get('input[name="token"]').setValue('discord-token')
      mock.setResponse('channels.quick_add', {
        ok: true, platform: 'discord', account: 'default', name: '@navide', identity: '@navide',
        link: { platform: 'discord', code: 'DC4X7QAB', target: 'group', expires_at: expires(), url: 'https://discord.com/oauth2/authorize?client_id=1' },
      })
      seedAdded('discord', '@navide')
      let copiedBeforeOpen = false
      openExternal.mockImplementationOnce(async () => {
        copiedBeforeOpen = clip.written.includes('link DC4X7QAB')
        return { ok: true }
      })
      await dc.get('form').trigger('submit')
      await flushPromises()
      expect(mock.sent.find((m) => m.type === 'channels.quick_add')?.payload).toMatchObject({ link_target: 'group' })
      expect(copiedBeforeOpen).toBe(true)
      expect(openExternal).toHaveBeenCalledWith('https://discord.com/oauth2/authorize?client_id=1')
      expect(steps(dc).get('li.current').text()).toBe('Waiting for you to paste the link code in the app')
      expect(dc.get('[data-testid="channel-quick-copied"]').text()).toContain('paste it to the bot in Discord')
    })

    it('does not say the code was copied when the clipboard refused it', async () => {
      seedEmpty()
      const w = await render()
      const dc = w.get('[data-platform="discord"]')
      await dc.get('[data-testid="channel-manage"]').trigger('click')
      await dc.get('input[name="token"]').setValue('discord-token')
      mock.setResponse('channels.quick_add', {
        ok: true, platform: 'discord', account: 'default', name: '@navide', identity: '@navide',
        link: { platform: 'discord', code: 'DC4X7QAB', target: 'group', expires_at: expires(), url: 'https://discord.com/oauth2/authorize?client_id=1' },
      })
      seedAdded('discord', '@navide')
      Object.defineProperty(navigator, 'clipboard', {
        value: { readText: async () => '', writeText: async () => { throw new Error('denied') } },
        configurable: true,
      })
      await dc.get('form').trigger('submit')
      await flushPromises()
      expect(openExternal).toHaveBeenCalledWith('https://discord.com/oauth2/authorize?client_id=1')
      expect(steps(dc).attributes('data-step')).toBe('waiting')
      expect(dc.find('[data-testid="channel-quick-copied"]').exists()).toBe(false)
      expect(dc.get('[data-testid="channel-link-code"]').text()).toBe('link DC4X7QAB')
    })

    it('sends one quick add when pressed twice while the clipboard is being read', async () => {
      seedEmpty()
      const w = await render()
      const tg = w.get('[data-platform="telegram"]')
      await tg.get('[data-testid="channel-manage"]').trigger('click')
      await flushPromises()
      let finishRead!: (text: string) => void
      const read = new Promise<string>((r) => { finishRead = r })
      Object.defineProperty(navigator, 'clipboard', {
        value: { readText: () => read, writeText: async () => {} },
        configurable: true,
      })
      mock.setResponse('channels.quick_add', { ok: false, reason: 'invalid', error: 'x' })
      await tg.get('form').trigger('submit')
      await tg.get('form').trigger('submit')
      finishRead(TG_TOKEN)
      await flushPromises()
      expect(mock.sent.filter((m) => m.type === 'channels.quick_add')).toHaveLength(1)
    })

    describe('when the link guide cannot take the invite', () => {
      const quickOk = (link: boolean) => ({
        ok: true, platform: 'telegram', account: 'default', name: '@quick_bot', identity: '@quick_bot',
        link: link ? { platform: 'telegram', code: 'QK7M2XAB', target: 'direct', expires_at: expires(), url: 'https://t.me/quick_bot?start=QK7M2XAB' } : null,
      })

      async function submitTelegram(w: VueWrapper) {
        const tg = w.get('[data-platform="telegram"]')
        await tg.get('[data-testid="channel-manage"]').trigger('click')
        await tg.get('input[name="token"]').setValue(TG_TOKEN)
        await tg.get('form').trigger('submit')
        await flushPromises()
        return w.get('[data-platform="telegram"]')
      }

      it('says the bot was added and to link below when no invite came back', async () => {
        seedEmpty()
        const w = await render()
        mock.setResponse('channels.quick_add', quickOk(false))
        seedAdded('telegram', '@quick_bot')
        const tg = await submitTelegram(w)
        expect(tg.find('[data-testid="channel-quick-steps"]').exists()).toBe(false)
        expect(tg.get('[data-testid="channel-quick-added"]').text()).toBe('Added. Finish linking a chat with the guide below.')
      })

      it('ends the steps instead of waiting on "opening" when the bot is not connected', async () => {
        seedEmpty()
        const w = await render()
        mock.setResponse('channels.quick_add', quickOk(true))
        const status = { lifecycle: 'recovering', connected: false, identity: '@quick_bot' }
        mock.setResponse('channels.list', {
          ok: true,
          enabled: true,
          platforms: [{
            platform: 'telegram', configured: true, enabled: true, status, config: { name: '@quick_bot' }, capabilities: null,
            accounts: [{ account: 'default', name: '@quick_bot', configured: true, enabled: true, status, config: { name: '@quick_bot' }, capabilities: null }],
          }],
        })
        const tg = await submitTelegram(w)
        expect(tg.find('[data-testid="channel-quick-steps"]').exists()).toBe(false)
        expect(tg.find('[data-testid="channel-quick-added"]').exists()).toBe(true)
        expect(openExternal).not.toHaveBeenCalled()
      })

      it('warns that another program holds the bot until it connects', async () => {
        seedEmpty()
        const w = await render()
        mock.setResponse('channels.quick_add', { ...quickOk(false), warning: 'conflict' })
        const status = { lifecycle: 'recovering', connected: false, identity: '@quick_bot', last_error: '409 Conflict' }
        mock.setResponse('channels.list', {
          ok: true,
          enabled: true,
          platforms: [{
            platform: 'telegram', configured: true, enabled: true, status, config: { name: '@quick_bot' }, capabilities: null,
            accounts: [{ account: 'default', name: '@quick_bot', configured: true, enabled: true, status, config: { name: '@quick_bot' }, capabilities: null }],
          }],
        })
        const tg = await submitTelegram(w)
        expect(tg.get('[data-testid="channel-quick-conflict"]').text()).toContain('another program is already using this bot (409 Conflict)')
      })

      it('shows no conflict warning for a free bot', async () => {
        seedEmpty()
        const w = await render()
        mock.setResponse('channels.quick_add', quickOk(false))
        seedAdded('telegram', '@quick_bot')
        const tg = await submitTelegram(w)
        expect(tg.find('[data-testid="channel-quick-conflict"]').exists()).toBe(false)
      })

      it('ends the steps when the chats of the new bot cannot be loaded', async () => {
        seedEmpty()
        const w = await render()
        mock.setResponse('channels.quick_add', quickOk(true))
        seedAdded('telegram', '@quick_bot')
        mock.setResponse('channels.overview', { ok: false, error: 'boom' })
        const tg = await submitTelegram(w)
        expect(tg.find('[data-testid="channel-quick-steps"]').exists()).toBe(false)
        expect(tg.find('[data-testid="channel-quick-added"]').exists()).toBe(true)
      })
    })

    it('shows why the platform refused the token and keeps the form', async () => {
      seedEmpty()
      const w = await render()
      const tg = w.get('[data-platform="telegram"]')
      await tg.get('[data-testid="channel-manage"]').trigger('click')
      await tg.get('input[name="token"]').setValue(TG_TOKEN)
      mock.setResponse('channels.quick_add', { ok: false, reason: 'rejected', error: 'Unauthorized' })
      await tg.get('form').trigger('submit')
      await flushPromises()
      expect(tg.get('form [role="alert"]').text()).toBe('Telegram rejected the credential: Unauthorized. Copy the whole token again and retry; generating a new token makes the old one stop working.')
      expect(tg.find('[data-testid="channel-quick-steps"]').exists()).toBe(false)
      expect(tg.get('[data-testid="channel-quick-add"]').text()).toBe('Quick Add')
      expect(openExternal).not.toHaveBeenCalled()

      mock.setResponse('channels.quick_add', { ok: false, reason: 'timeout', error: 'no answer' })
      await tg.get('form').trigger('submit')
      await flushPromises()
      expect(tg.get('form [role="alert"]').text()).toContain('Telegram did not answer in time')

      // Nothing came back at all: say Telegram cannot be reached, and what to check.
      mock.setResponse('channels.quick_add', { ok: false, reason: 'network', error: 'no answer from telegram within 25s: ConnectTimeout' })
      await tg.get('form').trigger('submit')
      await flushPromises()
      expect(tg.get('form [role="alert"]').text()).toBe(
        'Could not reach Telegram: no answer from telegram within 25s: ConnectTimeout. Check that this computer can reach Telegram; '
        + 'a company network or firewall may be blocking it. If you need a proxy, set it in the system network settings, then try again.')
    })

    it('ignores a clipboard that does not look like the token, and never overwrites a typed one', async () => {
      seedEmpty()
      clip.text = 'my bank password'
      const w = await render()
      const tg = w.get('[data-platform="telegram"]')
      await tg.get('[data-testid="channel-manage"]').trigger('click')
      await flushPromises()
      expect((tg.get('input[name="token"]').element as HTMLInputElement).value).toBe('')
      expect(w.text()).not.toContain('my bank password')
      await tg.get('input[name="token"]').setValue('typed:token')
      clip.text = TG_TOKEN
      mock.setResponse('channels.quick_add', { ok: false, reason: 'invalid', error: 'x' })
      await tg.get('form').trigger('submit')
      await flushPromises()
      expect(mock.sent.find((m) => m.type === 'channels.quick_add')?.payload).toMatchObject({ secret: { token: 'typed:token' } })
    })

    it('fills an empty token from the clipboard when Quick add is pressed', async () => {
      seedEmpty()
      const w = await render()
      const tg = w.get('[data-platform="telegram"]')
      await tg.get('[data-testid="channel-manage"]').trigger('click')
      await flushPromises()
      clip.text = TG_TOKEN
      mock.setResponse('channels.quick_add', { ok: false, reason: 'invalid', error: 'x' })
      await tg.get('form').trigger('submit')
      await flushPromises()
      expect(mock.sent.find((m) => m.type === 'channels.quick_add')?.payload).toMatchObject({ secret: { token: TG_TOKEN } })
    })

    it('Slack: routes xapp- and xoxb- to their own fields and links the manifest template', async () => {
      seedEmpty()
      clip.text = 'xoxb-1234-5678-abcdEFGH'
      const w = await render()
      const sl = w.get('[data-platform="slack"]')
      await sl.get('[data-testid="channel-manage"]').trigger('click')
      await flushPromises()
      expect((sl.get('input[name="bot_token"]').element as HTMLInputElement).value).toBe('xoxb-1234-5678-abcdEFGH')
      expect((sl.get('input[name="app_token"]').element as HTMLInputElement).value).toBe('')
      const link = sl.get('[data-testid="channel-setup-link"]')
      expect(link.text()).toBe('Create the Slack app from a template')
      const url = new URL(link.attributes('href')!)
      expect(url.origin + url.pathname).toBe('https://api.slack.com/apps')
      expect(url.searchParams.get('new_app')).toBe('1')
      const manifest = JSON.parse(url.searchParams.get('manifest_json')!)
      expect(manifest.settings.socket_mode_enabled).toBe(true)
      await link.trigger('click')
      expect(openExternal).toHaveBeenCalledWith(link.attributes('href'))
    })

    it('iMessage keeps its plain save; an existing bot keeps configure', async () => {
      const w = await render()
      const im = w.get('[data-platform="imessage"]')
      await im.get('[data-testid="channel-manage"]').trigger('click')
      expect(im.find('[data-testid="channel-quick-add"]').exists()).toBe(false)
      expect(im.find('[data-testid="channel-save"]').exists()).toBe(true)
      const tg = w.get('[data-platform="telegram"]')
      await tg.get('[data-testid="channel-manage"]').trigger('click')
      expect(tg.find('[data-testid="channel-quick-add"]').exists()).toBe(false)
      expect(tg.find('[data-testid="channel-setup-link"]').exists()).toBe(false)
      expect(clip.reads).toBe(0)
    })
  })

  describe('create a bot with a managing Telegram bot', () => {
    const NEWBOT_URL = 'https://t.me/newbot/navide_bot/navide_bot_ab12_bot?name=Navide%20bot'

    function seedManager(canManage: boolean | undefined, connected = true): void {
      const status: Record<string, unknown> = {
        lifecycle: connected ? 'ready' : 'recovering', connected, identity: '@navide_bot', last_error: '',
      }
      if (canManage !== undefined) status.can_manage_bots = canManage
      mock.setResponse('channels.list', {
        ok: true,
        enabled: true,
        platforms: [{
          platform: 'telegram', configured: true, enabled: true, status, config: {}, capabilities: null,
          accounts: [{ account: 'default', name: '', configured: true, enabled: true, status, config: {}, capabilities: null }],
        }],
      })
      mock.setResponse('channels.overview', ov([{ chat_id: '42', title: 'neil', kind: 'private', supports_topics: false }]))
    }

    /** The manager plus the bot it created, connected and with no chat linked yet. */
    function seedCreated(): void {
      const ready = { lifecycle: 'ready', connected: true, last_error: '' }
      mock.setResponse('channels.list', {
        ok: true,
        enabled: true,
        platforms: [{
          platform: 'telegram', configured: true, enabled: true, status: { ...ready, identity: '@navide_bot' }, config: {}, capabilities: null,
          accounts: [
            { account: 'default', name: '', configured: true, enabled: true, status: { ...ready, identity: '@navide_bot', can_manage_bots: true }, config: {}, capabilities: null },
            { account: 'bot-abc123', name: '@made_bot', configured: true, enabled: true, status: { ...ready, identity: '@made_bot' }, config: { name: '@made_bot' }, capabilities: null },
          ],
        }],
      })
      mock.setResponse('channels.overview', ov([]))
    }

    const managerRow = (w: VueWrapper) => w.get('[data-platform="telegram"] [data-account="default"]')

    async function startCreate(w: VueWrapper): Promise<void> {
      mock.setResponse('channels.managed_create', { ok: true, request_id: 'r1', url: NEWBOT_URL })
      await managerRow(w).get('[data-testid="channel-managed-create"]').trigger('click')
      await managerRow(w).get('[data-testid="channel-managed-confirm"]').trigger('click')
      await flushPromises()
    }

    it('offers the button only on a connected bot that can manage bots', async () => {
      seedManager(true)
      const w = await render()
      expect(managerRow(w).get('[data-testid="channel-managed-create"]').text()).toBe('Create a New Bot')
      expect(managerRow(w).find('[data-testid="channel-managed-enable"]').exists()).toBe(false)
    })

    it('keeps a visible entry on the bot itself, not only in its ⋯ menu', async () => {
      seedManager(true)
      const w = await render()
      const start = managerRow(w).get('[data-testid="channel-managed-start"]')
      expect(start.element.closest('[data-testid="channel-bot-menu-list"]')).toBeNull()
      expect(start.text()).toBe('Create a New Bot')
      // The ⋯ menu keeps its entry too.
      expect(managerRow(w).get('[data-testid="channel-bot-menu-list"]').find('[data-testid="channel-managed-create"]').exists()).toBe(true)
      // The same disclosure as from the menu takes its place; Cancel brings it back.
      await start.trigger('click')
      expect(managerRow(w).get('[data-testid="channel-managed-title"]').text()).toBe('Create a new bot through @navide_bot')
      expect(managerRow(w).find('[data-testid="channel-managed-start"]').exists()).toBe(false)
      expect(mock.sent.some((m) => m.type === 'channels.managed_create')).toBe(false)
      await managerRow(w).get('[data-testid="channel-managed-cancel"]').trigger('click')
      expect(managerRow(w).find('[data-testid="channel-managed-start"]').exists()).toBe(true)
    })

    it('shows no visible entry on a bot that cannot manage bots', async () => {
      seedManager(false)
      const w = await render()
      expect(managerRow(w).find('[data-testid="channel-managed-start"]').exists()).toBe(false)
    })

    it('explains how to turn on Bot Management Mode otherwise, once for the platform, with a BotFather link', async () => {
      for (const flag of [false, undefined]) {
        wrapper?.unmount()
        mock = createMockBackend('connected')
        seed()
        seedManager(flag)
        const w = await render()
        const row = managerRow(w)
        expect(row.get('[data-testid="channel-managed-create"]').attributes('disabled')).toBeDefined()
        expect(row.find('[data-testid="channel-managed-enable"]').exists()).toBe(false)
        const tg = w.get('[data-platform="telegram"]')
        expect(tg.get('[data-testid="channel-managed-enable"]').text()).toContain(
          'Turn on “Bot Management Mode” in BotFather. 1 of your bots don\'t have it on yet.'
        )
        await tg.get('[data-testid="channel-managed-botfather"]').trigger('click')
        expect(openExternal).toHaveBeenLastCalledWith('https://t.me/Botfather?startapp')
      }
    })

    it('shows neither on a bot that is not connected, nor on other platforms', async () => {
      seedManager(true, false)
      const w = await render()
      expect(w.find('[data-testid="channel-managed-create"]').exists()).toBe(false)
      expect(w.find('[data-testid="channel-managed-enable"]').exists()).toBe(false)
    })

    it('discloses what the manager can do before opening anything', async () => {
      seedManager(true)
      const w = await render()
      await managerRow(w).get('[data-testid="channel-managed-create"]').trigger('click')
      expect(managerRow(w).get('[data-testid="channel-managed-title"]').text()).toBe('Create a new bot through @navide_bot')
      const disclose = managerRow(w).get('[data-testid="channel-managed-disclose"]')
      expect(disclose.text()).toContain(
        "@navide_bot can read and replace the new bot's token at any time. Whoever holds @navide_bot's token controls every bot it creates."
      )
      expect(disclose.text()).toContain("If @navide_bot's token leaks, every bot it created leaks with it.")
      // A warning in body text, not a muted hint that reads like a note about this bot.
      expect(disclose.classes()).toContain('ch-managed-warn')
      expect(disclose.classes()).not.toContain('ch-form-hint')
      expect(managerRow(w).get('[data-testid="channel-managed-confirm"]').text()).toBe('Continue in Telegram')
      expect(mock.sent.some((m) => m.type === 'channels.managed_create')).toBe(false)
      expect(openExternal).not.toHaveBeenCalled()
      await managerRow(w).get('[data-testid="channel-managed-cancel"]').trigger('click')
      expect(managerRow(w).find('[data-testid="channel-managed-disclose"]').exists()).toBe(false)
      expect(mock.sent.some((m) => m.type === 'channels.managed_create')).toBe(false)
    })

    it('opens the prefilled link exactly as the backend made it once confirmed, then waits', async () => {
      seedManager(true)
      const w = await render()
      await startCreate(w)
      expect(mock.sent.find((m) => m.type === 'channels.managed_create')?.payload).toEqual({ manager_account: 'default' })
      expect(openExternal).toHaveBeenCalledWith(NEWBOT_URL)
      expect(managerRow(w).find('[data-testid="channel-managed-disclose"]').exists()).toBe(false)
      expect(managerRow(w).get('[data-testid="channel-managed-waiting"]').text()).toBe('Tap Create in Telegram…')
      expect(managerRow(w).find('[data-testid="channel-managed-create"]').exists()).toBe(false)
    })

    it('shows the backend error when the link cannot be made, and opens nothing', async () => {
      seedManager(true)
      const w = await render()
      mock.setResponse('channels.managed_create', { ok: false, error: 'Bot Management Mode is off for @navide_bot' })
      await managerRow(w).get('[data-testid="channel-managed-create"]').trigger('click')
      await managerRow(w).get('[data-testid="channel-managed-confirm"]').trigger('click')
      await flushPromises()
      expect(openExternal).not.toHaveBeenCalled()
      expect(managerRow(w).get('[data-testid="channel-managed-error"]').text()).toBe('Bot Management Mode is off for @navide_bot')
      expect(managerRow(w).find('[data-testid="channel-managed-waiting"]').exists()).toBe(false)
    })

    it('explains a manager no user is linked to, instead of the raw error', async () => {
      seedManager(true)
      const w = await render()
      mock.setResponse('channels.managed_create', {
        ok: false, reason: 'manager_not_linked', error: 'no user is linked to @navide_bot yet',
      })
      await managerRow(w).get('[data-testid="channel-managed-create"]').trigger('click')
      await managerRow(w).get('[data-testid="channel-managed-confirm"]').trigger('click')
      await flushPromises()
      expect(openExternal).not.toHaveBeenCalled()
      expect(managerRow(w).get('[data-testid="channel-managed-error"]').text()).toBe(
        'No user is linked to this bot yet. Link one before creating a new bot through it.')
    })

    it('hands the created bot to its link guide, as quick add does', async () => {
      seedManager(true)
      const w = await render()
      await startCreate(w)
      // Another window's request: not this one's.
      mock.emit('channels.managed_created', { request_id: 'other', ok: false, reason: 'timeout', error: 'x' })
      await flushPromises()
      expect(managerRow(w).find('[data-testid="channel-managed-waiting"]').exists()).toBe(true)

      seedCreated()
      mock.emit('channels.managed_created', {
        request_id: 'r1', ok: true, account: 'bot-abc123', name: '@made_bot',
        link: { platform: 'telegram', code: 'MB7Q2XAB', target: 'direct', expires_at: Math.floor(Date.now() / 1000) + 600, url: 'https://t.me/made_bot?start=MB7Q2XAB' },
      })
      await flushPromises()
      expect(managerRow(w).find('[data-testid="channel-managed-waiting"]').exists()).toBe(false)
      expect(openExternal).toHaveBeenLastCalledWith('https://t.me/made_bot?start=MB7Q2XAB')
      const made = w.get('[data-platform="telegram"] [data-account="bot-abc123"]')
      expect(made.get('[data-testid="channel-bot-name"]').text()).toBe('@made_bot')
      expect(made.get('[data-testid="channel-quick-steps"]').attributes('data-step')).toBe('waiting')
      expect(made.get('[data-testid="channel-link-code"]').text()).toBe('/start MB7Q2XAB')
    })

    it.each([
      [{ reason: 'timeout', error: 'no bot was created within 600s' }, 'No bot was created within 10 minutes. Try again.'],
      [{ reason: 'token_unavailable', error: 'bot is not managed', created: true }, 'The bot was created in Telegram, but its token could not be read. Check it in BotFather.'],
      [{ reason: 'creator_not_linked', error: 'bot 999 was created by Telegram user 8', created: true }, 'The bot was created in Telegram, but by a Telegram account not linked to this bot, so it was not added. Link that account first, or delete the bot in BotFather.'],
      [{ reason: 'rejected', error: '401 Unauthorized', created: true }, 'Telegram rejected the credential: 401 Unauthorized. Copy the whole token again and retry; generating a new token makes the old one stop working. The bot was already created in Telegram; check BotFather before trying again.'],
      [{ reason: 'timeout', error: 'no answer from telegram within 10s', created: true }, 'Telegram did not answer in time. Check the network and try again. (no answer from telegram within 10s) The bot was already created in Telegram; check BotFather before trying again.'],
      [{ reason: 'network', error: 'ConnectError', created: true }, 'Could not reach Telegram: ConnectError. Check that this computer can reach Telegram; a company network or firewall may be blocking it. If you need a proxy, set it in the system network settings, then try again. The bot was already created in Telegram; check BotFather before trying again.'],
      [{ reason: 'invalid', error: 'chat channels are turned off', created: true }, 'chat channels are turned off The bot was already created in Telegram; check BotFather before trying again.'],
    ])('shows a failure in words: %o', async (failure, text) => {
      seedManager(true)
      const w = await render()
      await startCreate(w)
      mock.emit('channels.managed_created', { request_id: 'r1', ok: false, ...failure })
      await flushPromises()
      expect(managerRow(w).find('[data-testid="channel-managed-waiting"]').exists()).toBe(false)
      expect(managerRow(w).get('[data-testid="channel-managed-error"]').text()).toBe(text)
      expect(managerRow(w).find('[data-testid="channel-managed-create"]').exists()).toBe(true)
    })

    it('stops waiting when the backend connection drops (its request lived in memory)', async () => {
      seedManager(true)
      const w = await render()
      await startCreate(w)
      mock.backend.status.value = 'disconnected'
      await flushPromises()
      expect(managerRow(w).find('[data-testid="channel-managed-waiting"]').exists()).toBe(false)
    })
  })

  describe('Telegram "Create a New Bot" on the group header line', () => {
    type Bot = { account: string; identity: string; canManage?: boolean; connected?: boolean; enabled?: boolean }

    function seedBots(bots: Bot[], enabled = true): void {
      const accounts = bots.map((b) => {
        const connected = b.connected ?? true
        const status: Record<string, unknown> = {
          lifecycle: connected ? 'ready' : 'recovering', connected, identity: b.identity, last_error: '',
        }
        if (b.canManage !== undefined) status.can_manage_bots = b.canManage
        return { account: b.account, name: '', configured: true, enabled: b.enabled ?? true, status, config: {}, capabilities: null }
      })
      mock.setResponse('channels.list', {
        ok: true,
        enabled,
        platforms: [{
          platform: 'telegram', configured: true, enabled: true, status: accounts[0].status, config: {}, capabilities: null, accounts,
        }],
      })
      mock.setResponse('channels.overview', ov([]))
    }

    const action = (w: VueWrapper) => w.find('[data-testid="channel-nav-group-action"]')
    const botRow = (w: VueWrapper, account: string) => w.get(`[data-platform="telegram"] [data-account="${account}"]`)

    it('sits on a TELEGRAM header outside every bot card, even as the only platform', async () => {
      seedBots([{ account: 'default', identity: '@navide_bot', canManage: true }])
      const w = await render()
      const header = w.get('[data-testid="channel-nav-group"]')
      expect(header.text()).toContain('Telegram')
      expect(header.get('[data-testid="channel-nav-group-action"]').text()).toBe('TG＋ Create a New Bot')
      expect(action(w).element.closest('[data-platform]')).toBeNull()
      // The card and its ⋯ menu keep their own entries.
      expect(botRow(w, 'default').find('[data-testid="channel-managed-start"]').exists()).toBe(true)
      expect(botRow(w, 'default').find('[data-testid="channel-managed-create"]').exists()).toBe(true)
    })

    it('opens the bot\'s own confirmation and sends nothing yet', async () => {
      seedBots([{ account: 'default', identity: '@navide_bot', canManage: true }])
      const w = await render()
      await action(w).trigger('click')
      expect(botRow(w, 'default').get('[data-testid="channel-managed-title"]').text()).toBe('Create a new bot through @navide_bot')
      expect(mock.sent.some((m) => m.type === 'channels.managed_create')).toBe(false)
    })

    it('stays while the bot reconnects, disabled with a note; the card stays as it was', async () => {
      seedBots([{ account: 'default', identity: '@navide_bot', canManage: true, connected: false }])
      const w = await render()
      expect(action(w).attributes('disabled')).toBeDefined()
      expect(w.get('[data-testid="channel-nav-group-action-note"]').text()).toBe('Available again once the bot reconnects.')
      expect(w.find('[data-testid="channel-managed-start"]').exists()).toBe(false)
      // Reconnected: usable again without reloading.
      mock.emit('channels.status', { platform: 'telegram', account: 'default', status: { lifecycle: 'ready', connected: true, identity: '@navide_bot', can_manage_bots: true } })
      await flushPromises()
      expect(action(w).attributes('disabled')).toBeUndefined()
      expect(w.find('[data-testid="channel-nav-group-action-note"]').exists()).toBe(false)
    })

    it('is absent without the permission, on a switched-off bot, or with channels off', async () => {
      for (const [bots, on] of [
        [[{ account: 'default', identity: '@navide_bot', canManage: false }], true],
        [[{ account: 'default', identity: '@navide_bot' }], true],
        [[{ account: 'default', identity: '@navide_bot', canManage: false, connected: false }], true],
        [[{ account: 'default', identity: '@navide_bot', canManage: true, enabled: false }], true],
        [[{ account: 'default', identity: '@navide_bot', canManage: true }], false],
      ] as [Bot[], boolean][]) {
        wrapper?.unmount()
        mock = createMockBackend('connected')
        seed()
        seedBots(bots, on)
        const w = await render()
        expect(action(w).exists()).toBe(false)
        // A single platform without the action keeps its unlabelled list.
        expect(w.find('[data-testid="channel-nav-group"]').exists()).toBe(false)
      }
    })

    it('asks which bot when several can create one and the picked bot cannot', async () => {
      seedBots([
        { account: 'default', identity: '@navide_bot', canManage: true },
        { account: 'bot-abc123', identity: '@second_bot', canManage: true },
        { account: 'bot-def456', identity: '@plain_bot', canManage: false },
      ])
      const w = await render()
      const plain = w.findAll('[data-testid="channel-nav-item"]').find((i) => i.text().includes('@plain_bot'))!
      await plain.trigger('click')
      await action(w).trigger('click')
      const choices = w.findAll('[data-testid="channel-nav-group-action-choice"]')
      expect(choices.map((c) => c.text())).toEqual(['Create via @navide_bot', 'Create via @second_bot'])
      await choices[1].trigger('click')
      expect(botRow(w, 'bot-abc123').get('[data-testid="channel-managed-title"]').text()).toBe('Create a new bot through @second_bot')
      expect(w.find('[data-testid="channel-nav-group-action-menu"]').exists()).toBe(false)
    })

    it('closes the bot menu on a click elsewhere or Esc, creating nothing', async () => {
      seedBots([
        { account: 'default', identity: '@navide_bot', canManage: true },
        { account: 'bot-abc123', identity: '@second_bot', canManage: true },
        { account: 'bot-def456', identity: '@plain_bot', canManage: false },
      ])
      const w = await render()
      await w.findAll('[data-testid="channel-nav-item"]').find((i) => i.text().includes('@plain_bot'))!.trigger('click')
      for (const close of [
        () => document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })),
        () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })),
      ]) {
        await action(w).trigger('click')
        expect(w.find('[data-testid="channel-nav-group-action-menu"]').exists()).toBe(true)
        close()
        await flushPromises()
        expect(w.find('[data-testid="channel-nav-group-action-menu"]').exists()).toBe(false)
      }
      expect(w.find('[data-testid="channel-managed-title"]').exists()).toBe(false)
    })

    it('goes straight through the picked bot when it can create one', async () => {
      seedBots([
        { account: 'default', identity: '@navide_bot', canManage: true },
        { account: 'bot-abc123', identity: '@second_bot', canManage: true },
      ])
      const w = await render()
      const item = w.findAll('[data-testid="channel-nav-item"]').find((i) => i.text().includes('@second_bot'))!
      await item.trigger('click')
      await action(w).trigger('click')
      expect(w.find('[data-testid="channel-nav-group-action-menu"]').exists()).toBe(false)
      expect(botRow(w, 'bot-abc123').get('[data-testid="channel-managed-title"]').text()).toBe('Create a new bot through @second_bot')
    })

    it('goes straight through the only bot that can create one', async () => {
      seedBots([
        { account: 'default', identity: '@plain_bot', canManage: false },
        { account: 'bot-abc123', identity: '@second_bot', canManage: true },
      ])
      const w = await render()
      await action(w).trigger('click')
      expect(w.find('[data-testid="channel-nav-group-action-menu"]').exists()).toBe(false)
      expect(botRow(w, 'bot-abc123').get('[data-testid="channel-managed-title"]').text()).toBe('Create a new bot through @second_bot')
    })
  })

  describe('bindings overview', () => {
    const ready = { lifecycle: 'ready', connected: true, last_error: '' }
    const pane = (name: string, extra: Record<string, unknown> = {}) => ({
      exists: true, name, qualified_name: `Agent-Team/${name}`, workspace_path: '/Users/me/Agent-Team',
      display_status: 'idle', agent_key: 'claude', ...extra,
    })
    const binding = (paneId: string, extra: Record<string, unknown> = {}) => ({
      pane_id: paneId, platform: 'telegram', account: 'default', chat_id: '-100', thread_id: '', title: paneId,
      verbosity: 'replies', parent_pane_id: '', auto: false, created_at: 1_760_000_000, pane: pane(paneId), ...extra,
    })

    function seedBots(): void {
      mock.setResponse('channels.list', {
        ok: true,
        enabled: true,
        platforms: [{
          platform: 'telegram', configured: true, enabled: true, status: { ...ready, identity: '@main_bot' }, config: {}, capabilities: null,
          accounts: [
            { account: 'default', name: 'Main', configured: true, enabled: true, status: { ...ready, identity: '@main_bot' }, config: {}, capabilities: null },
            { account: 'bot-b1', name: 'Ops', configured: true, enabled: true, status: { ...ready, identity: '@ops_bot' }, config: {}, capabilities: null },
            { account: 'bot-c2', name: 'Evolve', configured: true, enabled: false, status: { ...ready, lifecycle: 'stopped', connected: false }, config: {}, capabilities: null },
          ],
        }],
      })
      mock.setResponse('channels.pairing.list', { ok: true, requests: [] })
      mock.setResponse('channels.allow.list', { ok: true, entries: [] })
      mock.setResponse('channels.overview', {
        ok: true,
        bots: [
          { platform: 'telegram', account: 'default', orphans: [], chats: [
            { chat_id: '42', title: 'neil', kind: 'private', supports_topics: false, bindings: [
              binding('p1', { chat_id: '42', pane: pane('Navide指揮', { display_status: 'running' }) }),
            ] },
            { chat_id: '-100', title: 'Dev group', kind: 'supergroup', supports_topics: true, bindings: [
              binding('p2', { thread_id: '50', title: 'evolve-scout', verbosity: 'standard', pane: pane('evolve-scout', { workspace_path: '/Users/me/Other' }) }),
              binding('kid', { thread_id: '51', title: '↳ reviewer', auto: true, parent_pane_id: 'p2', verbosity: 'standard', pane: pane('reviewer') }),
            ] },
          ] },
          { platform: 'telegram', account: 'bot-b1', orphans: ['gone'], chats: [
            { chat_id: '-200', title: 'Support', kind: 'group', supports_topics: false, bindings: [
              binding('gone', { account: 'bot-b1', chat_id: '-200', title: 'support-desk', pane: { exists: false, name: 'support-desk', qualified_name: '', workspace_path: '', display_status: '', agent_key: '' } }),
            ] },
            { chat_id: '-300', title: 'Quiet', kind: 'group', supports_topics: false, bindings: [] },
          ] },
          { platform: 'telegram', account: 'bot-c2', orphans: [], chats: [
            { chat_id: '-400', title: 'Reports', kind: '', supports_topics: false, bindings: [binding('p4', { account: 'bot-c2', chat_id: '-400', pane: pane('reporter') })] },
          ] },
        ],
      })
    }

    const bot = (w: VueWrapper, account: string) => w.get(`[data-platform="telegram"] [data-account="${account}"]`)
    const row = (w: VueWrapper, paneId: string) => w.get(`[data-testid="channel-binding"][data-pane-id="${paneId}"]`)

    it('replaces the "N chat(s) linked" line with each chat and the panes bound to it', async () => {
      seedBots()
      const w = await render()
      expect(w.find('[data-testid="channel-linked-summary"]').exists()).toBe(false)
      expect(w.get('[data-platform="telegram"] [data-testid="channel-platform-summary"]').text())
        .toBe('Bots: 3 · Chats: 5 · Bound panes: 4') // an auto child topic's pane is bound too
      const main = bot(w, 'default')
      expect(main.findAll('[data-testid="channel-chat-title"]').map((c) => c.text())).toEqual(['neil', 'Dev group'])
      expect(row(w, 'p1').get('[data-testid="channel-binding-pane"]').text()).toBe('Navide指揮')
      expect(row(w, 'p1').get('[data-testid="channel-binding-workspace"]').text()).toBe('Agent-Team')
      expect(row(w, 'p1').get('[data-testid="channel-binding-meta"]').text()).toContain('Chat replies only')
      expect(row(w, 'p2').text()).toContain('Topic “evolve-scout” →')
      expect(row(w, 'p2').get('[data-testid="channel-binding-workspace"]').text()).toBe('Other')
      expect(row(w, 'p2').get('[data-testid="channel-binding-meta"]').text()).toContain('Standard')
      expect(bot(w, 'bot-b1').get('[data-chat-id="-300"] [data-testid="channel-chat-unbound"]').text()).toContain('💬')
      // A bot that is off still shows who is bound through it.
      expect(row(w, 'p4').get('[data-testid="channel-binding-pane"]').text()).toBe('reporter')
    })

    it('folds auto child topics under their parent until opened', async () => {
      seedBots()
      const w = await render()
      expect(w.find('[data-testid="channel-binding"][data-pane-id="kid"]').exists()).toBe(false)
      expect(w.find('[data-testid="channel-binding-child"]').exists()).toBe(false)
      const toggle = row(w, 'p2').get('[data-testid="channel-binding-children-toggle"]')
      expect(toggle.text()).toContain('1 sub-agent topic')
      await toggle.trigger('click')
      expect(row(w, 'p2').get('[data-testid="channel-binding-child"]').text()).toContain('reviewer')
      expect(row(w, 'p2').get('[data-testid="channel-binding-child"]').text()).toContain('Released with its parent')
    })

    it('jumps to a pane through the backend and the window that owns it', async () => {
      seedBots()
      const requestPaneAction = vi.fn(async () => ({ ok: true }))
      ;(window as unknown as { agentTeam?: Record<string, unknown> }).agentTeam!.requestPaneAction = requestPaneAction
      mock.setResponse('channels.focus_pane', { ok: true, pane_id: 'p2-now', workspace_path: '/Users/me/Other' })
      const w = await render()
      await row(w, 'p2').get('[data-testid="channel-binding-focus"]').trigger('click')
      await flushPromises()
      expect(mock.sent.find((s) => s.type === 'channels.focus_pane')?.payload).toEqual({ pane_id: 'p2' })
      expect(requestPaneAction).toHaveBeenCalledWith({ paneId: 'p2-now', action: 'focus' })
      requestPaneAction.mockResolvedValueOnce({ error: 'not-found' } as never)
      await row(w, 'p2').get('[data-testid="channel-binding-focus"]').trigger('click')
      await flushPromises()
      expect(bot(w, 'default').get('[data-testid="channel-bindings-error"]').text()).toBe('“evolve-scout” is not open in any window.')
    })

    it('lists a group chat binding, unbound from here, with no jump to a pane', async () => {
      seedBots()
      mock.setResponse('channels.overview', {
        ok: true,
        bots: [
          { platform: 'telegram', account: 'default', orphans: [], chats: [
            { chat_id: '-500', title: 'Team', kind: 'supergroup', supports_topics: false, bindings: [
              binding('groupchat:g1', { chat_id: '-500', group_chat_id: 'g1', verbosity: 'standard', pane: pane('Release talk') }),
            ] },
          ] },
        ],
      })
      mock.setResponse('channels.unbind_many', { ok: true, results: [{ pane_id: 'groupchat:g1', ok: true, removed: true }] })
      const w = await render()
      const r = row(w, 'groupchat:g1')
      expect(r.get('[data-testid="channel-binding-pane"]').text()).toBe('Release talk')
      expect(r.get('[data-testid="channel-binding-group-chat"]').text()).toBe('Group chat')
      expect(r.find('[data-testid="channel-binding-focus"]').exists()).toBe(false)
      await r.get('[data-testid="channel-binding-unbind"]').trigger('click')
      await r.get('[data-testid="channel-binding-unbind"]').trigger('click')
      await flushPromises()
      expect(mock.sent.find((s) => s.type === 'channels.unbind_many')?.payload).toEqual({ pane_ids: ['groupchat:g1'] })
    })

    it('unbinds one row only on the second press', async () => {
      seedBots()
      mock.setResponse('channels.unbind_many', { ok: true, results: [{ pane_id: 'p1', ok: true, removed: true }] })
      const w = await render()
      const btn = () => row(w, 'p1').get('[data-testid="channel-binding-unbind"]')
      expect(btn().text()).toBe('Unbind')
      await btn().trigger('click')
      expect(mock.sent.some((s) => s.type === 'channels.unbind_many')).toBe(false)
      expect(btn().text()).toBe('Unbind?')
      await btn().trigger('click')
      await flushPromises()
      expect(mock.sent.find((s) => s.type === 'channels.unbind_many')?.payload).toEqual({ pane_ids: ['p1'] })
    })

    it('clears an orphan binding whose pane is gone', async () => {
      seedBots()
      mock.setResponse('channels.unbind_many', { ok: true, results: [{ pane_id: 'gone', ok: true, removed: true }] })
      const w = await render()
      const orphan = row(w, 'gone')
      expect(orphan.classes()).toContain('orphan')
      expect(orphan.get('[data-testid="channel-binding-pane"]').text()).toBe('Pane no longer exists')
      expect(orphan.text()).toContain('support-desk')
      expect(orphan.find('[data-testid="channel-binding-focus"]').exists()).toBe(false)
      await orphan.get('[data-testid="channel-binding-clear"]').trigger('click')
      await flushPromises()
      expect(mock.sent.find((s) => s.type === 'channels.unbind_many')?.payload).toEqual({ pane_ids: ['gone'] })
    })

    it('unbinds ticked rows together after one confirmation that names them, and reports a partial failure', async () => {
      seedBots()
      mock.setResponse('channels.unbind_many', {
        ok: true, results: [{ pane_id: 'p1', ok: true, removed: true }, { pane_id: 'p2', ok: false, error: 'RuntimeError: db locked' }],
      })
      const w = await render()
      const main = bot(w, 'default')
      expect(main.find('[data-testid="channel-batch"]').exists()).toBe(false)
      await row(w, 'p1').get('[data-testid="channel-binding-select"]').setValue(true)
      await row(w, 'p2').get('[data-testid="channel-binding-select"]').setValue(true)
      expect(main.get('[data-testid="channel-batch"]').text()).toContain('2 bindings selected')
      await main.get('[data-testid="channel-batch-unbind"]').trigger('click')
      expect(mock.sent.some((s) => s.type === 'channels.unbind_many')).toBe(false)
      const ask = main.get('[data-testid="channel-batch-ask"]')
      expect(ask.text()).toContain('Unbind 2 bindings?')
      expect(ask.text()).toContain('Navide指揮 — neil')
      expect(ask.text()).toContain('evolve-scout — Dev group')
      expect(ask.text()).toContain('Each of the 2 chats will be told it was disconnected.')
      await main.get('[data-testid="channel-batch-confirm"]').trigger('click')
      await flushPromises()
      expect(mock.sent.find((s) => s.type === 'channels.unbind_many')?.payload).toEqual({ pane_ids: ['p1', 'p2'] })
      expect(main.get('[data-testid="channel-batch-error"]').text()).toContain('1 could not be unbound')
      expect(main.get('[data-testid="channel-batch-error"]').text()).toContain('evolve-scout: RuntimeError: db locked')
      // The failed one stays ticked for a retry; the unbound one is cleared.
      expect(main.get('[data-testid="channel-batch"]').text()).toContain('1 binding selected')
    })

    it('keeps the bot\'s less used actions in its ⋯ menu', async () => {
      seedBots()
      const w = await render()
      const main = bot(w, 'default')
      const menu = () => main.get('[data-testid="channel-bot-menu-list"]')
      const shown = () => !(menu().attributes('style') ?? '').includes('display: none')
      expect(shown()).toBe(false)
      await main.get('[data-testid="channel-bot-menu"]').trigger('click')
      expect(shown()).toBe(true)
      expect(menu().findAll('[role="menuitem"]').map((b) => b.attributes('data-testid'))).toEqual([
        'channel-rename', 'channel-manage', 'channel-managed-create', 'channel-link-account', 'channel-remove-bot',
      ])
      expect(menu().get('[data-testid="channel-managed-create"]').text()).toContain('Turn on Bot Management Mode in BotFather first')
      await menu().get('[data-testid="channel-remove-bot"]').trigger('click')
      expect(shown()).toBe(false)
      expect(main.get('[data-testid="channel-remove-ask"]').text()).toContain('connected through it will be disconnected')
      expect(mock.sent.some((s) => s.type === 'channels.remove')).toBe(false)
      // Esc closes an open menu.
      await main.get('[data-testid="channel-bot-menu"]').trigger('click')
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
      await flushPromises()
      expect(shown()).toBe(false)
    })

    it('says the BotFather hint once for the platform and can be dismissed for good', async () => {
      seedBots()
      try { localStorage.removeItem('navide.channels.managedHintDismissed') } catch { /* no storage */ }
      const w = await render()
      const hints = w.findAll('[data-testid="channel-managed-enable"]')
      expect(hints).toHaveLength(1)
      expect(hints[0].text()).toContain('2 of your bots don\'t have it on yet.')
      await w.get('[data-testid="channel-managed-dismiss"]').trigger('click')
      expect(w.find('[data-testid="channel-managed-enable"]').exists()).toBe(false)
      w.unmount()
      const again = await render()
      expect(again.find('[data-testid="channel-managed-enable"]').exists()).toBe(false)
      localStorage.removeItem('navide.channels.managedHintDismissed')
    })

    it('warns on a binding whose chat is refused, and not on a healthy or orphan row', async () => {
      seedBots()
      const gone = { exists: false, name: 'old', qualified_name: '', workspace_path: '', display_status: '', agent_key: '' }
      mock.setResponse('channels.overview', {
        ok: true,
        bots: [{ platform: 'telegram', account: 'default', orphans: ['gone'], chats: [
          { chat_id: '42', title: 'stranger', kind: 'private', supports_topics: false, bindings: [
            binding('p1', { chat_id: '42', needs_approval: true }),
          ] },
          { chat_id: '-100', title: 'Dev group', kind: 'supergroup', supports_topics: true, bindings: [
            binding('p2', { thread_id: '50' }),
            binding('gone', { thread_id: '51', needs_approval: true, pane: gone }),
          ] },
        ] }],
      })
      const w = await render()
      const note = '[data-testid="channel-binding-needs-approval"]'
      expect(row(w, 'p1').get(note).text()).toBe('Messages from this chat are refused until you approve its sender')
      expect(row(w, 'p2').find(note).exists()).toBe(false)
      expect(row(w, 'gone').find(note).exists()).toBe(false)
    })

    it('fetches the overview afresh each time the page shows', async () => {
      seedBots()
      const w = await render()
      w.unmount()
      mock.sent.length = 0
      await render()
      expect(mock.sent.filter((s) => s.type === 'channels.overview').length).toBeGreaterThanOrEqual(1)
    })
  })
})
