/**
 * Chat platforms a Navide plugin provides (`backend.channelAdapters`, API
 * 1.5.0 / Navide 0.2.53+), on the Host side.
 *
 * The Python channel manager owns everything a chat channel is: pairing,
 * bindings, the relay of permission prompts, Guard's external-source mark.
 * This module only carries its requests to the plugin's backend and the
 * backend's events back:
 *
 * - `announce()` tells Python which adapters the registered (installed and
 *   allowed) packages declare (`channels.bridge.adapters`).
 * - `handleRequest()` serves `channels.bridge.request` (start, stop, send,
 *   edit, typing) and answers with `channels.bridge.result`.
 * - One headless binding per package version keeps one subscription each to
 *   `channel.inbound` and `channel.status` open; their events go to Python as
 *   `channels.bridge.inbound` / `channels.bridge.status`, only for the bots
 *   this package was started for.
 * - `resolveCredentials` is the backend network port's credential resolver:
 *   `{{secret.<ref>.<key>}}` becomes the bot's secret, only for this package's
 *   own bots and only for the hosts that adapter declares; every secret of the
 *   package's bots is redacted from what the backend reads back. The secret
 *   values live here, in memory, for as long as the bot runs; the package
 *   never receives them.
 */
import type { PluginChannelAdapter } from '../../../packages/plugin-contracts/src/index'
import type { AuthenticatedInitiator } from './pluginCapabilityBroker'
import type { BackendNetworkCredentialResolver } from './pluginBackendNetwork'
import type {
  BackendPluginCallOptions,
  BackendPluginLaunchSpec,
  BackendPluginSubscription,
  BackendPluginSubscriptionOptions,
  JsonValue,
} from './pluginBackendSupervisor'

export const CHANNEL_BRIDGE_REQUEST = 'channels.bridge.request'
export const CHANNEL_BRIDGE_RESULT = 'channels.bridge.result'
export const CHANNEL_BRIDGE_ADAPTERS = 'channels.bridge.adapters'
export const CHANNEL_BRIDGE_INBOUND = 'channels.bridge.inbound'
export const CHANNEL_BRIDGE_STATUS = 'channels.bridge.status'

/** Who the plugin sees asking: the user, who set the bot up in Settings. */
export const CHANNEL_BRIDGE_INITIATOR: AuthenticatedInitiator = Object.freeze({ kind: 'user', id: 'host-channel-bridge' })

const START_TIMEOUT_MS = 90_000
const CALL_TIMEOUT_MS = 30_000
const STOP_TIMEOUT_MS = 8_000
const REF = /^[0-9a-f]{32}$/
const SLOT = /\{\{secret\.([^}]*)\}\}/g
const SLOT_PARTS = /^([0-9a-f]{32})\.([a-z][a-z0-9_]{0,31})$/
// A secret that goes into a URL must not change the URL's shape.
const URL_SAFE_SECRET = /^[A-Za-z0-9\-._~:+=!$&'()*,;]+$/
// eslint-disable-next-line no-control-regex
const HEADER_UNSAFE = /[\u0000-\u001f\u007f]/

export interface ChannelBridgeDeps {
  /** Registered package backends (installed and allowed). */
  activations(): readonly BackendPluginLaunchSpec[]
  /** Bind the package's backend without a workspace; resolves its instance id. */
  bind(activation: BackendPluginLaunchSpec): Promise<string>
  unbind(instanceId: string): Promise<void>
  call(instanceId: string, name: string, args: JsonValue, options: BackendPluginCallOptions): Promise<JsonValue>
  subscribe(
    instanceId: string,
    event: string,
    listener: (payload: JsonValue) => void,
    options: BackendPluginSubscriptionOptions,
  ): Promise<BackendPluginSubscription>
  /** One message to the Python backend: its answer's payload, or null when
   *  there is no Host session or no answer. */
  post(type: string, payload: Record<string, unknown>): Promise<unknown>
}

interface Bot {
  ref: string
  pluginId: string
  packageVersion: string
  adapterId: string
  hosts: ReadonlySet<string>
  secrets: Readonly<Record<string, string>>
}

interface Binding {
  pluginId: string
  packageVersion: string
  instanceId: string
  subscriptions: BackendPluginSubscription[]
  refs: Set<string>
  closed: boolean
}

type Answer = { ok: true; result?: Record<string, JsonValue> } | { ok: false; error: string }

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function stringMap(value: unknown, maxEntries = 16, maxLength = 4096): Record<string, string> | null {
  if (!isRecord(value)) return null
  const entries = Object.entries(value)
  if (entries.length > maxEntries) return null
  const out: Record<string, string> = {}
  for (const [key, item] of entries) {
    if (!/^[a-z][a-z0-9_]{0,31}$/.test(key) || typeof item !== 'string' || item.length > maxLength) return null
    out[key] = item
  }
  return out
}

function redactText(text: string, secrets: Iterable<string>): string {
  let out = text
  for (const secret of secrets) if (secret) out = out.split(secret).join('[redacted]')
  return out
}

function errorText(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  return 'the plugin did not answer'
}

/** The adapters a registered package declares, or none. */
export function declaredChannelAdapters(activation: BackendPluginLaunchSpec): readonly PluginChannelAdapter[] {
  return activation.thirdParty?.channelAdapters ?? []
}

export class ChannelBridge {
  private readonly bots = new Map<string, Bot>()
  private readonly bindings = new Map<string, Binding>()
  private readonly pendingBinds = new Map<string, Promise<Binding>>()

  constructor(private readonly deps: ChannelBridgeDeps) {}

  /** Tell Python which plugin adapters exist now. Bots of a package that is
   *  gone are forgotten here; Python stops them on this announcement. */
  async announce(): Promise<void> {
    const adapters: Record<string, unknown>[] = []
    const live = new Set<string>()
    for (const activation of this.deps.activations()) {
      for (const adapter of declaredChannelAdapters(activation)) {
        live.add(`${activation.pluginId}\u0000${activation.packageVersion}`)
        adapters.push({
          plugin_id: activation.pluginId,
          plugin_version: activation.packageVersion,
          adapter_id: adapter.id,
          display_name: adapter.displayName,
          text_limit: adapter.textLimit ?? 4000,
          edit: adapter.capabilities?.edit === true,
          typing: adapter.capabilities?.typing === true,
          hosts: [...adapter.hosts],
          fields: adapter.credential.fields.map((field) => ({
            key: field.key,
            label: field.label,
            secret: field.secret === true,
            optional: field.optional === true,
          })),
        })
      }
    }
    for (const [key, binding] of this.bindings) {
      if (!live.has(key)) void this.close(binding)
    }
    for (const bot of [...this.bots.values()]) {
      if (!live.has(`${bot.pluginId}\u0000${bot.packageVersion}`)) this.bots.delete(bot.ref)
    }
    const before = new Set(this.bots.keys())
    const answer = await this.deps.post(CHANNEL_BRIDGE_ADAPTERS, { adapters }).catch(() => null)
    const running = isRecord(answer) && Array.isArray(answer.live) ? new Set(answer.live) : null
    if (!running) return
    for (const ref of before) {
      if (!running.has(ref) && this.bots.has(ref)) await this.stop({ ref })
    }
  }

  /** Serve one `channels.bridge.request` and post its result. */
  async handleRequest(payload: unknown): Promise<void> {
    if (!isRecord(payload) || typeof payload.request_id !== 'string' || payload.request_id.length > 128) return
    const requestId = payload.request_id
    let answer: Answer
    try {
      answer = await this.serve(payload)
    } catch (error) {
      answer = { ok: false, error: errorText(error) }
    }
    if (!answer.ok) {
      const bot = typeof payload.ref === 'string' ? this.bots.get(payload.ref) : undefined
      const secrets = [
        ...Object.values(bot?.secrets ?? {}),
        ...Object.values(stringMap(payload.secret) ?? {}),
      ]
      answer = { ok: false, error: redactText(answer.error, secrets).slice(0, 500) }
    }
    await this.deps.post(CHANNEL_BRIDGE_RESULT, { request_id: requestId, response: answer }).catch(() => null)
  }

  /** The backend network port's credential resolver (see the module comment). */
  readonly resolveCredentials: BackendNetworkCredentialResolver = (input) => {
    const redact = [...this.bots.values()]
      .filter((bot) => bot.pluginId === input.pluginId)
      .flatMap((bot) => Object.values(bot.secrets))
      .filter((secret) => secret.length > 0)
    let host: string
    try {
      host = new URL(input.url).hostname.toLowerCase()
    } catch {
      return { refuse: 'the request URL is invalid' }
    }
    // A credential never follows a redirect to another origin: the Host
    // already drops slot-bearing headers there, and a slot still in the URL,
    // a header or a body a 307/308 resends is refused, never filled.
    if (
      input.crossOriginRedirect &&
      [input.url, ...Object.values(input.headers), input.body ?? ''].some((value) => value.includes('{{secret.'))
    ) {
      return { refuse: 'a credential is not sent on a redirect to another origin' }
    }
    let refusal: string | null = null
    const fill = (text: string, where: 'url' | 'header' | 'body'): string => text.replace(SLOT, (_slot, inner: string) => {
      if (refusal) return ''
      const parts = SLOT_PARTS.exec(inner)
      const bot = parts ? this.bots.get(parts[1]) : undefined
      if (!parts || !bot || bot.pluginId !== input.pluginId) {
        refusal = 'a credential slot names no running bot of this plugin'
        return ''
      }
      const value = bot.secrets[parts[2]]
      if (value === undefined || value.length === 0) {
        refusal = `a credential slot names a field this bot has no secret for (${parts[2]})`
        return ''
      }
      if (!bot.hosts.has(host)) {
        refusal = `this bot's credential may be sent only to ${[...bot.hosts].join(', ')}`
        return ''
      }
      if (where === 'url' && !URL_SAFE_SECRET.test(value)) {
        refusal = 'this credential cannot be placed in a URL; send it in a header'
        return ''
      }
      if (where === 'header' && HEADER_UNSAFE.test(value)) {
        refusal = 'this credential cannot be placed in a header'
        return ''
      }
      return value
    })
    const url = fill(input.url, 'url')
    const headers: Record<string, string> = {}
    for (const [name, value] of Object.entries(input.headers)) headers[name] = fill(value, 'header')
    const body = input.body === undefined ? undefined : fill(input.body, 'body')
    if (refusal) return { refuse: refusal }
    return { url, headers, ...(body === undefined ? {} : { body }), redact }
  }

  /** Drop every binding and bot (Host shutdown or a lost backend session). */
  async reset(): Promise<void> {
    this.bots.clear()
    await Promise.all([...this.bindings.values()].map((binding) => this.close(binding)))
  }

  private async serve(payload: Record<string, unknown>): Promise<Answer> {
    switch (payload.op) {
      case 'start': return await this.start(payload)
      case 'stop': return await this.stop(payload)
      case 'send': return await this.forward(payload, 'channel.send', ['chatId', 'threadId', 'text'])
      case 'edit': return await this.forward(payload, 'channel.edit', ['chatId', 'threadId', 'messageId', 'text'], 'edit')
      case 'typing': return await this.forward(payload, 'channel.typing', ['chatId', 'threadId'], 'typing')
      default: return { ok: false, error: 'unknown channel bridge operation' }
    }
  }

  private async start(payload: Record<string, unknown>): Promise<Answer> {
    const { ref, plugin_id: pluginId, plugin_version: packageVersion, adapter_id: adapterId, platform, account } = payload
    const config = stringMap(payload.config)
    const secret = stringMap(payload.secret)
    if (
      typeof ref !== 'string' || !REF.test(ref) || typeof pluginId !== 'string' || typeof packageVersion !== 'string' ||
      typeof adapterId !== 'string' || typeof account !== 'string' || account.length > 128 || !config || !secret ||
      platform !== `ext.${pluginId}.${adapterId}`
    ) return { ok: false, error: 'malformed channel start' }
    const activation = this.deps.activations().find((entry) => (
      entry.pluginId === pluginId && entry.packageVersion === packageVersion
    ))
    const adapter = activation ? declaredChannelAdapters(activation).find((entry) => entry.id === adapterId) : undefined
    if (!activation || !adapter) {
      return { ok: false, error: `the Navide plugin ${pluginId} ${packageVersion} is not installed, or its native backend has not been allowed` }
    }
    const secretKeys = new Set(adapter.credential.fields.filter((field) => field.secret === true).map((field) => field.key))
    if (Object.keys(secret).some((key) => !secretKeys.has(key)) || Object.keys(config).some((key) => secretKeys.has(key))) {
      return { ok: false, error: 'malformed channel start' }
    }
    if (this.bots.has(ref)) await this.stop({ ref })
    this.bots.set(ref, {
      ref,
      pluginId,
      packageVersion,
      adapterId,
      hosts: new Set(adapter.hosts.map((host) => host.toLowerCase())),
      secrets: Object.freeze({ ...secret }),
    })
    try {
      const binding = await this.binding(activation)
      binding.refs.add(ref)
      await this.deps.call(binding.instanceId, 'channel.start', { ref, adapterId, account, config }, {
        initiator: CHANNEL_BRIDGE_INITIATOR,
        timeoutMs: START_TIMEOUT_MS,
      })
      return { ok: true }
    } catch (error) {
      const answer: Answer = { ok: false, error: errorText(error) }
      await this.forget(ref)
      return answer
    }
  }

  private async stop(payload: Record<string, unknown>): Promise<Answer> {
    const ref = payload.ref
    if (typeof ref !== 'string') return { ok: false, error: 'malformed channel stop' }
    const bot = this.bots.get(ref)
    if (!bot) return { ok: true }
    const binding = this.bindings.get(`${bot.pluginId}\u0000${bot.packageVersion}`)
    if (binding && !binding.closed) {
      await this.deps.call(binding.instanceId, 'channel.stop', { ref }, {
        initiator: CHANNEL_BRIDGE_INITIATOR,
        timeoutMs: STOP_TIMEOUT_MS,
      }).catch(() => undefined)
    }
    await this.forget(ref)
    return { ok: true }
  }

  private async forward(
    payload: Record<string, unknown>,
    method: string,
    keys: readonly string[],
    capability?: 'edit' | 'typing',
  ): Promise<Answer> {
    const bot = typeof payload.ref === 'string' ? this.bots.get(payload.ref) : undefined
    const binding = bot ? this.bindings.get(`${bot.pluginId}\u0000${bot.packageVersion}`) : undefined
    if (!bot || !binding || binding.closed) return { ok: false, error: 'this bot is not running' }
    if (capability) {
      const activation = this.deps.activations().find((entry) => (
        entry.pluginId === bot.pluginId && entry.packageVersion === bot.packageVersion
      ))
      const adapter = activation ? declaredChannelAdapters(activation).find((entry) => entry.id === bot.adapterId) : undefined
      if (adapter?.capabilities?.[capability] !== true) return { ok: false, error: `this platform does not ${capability}` }
    }
    const args: Record<string, JsonValue> = { ref: bot.ref }
    for (const key of keys) {
      const value = payload[key]
      if (typeof value !== 'string' || value.length > 40_000) return { ok: false, error: `malformed channel ${String(payload.op)}` }
      args[key] = value
    }
    const result = await this.deps.call(binding.instanceId, method, args, {
      initiator: CHANNEL_BRIDGE_INITIATOR,
      timeoutMs: CALL_TIMEOUT_MS,
    })
    if (method !== 'channel.send') return { ok: true }
    const messageId = isRecord(result) && typeof result.messageId === 'string' ? result.messageId.slice(0, 256) : ''
    return { ok: true, result: { messageId } }
  }

  private async forget(ref: string): Promise<void> {
    const bot = this.bots.get(ref)
    this.bots.delete(ref)
    if (!bot) return
    const binding = this.bindings.get(`${bot.pluginId}\u0000${bot.packageVersion}`)
    if (!binding) return
    binding.refs.delete(ref)
    if (binding.refs.size === 0) await this.close(binding)
  }

  private binding(activation: BackendPluginLaunchSpec): Promise<Binding> {
    const key = `${activation.pluginId}\u0000${activation.packageVersion}`
    const existing = this.bindings.get(key)
    if (existing && !existing.closed) return Promise.resolve(existing)
    const pending = this.pendingBinds.get(key)
    if (pending) return pending
    const task = (async (): Promise<Binding> => {
      const instanceId = await this.deps.bind(activation)
      const binding: Binding = {
        pluginId: activation.pluginId,
        packageVersion: activation.packageVersion,
        instanceId,
        subscriptions: [],
        refs: new Set(),
        closed: false,
      }
      try {
        for (const [event, type] of [['channel.inbound', CHANNEL_BRIDGE_INBOUND], ['channel.status', CHANNEL_BRIDGE_STATUS]] as const) {
          const subscription = await this.deps.subscribe(instanceId, event, (data) => this.relay(binding, type, data), {
            initiator: CHANNEL_BRIDGE_INITIATOR,
          })
          binding.subscriptions.push(subscription)
          void subscription.settled.then(() => this.lost(binding))
        }
        await Promise.all(binding.subscriptions.map((subscription) => subscription.acknowledged))
      } catch (error) {
        await this.close(binding)
        throw error
      }
      this.bindings.set(key, binding)
      return binding
    })()
    this.pendingBinds.set(key, task)
    void task.then(
      () => { if (this.pendingBinds.get(key) === task) this.pendingBinds.delete(key) },
      () => { if (this.pendingBinds.get(key) === task) this.pendingBinds.delete(key) },
    )
    return task
  }

  /** An event of a bot this binding was started for goes to Python as is;
   *  Python checks every field. Anything else is dropped. */
  private relay(binding: Binding, type: string, data: JsonValue): void {
    if (binding.closed || !isRecord(data) || typeof data.ref !== 'string' || !binding.refs.has(data.ref)) return
    const body = type === CHANNEL_BRIDGE_INBOUND ? data.message : data.status
    if (!isRecord(body)) return
    void this.deps.post(type, type === CHANNEL_BRIDGE_INBOUND
      ? { ref: data.ref, message: body }
      : { ref: data.ref, status: body }).catch(() => null)
  }

  /** The backend went away under running bots: Python shows them as failed. */
  private lost(binding: Binding): void {
    if (binding.closed) return
    const refs = [...binding.refs]
    void this.close(binding)
    for (const ref of refs) {
      this.bots.delete(ref)
      void this.deps.post(CHANNEL_BRIDGE_STATUS, {
        ref,
        status: { connected: false, error: 'the Navide plugin backend stopped', fatal: true },
      }).catch(() => null)
    }
  }

  private async close(binding: Binding): Promise<void> {
    if (binding.closed) return
    binding.closed = true
    const key = `${binding.pluginId}\u0000${binding.packageVersion}`
    if (this.bindings.get(key) === binding) this.bindings.delete(key)
    for (const subscription of binding.subscriptions) subscription.dispose('cancelled')
    await this.deps.unbind(binding.instanceId).catch(() => undefined)
  }
}
