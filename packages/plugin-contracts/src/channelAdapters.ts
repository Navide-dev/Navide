/**
 * `backend.channelAdapters` (API 1.5.0 / Navide 0.2.53+): chat platforms a
 * package's native backend speaks, carried into Navide's chat channels
 * (Settings → Channels) next to the built-in ones.
 *
 * The Host calls the backend; the backend never calls a channel port:
 *
 * - `channel.start` `{ ref, adapterId, account, config }` — begin receiving for
 *   one bot. `ref` is an opaque handle that names the bot from then on; the
 *   bot's secret credential fields never reach the package. Its network
 *   requests (the `network` bridge port) put `{{secret.<ref>.<key>}}` where a
 *   credential goes, and the Host substitutes it only for the hosts this
 *   adapter declares.
 * - `channel.stop` `{ ref }`.
 * - `channel.send` `{ ref, chatId, threadId, text }` → `{ messageId }`;
 *   `channel.edit` `{ ref, chatId, threadId, messageId, text }` and
 *   `channel.typing` `{ ref, chatId, threadId }` when the adapter declares them.
 * - The Host keeps one subscription open to the events `channel.inbound`
 *   `{ ref, message }` and `channel.status` `{ ref, status }`; receive loops
 *   (long polling, outbound WebSocket) run inside it.
 *
 * Only platforms the backend reaches itself are covered. A platform that
 * pushes to a public URL (webhook: LINE, WhatsApp Cloud API) is not, in this
 * version.
 */

export const CHANNEL_ADAPTERS_MAX = 4
export const CHANNEL_ADAPTER_FIELDS_MAX = 8
export const CHANNEL_TEXT_LIMIT_DEFAULT = 4000
export const CHANNEL_TEXT_LIMIT_MIN = 200
export const CHANNEL_TEXT_LIMIT_MAX = 65536

export const CHANNEL_METHODS = {
  start: 'channel.start',
  stop: 'channel.stop',
  send: 'channel.send',
  edit: 'channel.edit',
  typing: 'channel.typing',
} as const
export const CHANNEL_EVENTS = { inbound: 'channel.inbound', status: 'channel.status' } as const
export const CHANNEL_REQUIRED_METHODS = [CHANNEL_METHODS.start, CHANNEL_METHODS.stop, CHANNEL_METHODS.send] as const
export const CHANNEL_REQUIRED_EVENTS = [CHANNEL_EVENTS.inbound, CHANNEL_EVENTS.status] as const

export const CHANNEL_ADAPTER_ID = /^[a-z][a-z0-9-]{0,31}$/
export const CHANNEL_FIELD_KEY = /^[a-z][a-z0-9_]{0,31}$/
/** Keys the Host keeps for itself in a bot's configuration. */
export const CHANNEL_RESERVED_FIELD_KEYS: readonly string[] = ['account', 'name', 'secret_hint']
// No control, bidi or zero-width characters, no markup: shown in Settings and
// on the install card.
// eslint-disable-next-line no-control-regex
const DISPLAY_TEXT = /^[^\u0000-\u001f\u007f-\u009f​-‏‪-‮⁦-⁩<>]+$/

export interface PluginChannelField {
  key: string
  label: string
  /** Kept by Navide (the credential vault, then Host memory); the package never receives it. */
  secret?: boolean
  optional?: boolean
}

export interface PluginChannelAdapter {
  id: string
  displayName: string
  /** Hosts this adapter's credential may be sent to; each listed in `permissions.network.hosts`. */
  hosts: string[]
  textLimit?: number
  capabilities?: { edit?: boolean; typing?: boolean }
  credential: { fields: PluginChannelField[] }
}

type Fail = (message: string) => never

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function onlyKeys(value: Record<string, unknown>, keys: readonly string[], label: string, fail: Fail): void {
  const extra = Object.keys(value).find((key) => !keys.includes(key))
  if (extra !== undefined) fail(`${label} has unknown key ${JSON.stringify(extra)}`)
}

function displayText(value: unknown, max: number, label: string, fail: Fail): string {
  if (typeof value !== 'string' || value.trim().length === 0 || value.length > max || !DISPLAY_TEXT.test(value)) {
    fail(`${label} must be 1-${max} characters of plain text`)
  }
  return value as string
}

/**
 * Parse `backend.channelAdapters` against the rest of the manifest: the
 * methods and events it needs in `backend`, and each host in
 * `permissions.network.hosts` (written the same way, no wildcard) with
 * `permissions.network.backend: true`. Returns copies.
 */
export function parseChannelAdapters(
  value: unknown,
  context: { methods?: readonly string[]; events?: readonly string[]; networkHosts?: readonly string[]; networkBackend: boolean },
  fail: Fail,
): PluginChannelAdapter[] {
  const label = 'manifest backend.channelAdapters'
  if (!Array.isArray(value) || value.length === 0 || value.length > CHANNEL_ADAPTERS_MAX) {
    fail(`${label} must contain 1-${CHANNEL_ADAPTERS_MAX} adapter(s)`)
  }
  if (!context.networkBackend) fail(`${label} needs permissions.network.backend: true`)
  const methods = new Set(context.methods ?? [])
  const events = new Set(context.events ?? [])
  for (const method of CHANNEL_REQUIRED_METHODS) {
    if (!methods.has(method)) fail(`${label} needs ${JSON.stringify(method)} in backend.methods`)
  }
  for (const event of CHANNEL_REQUIRED_EVENTS) {
    if (!events.has(event)) fail(`${label} needs ${JSON.stringify(event)} in backend.events`)
  }
  const declaredHosts = new Set(context.networkHosts ?? [])
  const ids = new Set<string>()
  return (value as unknown[]).map((raw, index) => {
    const at = `${label}[${index}]`
    if (!isRecord(raw)) fail(`${at} must be an object`)
    const entry = raw as Record<string, unknown>
    onlyKeys(entry, ['id', 'displayName', 'hosts', 'textLimit', 'capabilities', 'credential'], at, fail)
    const id = entry.id
    if (typeof id !== 'string' || !CHANNEL_ADAPTER_ID.test(id)) fail(`${at}.id must match ${CHANNEL_ADAPTER_ID.source}`)
    if (ids.has(id as string)) fail(`${at}.id ${JSON.stringify(id)} is repeated`)
    ids.add(id as string)
    const displayName = displayText(entry.displayName, 40, `${at}.displayName`, fail)
    if (!Array.isArray(entry.hosts) || entry.hosts.length === 0 || entry.hosts.length > 8) {
      fail(`${at}.hosts must list 1-8 host(s)`)
    }
    const hosts = (entry.hosts as unknown[]).map((host, hostIndex) => {
      if (typeof host !== 'string' || host.includes('*') || !declaredHosts.has(host)) {
        fail(`${at}.hosts[${hostIndex}] must be a host listed as written in permissions.network.hosts (no wildcard)`)
      }
      return host as string
    })
    if (new Set(hosts).size !== hosts.length) fail(`${at}.hosts must not repeat a host`)
    let textLimit: number | undefined
    if (entry.textLimit !== undefined) {
      const limit = entry.textLimit
      if (typeof limit !== 'number' || !Number.isInteger(limit) || limit < CHANNEL_TEXT_LIMIT_MIN || limit > CHANNEL_TEXT_LIMIT_MAX) {
        fail(`${at}.textLimit must be an integer from ${CHANNEL_TEXT_LIMIT_MIN} to ${CHANNEL_TEXT_LIMIT_MAX}`)
      }
      textLimit = limit as number
    }
    let capabilities: PluginChannelAdapter['capabilities']
    if (entry.capabilities !== undefined) {
      if (!isRecord(entry.capabilities)) fail(`${at}.capabilities must be an object`)
      const caps = entry.capabilities as Record<string, unknown>
      onlyKeys(caps, ['edit', 'typing'], `${at}.capabilities`, fail)
      for (const [key, method] of [['edit', CHANNEL_METHODS.edit], ['typing', CHANNEL_METHODS.typing]] as const) {
        if (caps[key] !== undefined && typeof caps[key] !== 'boolean') fail(`${at}.capabilities.${key} must be a boolean`)
        if (caps[key] === true && !methods.has(method)) fail(`${at}.capabilities.${key} needs ${JSON.stringify(method)} in backend.methods`)
      }
      capabilities = {
        ...(caps.edit !== undefined ? { edit: caps.edit as boolean } : {}),
        ...(caps.typing !== undefined ? { typing: caps.typing as boolean } : {}),
      }
    }
    if (!isRecord(entry.credential)) fail(`${at}.credential must be an object`)
    const credential = entry.credential as Record<string, unknown>
    onlyKeys(credential, ['fields'], `${at}.credential`, fail)
    if (!Array.isArray(credential.fields) || credential.fields.length === 0 || credential.fields.length > CHANNEL_ADAPTER_FIELDS_MAX) {
      fail(`${at}.credential.fields must contain 1-${CHANNEL_ADAPTER_FIELDS_MAX} field(s)`)
    }
    const keys = new Set<string>()
    const fields = (credential.fields as unknown[]).map((rawField, fieldIndex) => {
      const fieldAt = `${at}.credential.fields[${fieldIndex}]`
      if (!isRecord(rawField)) fail(`${fieldAt} must be an object`)
      const field = rawField as Record<string, unknown>
      onlyKeys(field, ['key', 'label', 'secret', 'optional'], fieldAt, fail)
      const key = field.key
      if (typeof key !== 'string' || !CHANNEL_FIELD_KEY.test(key) || CHANNEL_RESERVED_FIELD_KEYS.includes(key)) {
        fail(`${fieldAt}.key must match ${CHANNEL_FIELD_KEY.source} and not be ${CHANNEL_RESERVED_FIELD_KEYS.join(', ')}`)
      }
      if (keys.has(key as string)) fail(`${fieldAt}.key ${JSON.stringify(key)} is repeated`)
      keys.add(key as string)
      for (const flag of ['secret', 'optional'] as const) {
        if (field[flag] !== undefined && typeof field[flag] !== 'boolean') fail(`${fieldAt}.${flag} must be a boolean`)
      }
      return {
        key: key as string,
        label: displayText(field.label, 60, `${fieldAt}.label`, fail),
        ...(field.secret !== undefined ? { secret: field.secret as boolean } : {}),
        ...(field.optional !== undefined ? { optional: field.optional as boolean } : {}),
      }
    })
    return {
      id: id as string,
      displayName,
      hosts,
      ...(textLimit !== undefined ? { textLimit } : {}),
      ...(capabilities !== undefined ? { capabilities } : {}),
      credential: { fields },
    }
  })
}
