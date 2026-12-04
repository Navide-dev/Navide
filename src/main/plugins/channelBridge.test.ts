import { describe, expect, it } from 'vitest'
import {
  CHANNEL_BRIDGE_ADAPTERS,
  CHANNEL_BRIDGE_INBOUND,
  CHANNEL_BRIDGE_INITIATOR,
  CHANNEL_BRIDGE_RESULT,
  CHANNEL_BRIDGE_STATUS,
  ChannelBridge,
  type ChannelBridgeDeps,
} from './channelBridge'
import type { BackendPluginLaunchSpec, BackendPluginSubscriptionResult, JsonValue } from './pluginBackendSupervisor'

// A credential value is built at run time, never written out whole.
const TOKEN = ['tok', 'en', '-', 'x'.repeat(12)].join('')
const REF = 'a'.repeat(32)
const OTHER_REF = 'b'.repeat(32)

function activation(pluginId = 'acme.chat', hosts = ['chat.example.com']): BackendPluginLaunchSpec {
  return {
    pluginId,
    packageVersion: '1.0.0',
    packageDir: `/plugins/${pluginId}`,
    entryFile: 'bin/server',
    protocolVersion: 1,
    activation: 'startup',
    approvedMethods: ['channel.start', 'channel.stop', 'channel.send'],
    approvedEvents: ['channel.inbound', 'channel.status'],
    thirdParty: {
      name: 'Acme Chat',
      system: [],
      channelAdapters: [{
        id: 'acme',
        displayName: 'Acme Chat',
        hosts,
        credential: { fields: [{ key: 'token', label: 'Bot token', secret: true }, { key: 'server', label: 'Server' }] },
      }],
    },
  }
}

class Fake {
  activations: BackendPluginLaunchSpec[] = [activation()]
  posts: [string, Record<string, unknown>][] = []
  calls: [string, string, JsonValue][] = []
  binds = 0
  unbinds: string[] = []
  listeners = new Map<string, (payload: JsonValue) => void>()
  settle: ((result: BackendPluginSubscriptionResult) => void)[] = []
  failCall: string | null = null
  live: string[] | null = null
  initiators: unknown[] = []

  deps(): ChannelBridgeDeps {
    return {
      activations: () => this.activations,
      bind: async () => `instance-${++this.binds}`,
      unbind: async (instanceId) => { this.unbinds.push(instanceId) },
      call: async (instanceId, name, args, options) => {
        this.calls.push([instanceId, name, args])
        this.initiators.push(options.initiator)
        if (this.failCall === name) throw new Error(`refused ${TOKEN}`)
        return name === 'channel.send' ? { messageId: 'm1' } : null
      },
      subscribe: async (_instanceId, event, listener) => {
        this.listeners.set(event, listener)
        let resolve!: (result: BackendPluginSubscriptionResult) => void
        const settled = new Promise<BackendPluginSubscriptionResult>((done) => { resolve = done })
        this.settle.push(resolve)
        return {
          subscriptionId: event,
          acknowledged: Promise.resolve(),
          settled,
          dispose: () => resolve({ reason: 'cancelled' }),
        }
      },
      post: async (type, payload) => {
        this.posts.push([type, payload])
        return type === CHANNEL_BRIDGE_ADAPTERS && this.live ? { ok: true, live: this.live } : { ok: true }
      },
    }
  }

  result(): Record<string, unknown> {
    const last = [...this.posts].reverse().find(([type]) => type === CHANNEL_BRIDGE_RESULT)
    return (last?.[1].response ?? {}) as Record<string, unknown>
  }
}

function start(ref = REF, over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    request_id: `r-${ref}`, op: 'start', ref, platform: 'ext.acme.chat.acme', plugin_id: 'acme.chat',
    plugin_version: '1.0.0', adapter_id: 'acme', account: 'default', config: { server: 'https://x' },
    secret: { token: TOKEN }, ...over,
  }
}

async function started(): Promise<{ fake: Fake; bridge: ChannelBridge }> {
  const fake = new Fake()
  const bridge = new ChannelBridge(fake.deps())
  await bridge.handleRequest(start())
  expect(fake.result()).toEqual({ ok: true })
  return { fake, bridge }
}

describe('ChannelBridge', () => {
  it('announces the adapters of registered packages only', async () => {
    const fake = new Fake()
    fake.activations.push({ ...activation('acme.other'), thirdParty: undefined })
    await new ChannelBridge(fake.deps()).announce()
    const [type, payload] = fake.posts[0]
    expect(type).toBe(CHANNEL_BRIDGE_ADAPTERS)
    expect(payload.adapters).toEqual([{
      plugin_id: 'acme.chat', plugin_version: '1.0.0', adapter_id: 'acme', display_name: 'Acme Chat',
      text_limit: 4000, edit: false, typing: false, hosts: ['chat.example.com'],
      fields: [
        { key: 'token', label: 'Bot token', secret: true, optional: false },
        { key: 'server', label: 'Server', secret: false, optional: false },
      ],
    }])
  })

  it('starts a bot without handing the package its secret', async () => {
    const { fake } = await started()
    expect(fake.calls).toEqual([['instance-1', 'channel.start', {
      ref: REF, adapterId: 'acme', account: 'default', config: { server: 'https://x' },
    }]])
    expect(JSON.stringify(fake.calls)).not.toContain(TOKEN)
    expect(fake.initiators[0]).toBe(CHANNEL_BRIDGE_INITIATOR)
    expect([...fake.listeners.keys()]).toEqual(['channel.inbound', 'channel.status'])
  })

  it('refuses a start for a package that is not registered, or a secret in config', async () => {
    const fake = new Fake()
    const bridge = new ChannelBridge(fake.deps())
    await bridge.handleRequest(start(REF, { plugin_version: '2.0.0' }))
    expect(fake.result()).toMatchObject({ ok: false })
    await bridge.handleRequest(start(REF, { config: { token: TOKEN } }))
    expect(fake.result()).toEqual({ ok: false, error: 'malformed channel start' })
    await bridge.handleRequest(start(REF, { platform: 'telegram' }))
    expect(fake.result()).toEqual({ ok: false, error: 'malformed channel start' })
    expect(fake.binds).toBe(0)
  })

  it('redacts the secret from a refused start and drops the binding', async () => {
    const fake = new Fake()
    fake.failCall = 'channel.start'
    const bridge = new ChannelBridge(fake.deps())
    await bridge.handleRequest(start())
    const answer = fake.result()
    expect(answer.ok).toBe(false)
    expect(String(answer.error)).not.toContain(TOKEN)
    expect(fake.unbinds).toEqual(['instance-1'])
    expect(bridge.resolveCredentials({ pluginId: 'acme.chat', kind: 'fetch', initialUrl: 'https://chat.example.com/', crossOriginRedirect: false, url: `https://chat.example.com/{{secret.${REF}.token}}`, headers: {} }))
      .toHaveProperty('refuse')
  })

  it('fills a credential slot only for its own bot and its declared hosts', async () => {
    const { bridge } = await started()
    const slot = `{{secret.${REF}.token}}`
    expect(bridge.resolveCredentials({
      pluginId: 'acme.chat', kind: 'fetch', initialUrl: 'https://chat.example.com/', crossOriginRedirect: false, url: `https://chat.example.com/bot${slot}/getUpdates`,
      headers: { authorization: `Bearer ${slot}` }, body: `{"t":"${slot}"}`,
    })).toEqual({
      url: `https://chat.example.com/bot${TOKEN}/getUpdates`,
      headers: { authorization: `Bearer ${TOKEN}` },
      body: `{"t":"${TOKEN}"}`,
      redact: [TOKEN],
    })
    // Another host (a redirect hop included), another plugin, an unknown ref or key.
    for (const input of [
      { pluginId: 'acme.chat', url: `https://evil.example.net/${slot}` },
      { pluginId: 'acme.other', url: `https://chat.example.com/${slot}` },
      { pluginId: 'acme.chat', url: `https://chat.example.com/{{secret.${OTHER_REF}.token}}` },
      { pluginId: 'acme.chat', url: `https://chat.example.com/{{secret.${REF}.server}}` },
      { pluginId: 'acme.chat', url: 'https://chat.example.com/{{secret.token}}' },
    ]) {
      expect(bridge.resolveCredentials({ ...input, kind: 'fetch', initialUrl: 'https://chat.example.com/', crossOriginRedirect: false, headers: {} })).toHaveProperty('refuse')
    }
    // A slot header left on a hop to another origin is refused (the Host drops them first).
    expect(bridge.resolveCredentials({
      pluginId: 'acme.chat', kind: 'fetch', url: 'https://chat.example.com/next', initialUrl: 'https://chat.example.com/',
      crossOriginRedirect: true, headers: { authorization: `Bearer ${slot}` },
    })).toHaveProperty('refuse')
    expect(bridge.resolveCredentials({
      pluginId: 'acme.chat', kind: 'fetch', url: 'https://chat.example.com/next', initialUrl: 'https://chat.example.com/',
      crossOriginRedirect: true, headers: {}, body: `{"t":"${slot}"}`,
    })).toHaveProperty('refuse')
    expect(bridge.resolveCredentials({
      pluginId: 'acme.chat', kind: 'fetch', url: `https://chat.example.com/bot${slot}/x`, initialUrl: 'https://chat.example.com/',
      crossOriginRedirect: true, headers: {},
    })).toHaveProperty('refuse')
    // No slot: the request is unchanged, the bot's secret still redacted.
    expect(bridge.resolveCredentials({ pluginId: 'acme.chat', kind: 'fetch', initialUrl: 'https://chat.example.com/', crossOriginRedirect: false, url: 'https://chat.example.com/', headers: {} }))
      .toEqual({ url: 'https://chat.example.com/', headers: {}, redact: [TOKEN] })
  })

  it('relays events of its own bots only', async () => {
    const { fake } = await started()
    const message = { chatId: 'c1', senderId: 'u1', senderName: 'bob', text: 'hi', messageId: '1', isDirect: true }
    fake.listeners.get('channel.inbound')!({ ref: REF, message })
    fake.listeners.get('channel.inbound')!({ ref: OTHER_REF, message })
    fake.listeners.get('channel.status')!({ ref: REF, status: { connected: true } })
    fake.listeners.get('channel.status')!({ ref: REF, status: 'up' })
    await Promise.resolve()
    expect(fake.posts.filter(([type]) => type === CHANNEL_BRIDGE_INBOUND)).toEqual([[CHANNEL_BRIDGE_INBOUND, { ref: REF, message }]])
    expect(fake.posts.filter(([type]) => type === CHANNEL_BRIDGE_STATUS)).toEqual([[CHANNEL_BRIDGE_STATUS, { ref: REF, status: { connected: true } }]])
  })

  it('sends, and stops the binding with the last bot', async () => {
    const { fake, bridge } = await started()
    await bridge.handleRequest({ request_id: 's', op: 'send', ref: REF, chatId: 'c1', threadId: '', text: 'hello' })
    expect(fake.result()).toEqual({ ok: true, result: { messageId: 'm1' } })
    await bridge.handleRequest({ request_id: 'e', op: 'edit', ref: REF, chatId: 'c1', threadId: '', messageId: 'm1', text: 'x' })
    expect(fake.result()).toMatchObject({ ok: false })
    await bridge.handleRequest({ request_id: 'x', op: 'stop', ref: REF })
    expect(fake.calls.at(-1)?.[1]).toBe('channel.stop')
    expect(fake.unbinds).toEqual(['instance-1'])
    await bridge.handleRequest({ request_id: 's2', op: 'send', ref: REF, chatId: 'c1', threadId: '', text: 'hello' })
    expect(fake.result()).toEqual({ ok: false, error: 'this bot is not running' })
  })

  it('reports its bots failed when the backend goes away', async () => {
    const { fake, bridge } = await started()
    fake.settle[0]({ reason: 'backend-closed' })
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(fake.posts.at(-1)).toEqual([CHANNEL_BRIDGE_STATUS, {
      ref: REF, status: { connected: false, error: 'the Navide plugin backend stopped', fatal: true },
    }])
    expect(bridge.resolveCredentials({ pluginId: 'acme.chat', kind: 'fetch', initialUrl: 'https://chat.example.com/', crossOriginRedirect: false, url: 'https://chat.example.com/', headers: {} }))
      .toMatchObject({ redact: [] })
  })

  it('stops bots the Python backend no longer knows, and those of a package that left', async () => {
    const { fake, bridge } = await started()
    fake.live = []
    await bridge.announce()
    expect(fake.calls.at(-1)?.[1]).toBe('channel.stop')
    await bridge.handleRequest(start())
    fake.activations = []
    fake.live = null
    await bridge.announce()
    expect(fake.unbinds.length).toBe(2)
    expect((fake.posts.at(-1)?.[1] as { adapters: unknown[] }).adapters).toEqual([])
  })
})
