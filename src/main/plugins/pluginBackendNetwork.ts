/**
 * Backend network (C2, API 1.5.0 / Navide 0.2.53+): the Host's `network`
 * bridge port for a third-party backend whose manifest declares
 * `permissions.network.backend: true`.
 *
 * The sandbox never opens (TA-1 option B): Seatbelt cannot allow a hostname
 * and bubblewrap's network is all or nothing, so the Host performs the
 * request itself after checking the URL's host against
 * `permissions.network.hosts`. One mechanism serves every platform.
 *
 * - `fetch`: one HTTP(S) request; every redirect hop is checked again.
 * - `websocket_open` (a long-lived request, like a filesystem `watch`),
 *   `websocket_send`, `websocket_close`: one outbound WebSocket whose messages
 *   are pushed back to the origin as `network.websocket.*` events. Cancelling
 *   the open request (its origin ended, the plugin stopped) closes the socket.
 *
 * A declared DNS name is connected to only through addresses the Host's own
 * lookup returned and checked (no second resolution, so DNS rebinding cannot
 * swap in another address); loopback, link-local, unspecified and multicast
 * addresses are refused for it, because the disclosure names a public host.
 * Only a declared `localhost` or IPv4 literal reaches a local address, and an
 * IP literal in a URL (which Node connects to without any lookup) is checked
 * the same way. Link-local and cloud metadata addresses are refused even when
 * declared. Private LAN ranges are allowed as declared (an intranet API is a
 * legitimate target). IPv6 forms that embed an IPv4 address (mapped,
 * compatible, NAT64 64:ff9b::/96) are judged as that IPv4 address.
 *
 * Credential slots: a URL path or query, header value or body may carry
 * `{{secret.<key>}}`. Only a resolver the Host registered (C3's channel
 * bridge) replaces them, and the secret values it names are redacted from
 * everything returned, in their plain, lowercased and percent-encoded forms.
 * With no resolver a slot is refused. The declaration is checked on the URL
 * before replacement, and a resolver may not change its scheme, host or port.
 * Activity rows and error messages carry that host only, never a URL, path or
 * header.
 *
 * Load: at most the user's request limit of fetches of one plugin run at once
 * (default 64, or none); more wait their turn (none is refused). A WebSocket whose events the backend
 * reads slower than they arrive is paused until the backlog drains.
 */

import { lookup as dnsLookup, type LookupAddress } from 'node:dns'
import { request as httpRequest, type IncomingMessage, type OutgoingHttpHeaders } from 'node:http'
import { request as httpsRequest } from 'node:https'
import { BlockList, isIP, type LookupFunction } from 'node:net'
import { randomUUID } from 'node:crypto'
import { createBrotliDecompress, createGunzip, createInflate } from 'node:zlib'
import type { Readable } from 'node:stream'
import { WebSocket } from 'ws'
import { networkHostMatches } from '../../shared/pluginDisclosureScan'
import { PlansBridgeError, type PlansBridgeContext } from './plansBridge'
import type { JsonValue } from './pluginBackendSupervisor'
import { pluginLimits } from './pluginLimitSettings'
import { MB } from '../../shared/limitSettings'

export const BACKEND_NETWORK_OPERATIONS = ['fetch', 'websocket_open', 'websocket_send', 'websocket_close'] as const
/** Raw response body bytes a `fetch` returns in its answer; the rest is cut
 *  (`truncated`). With `streamBody` the body comes as events instead, up to
 *  the user's response limit (default 16 MB). */
export const BACKEND_FETCH_MAX_BODY_BYTES = 128 * 1024
/** The encoded `fetch` result must stay under the bridge's 192 KiB result cap. */
const FETCH_RESULT_BUDGET_BYTES = 180 * 1024
export const BACKEND_FETCH_DEFAULT_TIMEOUT_MS = 20_000
/** The longest `timeoutMs` when the user set no limit (what a timer holds). */
const FETCH_TIMEOUT_CEILING_MS = 2 ** 31 - 1
export const BACKEND_FETCH_MAX_REDIRECTS = 5
/** One WebSocket message, reassembled; larger closes the socket with 1009. */
export const BACKEND_WEBSOCKET_MAX_MESSAGE_BYTES = 16 * 1024 * 1024
/** Raw bytes per `network.websocket.message` event, sent base64-encoded. */
export const BACKEND_WEBSOCKET_CHUNK_BYTES = 32 * 1024
/** What a backend may use, from Settings → General → Resource limits
 *  (plan_054cc6 B11); null is no limit. Only amounts: which hosts may be
 *  reached, and the user's consent, are checked the same whatever they are. */
export interface BackendNetworkLimits {
  /** Largest `timeoutMs`. Default 120 s. */
  timeoutMs: number | null
  /** Fetches of one plugin that run at once; further ones wait, none is refused. Default 64. */
  requests: number | null
  /** Open WebSockets of one plugin. Default 64. */
  webSockets: number | null
  /** Largest body a `streamBody` fetch delivers. Default 16 MB. */
  responseBytes: number | null
}

export function backendNetworkLimits(): BackendNetworkLimits {
  const limits = pluginLimits()
  return {
    timeoutMs: limits.networkTimeoutSeconds === null ? null : limits.networkTimeoutSeconds * 1000,
    requests: limits.networkRequests,
    webSockets: limits.networkWebSockets,
    responseBytes: limits.networkResponseMb === null ? null : limits.networkResponseMb * MB,
  }
}
/** Queued Host event bytes of the backend above which its WebSockets pause reading. */
export const BACKEND_WEBSOCKET_BACKPRESSURE_BYTES = 1024 * 1024
const WEBSOCKET_HANDSHAKE_TIMEOUT_MS = 20_000
const FETCH_METHODS = new Set(['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])
/** Set by the Host for every hop; a value a backend gives for them is ignored. */
const HOST_OWNED_HEADERS = new Set([
  'host', 'content-length', 'connection', 'transfer-encoding', 'keep-alive', 'upgrade', 'te', 'trailer',
  'proxy-authorization', 'proxy-connection',
])
const WEBSOCKET_HOST_OWNED_HEADERS = new Set([
  ...HOST_OWNED_HEADERS, 'sec-websocket-key', 'sec-websocket-version', 'sec-websocket-extensions', 'sec-websocket-protocol',
])
const HEADER_NAME = /^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/
const SECRET_SLOT = '{{secret.'
const REDACTED = '[redacted]'
const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308])
const MAX_HEADERS = 64
const MAX_HEADER_VALUE = 8 * 1024

/** Addresses a declared DNS name may never resolve to (C2, SSRF and rebinding). */
const LOCAL_ADDRESSES = (() => {
  const list = new BlockList()
  list.addSubnet('0.0.0.0', 8, 'ipv4')
  list.addSubnet('127.0.0.0', 8, 'ipv4')
  list.addSubnet('169.254.0.0', 16, 'ipv4')
  list.addSubnet('224.0.0.0', 4, 'ipv4')
  list.addSubnet('240.0.0.0', 4, 'ipv4')
  list.addAddress('::', 'ipv6')
  list.addAddress('::1', 'ipv6')
  list.addSubnet('fe80::', 10, 'ipv6')
  list.addSubnet('ff00::', 8, 'ipv6')
  list.addAddress('fd00:ec2::254', 'ipv6')
  return list
})()

/** Link-local and cloud metadata addresses: refused even when declared. */
const NEVER_ADDRESSES = (() => {
  const list = new BlockList()
  list.addSubnet('169.254.0.0', 16, 'ipv4')
  list.addSubnet('fe80::', 10, 'ipv6')
  list.addAddress('fd00:ec2::254', 'ipv6')
  return list
})()

/** The 16 bytes of an IPv6 address (a zone id ignored), or null. */
function ipv6Bytes(address: string): Buffer | null {
  let text = address.replace(/%.*$/, '')
  if (isIP(text) !== 6) return null
  const dotted = /(\d+)\.(\d+)\.(\d+)\.(\d+)$/.exec(text)
  if (dotted) {
    const [a, b, c, d] = dotted.slice(1).map(Number)
    text = `${text.slice(0, dotted.index)}${((a << 8) | b).toString(16)}:${((c << 8) | d).toString(16)}`
  }
  const split = text.split('::')
  const head = split[0] ? split[0].split(':') : []
  const tail = split.length > 1 && split[1] ? split[1].split(':') : []
  const groups = split.length > 1 ? [...head, ...Array(8 - head.length - tail.length).fill('0'), ...tail] : head
  if (groups.length !== 8) return null
  const out = Buffer.alloc(16)
  groups.forEach((group, index) => out.writeUInt16BE(parseInt(group, 16), index * 2))
  return out
}

/** The IPv4 address an IPv6 address embeds: mapped (::ffff:0:0/96), compatible
 *  (::/96) or NAT64 (64:ff9b::/96); null for any other IPv6 address. */
function embeddedIpv4(address: string): string | null {
  const bytes = ipv6Bytes(address)
  if (!bytes) return null
  const zeros = (from: number, to: number): boolean => bytes.subarray(from, to).every((byte) => byte === 0)
  const mapped = zeros(0, 10) && bytes[10] === 0xff && bytes[11] === 0xff
  const compatible = zeros(0, 12)
  const nat64 = bytes.readUInt32BE(0) === 0x0064ff9b && zeros(4, 12)
  if (!mapped && !compatible && !nat64) return null
  return `${bytes[12]}.${bytes[13]}.${bytes[14]}.${bytes[15]}`
}

function checkAddress(list: BlockList, address: string): boolean {
  const family = isIP(address)
  if (family === 4) return list.check(address, 'ipv4')
  if (family !== 6) return true
  const v4 = embeddedIpv4(address)
  if (v4 !== null) return list.check(v4, 'ipv4')
  return list.check(address.replace(/%.*$/, ''), 'ipv6')
}

/** Whether an address is loopback, link-local, unspecified, multicast or cloud
 *  metadata (embedded IPv4 forms judged as that IPv4 address). */
export function isLocalAddress(address: string): boolean {
  return checkAddress(LOCAL_ADDRESSES, address)
}

/** Whether an address is link-local or cloud metadata: never reached, declared or not. */
export function isNeverAddress(address: string): boolean {
  return isIP(address) !== 0 && checkAddress(NEVER_ADDRESSES, address)
}

/** A declared host that names a local service on purpose. */
function isLocalDeclaration(declared: string): boolean {
  return declared === 'localhost' || isIP(declared) === 4
}

export type BackendNetworkSlotKind = 'fetch' | 'websocket_open' | 'websocket_send'

export interface BackendNetworkCredentialInput {
  pluginId: string
  kind: BackendNetworkSlotKind
  /** This hop's URL, before replacement; its host is already checked against
   *  the declaration. The resolver may replace slots in its path and query only. */
  url: string
  headers: Record<string, string>
  body?: string
  /** The backend's first URL of this request (before replacement). */
  initialUrl: string
  /** This hop follows a redirect to another origin. The Host has already
   *  dropped every header that carries a slot (and Authorization, Cookie). */
  crossOriginRedirect: boolean
}

/** Host-registered replacement of `{{secret.<key>}}` slots (C3). It returns
 *  the request to send and the secret values to redact from every answer, or
 *  a refusal. Called before every hop, a redirect included, with the
 *  backend's own (unresolved) headers and body. A secret is the resolver's to
 *  bind to its hosts: it compares `url`'s host on every call. */
export type BackendNetworkCredentialResolver = (input: BackendNetworkCredentialInput) =>
  | { url: string; headers: Record<string, string>; body?: string; redact: string[] }
  | { refuse: string }

export interface BackendNetworkCaller {
  pluginId: string
  packageVersion: string
  workspace: string
  /** `permissions.network.hosts` of the registered version. */
  hosts: readonly string[]
}

export interface BackendNetworkDeps {
  /** One Activity row: `network.<host>`; `undeclared` for a refused undeclared host. */
  record(caller: BackendNetworkCaller, host: string, outcome: 'allowed' | 'denied' | 'error', undeclared?: boolean): void
  resolver(): BackendNetworkCredentialResolver | null
  /** Tests only: the resolver of DNS names (default `dns.lookup`). */
  lookup?: typeof dnsLookup
  /** The user's limits (default: the settings, see backendNetworkLimits). */
  limits?: () => BackendNetworkLimits
}

interface FetchSlots {
  active: number
  waiting: Array<() => void>
}

interface OpenSocket {
  pluginId: string
  url: string
  ws: WebSocket
  redact: string[]
  /** The backend's own open URL and headers, for a `websocket_send` resolver call. */
  rawUrl: string
}

function record(value: unknown, what: string): Record<string, unknown> {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    throw new PlansBridgeError('INVALID_ARGUMENT', `${what} takes an object`)
  }
  return value as Record<string, unknown>
}

function onlyKeys(args: Record<string, unknown>, keys: readonly string[], what: string): void {
  const extra = Object.keys(args).find((key) => !keys.includes(key))
  if (extra !== undefined) throw new PlansBridgeError('INVALID_ARGUMENT', `${what} does not take ${JSON.stringify(extra)}`)
}

function optionalString(args: Record<string, unknown>, key: string, what: string): string | undefined {
  const value = args[key]
  if (value === undefined) return undefined
  if (typeof value !== 'string') throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.${key} must be a string`)
  return value
}

function encodingArg(args: Record<string, unknown>, key: string, what: string): 'utf8' | 'base64' {
  const value = args[key] ?? 'utf8'
  if (value !== 'utf8' && value !== 'base64') {
    throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.${key} must be "utf8" or "base64"`)
  }
  return value
}

function headersArg(value: unknown, owned: ReadonlySet<string>, what: string): Record<string, string> {
  if (value === undefined) return {}
  const headers = record(value, `${what}.headers`)
  const names = Object.keys(headers)
  if (names.length > MAX_HEADERS) throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.headers holds at most ${MAX_HEADERS} names`)
  const out: Record<string, string> = {}
  for (const name of names) {
    const raw = headers[name]
    if (!HEADER_NAME.test(name) || typeof raw !== 'string' || raw.length > MAX_HEADER_VALUE || /[\r\n\0]/.test(raw)) {
      throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.headers must map header names to single-line strings`)
    }
    const lower = name.toLowerCase()
    if (owned.has(lower)) continue
    out[lower] = raw
  }
  return out
}

function hasSlot(...values: Array<string | undefined>): boolean {
  return values.some((value) => value !== undefined && value.includes(SECRET_SLOT))
}

function hostOf(url: URL): string {
  return url.hostname.toLowerCase().replace(/^\[|\]$/g, '')
}

/** Every form a secret may take in a URL or header once a server echoes it:
 *  plain, percent-encoded (as a component, a path, a query, and form-encoded
 *  with `+` for a space), each with upper- and lowercase hex, and lowercased. */
export function redactionForms(secrets: readonly string[]): string[] {
  const forms = new Set<string>()
  for (const secret of secrets) {
    if (!secret) continue
    const component = encodeURIComponent(secret)
    const encoded = [secret, component, component.replace(/%20/g, '+'), new URLSearchParams({ s: secret }).toString().slice(2)]
    try {
      encoded.push(new URL(`https://h/${secret}`).pathname.slice(1), new URL(`https://h/?${secret}`).search.slice(1))
    } catch { /* a secret no URL can carry */ }
    for (const form of encoded) {
      if (!form) continue
      forms.add(form)
      // The original case with lowercase hex (`Ab%2fC`), and all lowercase.
      forms.add(form.replace(/%[0-9A-F]{2}/g, (hex) => hex.toLowerCase()))
      forms.add(form.toLowerCase())
    }
  }
  // Longest first, so a longer form is not cut by a shorter one inside it.
  return [...forms].sort((a, b) => b.length - a.length)
}

/** Redact every listed secret from a byte buffer. */
export function redactBuffer(buffer: Buffer, secrets: readonly string[]): Buffer {
  let out = buffer
  for (const secret of secrets) {
    if (!secret) continue
    const needle = Buffer.from(secret, 'utf8')
    if (out.indexOf(needle) === -1) continue
    const parts: Buffer[] = []
    let from = 0
    for (let at = out.indexOf(needle); at !== -1; at = out.indexOf(needle, from)) {
      parts.push(out.subarray(from, at), Buffer.from(REDACTED))
      from = at + needle.length
    }
    parts.push(out.subarray(from))
    out = Buffer.concat(parts)
  }
  return out
}

export function redactString(value: string, secrets: readonly string[]): string {
  let out = value
  for (const secret of secrets) if (secret) out = out.split(secret).join(REDACTED)
  return out
}

function longestSecret(secrets: readonly string[]): number {
  return secrets.reduce((max, secret) => Math.max(max, Buffer.byteLength(secret)), 0)
}

/** Cut a buffer to at most `max` bytes without splitting a UTF-8 sequence. */
function utf8Cut(buffer: Buffer, max: number): number {
  if (buffer.length <= max) return buffer.length
  let end = max
  while (end > 0 && (buffer[end] & 0xc0) === 0x80) end--
  return end
}

export class BackendNetwork {
  private readonly sockets = new Map<string, OpenSocket>()
  private readonly fetchSlots = new Map<string, FetchSlots>()
  private readonly lookupImpl: typeof dnsLookup

  constructor(private readonly deps: BackendNetworkDeps) {
    this.lookupImpl = deps.lookup ?? dnsLookup
  }

  private limits(): BackendNetworkLimits {
    return (this.deps.limits ?? backendNetworkLimits)()
  }

  dispatch(caller: BackendNetworkCaller, operation: string, args: JsonValue, context: PlansBridgeContext): Promise<JsonValue> {
    switch (operation) {
      case 'fetch': return this.fetch(caller, args, context)
      case 'websocket_open': return this.websocketOpen(caller, args, context)
      case 'websocket_send': return this.websocketSend(caller, args)
      case 'websocket_close': return this.websocketClose(caller, args)
    }
    return Promise.reject(new PlansBridgeError('METHOD_NOT_FOUND'))
  }

  /** Open sockets of one plugin (tests, diagnostics). */
  openSockets(pluginId: string): number {
    let count = 0
    for (const socket of this.sockets.values()) if (socket.pluginId === pluginId) count++
    return count
  }

  /** Fetches of one plugin running now (tests, diagnostics). */
  fetchesInFlight(pluginId: string): number {
    return this.fetchSlots.get(pluginId)?.active ?? 0
  }

  /** Wait for one of the plugin's fetch slots; resolves to its release. */
  private async acquireFetch(pluginId: string, signal: AbortSignal): Promise<() => void> {
    let slots = this.fetchSlots.get(pluginId)
    if (!slots) {
      slots = { active: 0, waiting: [] }
      this.fetchSlots.set(pluginId, slots)
    }
    const own = slots
    const most = this.limits().requests
    if (most !== null && own.active >= most) {
      await new Promise<void>((resolvePromise, reject) => {
        const turn = (): void => {
          signal.removeEventListener('abort', onAbort)
          resolvePromise()
        }
        const onAbort = (): void => {
          const at = own.waiting.indexOf(turn)
          if (at !== -1) own.waiting.splice(at, 1)
          reject(new PlansBridgeError(signal.reason === 'timeout' ? 'TIMEOUT' : 'USER_CANCELLED'))
        }
        if (signal.aborted) return onAbort()
        signal.addEventListener('abort', onAbort, { once: true })
        own.waiting.push(turn)
      })
    }
    own.active++
    let released = false
    return () => {
      if (released) return
      released = true
      own.active--
      const next = own.waiting.shift()
      if (next) next()
      else if (own.active === 0) this.fetchSlots.delete(pluginId)
    }
  }

  /** Check one URL (before slot replacement) against the declaration; returns
   *  it parsed with its host, or refuses (recorded with that host). */
  private admit(
    caller: BackendNetworkCaller,
    raw: string,
    schemes: { secure: string; plain: string },
  ): { url: URL; host: string; local: boolean } {
    let url: URL
    try {
      url = new URL(raw)
    } catch {
      throw new PlansBridgeError('INVALID_ARGUMENT', 'url must be an absolute URL')
    }
    if (url.protocol !== schemes.secure && url.protocol !== schemes.plain) {
      throw new PlansBridgeError('INVALID_ARGUMENT', `url must use ${schemes.secure.slice(0, -1)}: (or ${schemes.plain.slice(0, -1)}: for a declared local host)`)
    }
    if (url.username || url.password) throw new PlansBridgeError('INVALID_ARGUMENT', 'url must not carry user info')
    const host = hostOf(url)
    const declared = caller.hosts.find((entry) => networkHostMatches(entry, host))
    if (declared === undefined) {
      this.deps.record(caller, host, 'denied', true)
      throw new PlansBridgeError('CAPABILITY_DENIED', `host ${host} is not declared in permissions.network.hosts`)
    }
    const local = isLocalDeclaration(declared)
    if (isIP(host) !== 0) {
      // Node connects to an IP literal without any lookup: check it here.
      if (isNeverAddress(host)) {
        this.deps.record(caller, host, 'denied')
        throw new PlansBridgeError('CAPABILITY_DENIED', `host ${host} is a link-local or cloud metadata address`)
      }
      if (isLocalAddress(host) && !(declared === host && local)) {
        this.deps.record(caller, host, 'denied')
        throw new PlansBridgeError('CAPABILITY_DENIED', `host ${host} is a local address that is not declared as such`)
      }
    }
    if (url.protocol === schemes.plain && !local) {
      this.deps.record(caller, host, 'denied')
      throw new PlansBridgeError('CAPABILITY_DENIED', `host ${host} is reached over ${schemes.secure.slice(0, -1)}: only`)
    }
    return { url, host, local }
  }

  /** The URL a resolver returned, which must keep the admitted scheme, host and port. */
  private replaced(caller: BackendNetworkCaller, admitted: URL, host: string, raw: string): URL {
    if (raw === admitted.href) return admitted
    let url: URL
    try {
      url = new URL(raw)
    } catch {
      throw new PlansBridgeError('INTERNAL_ERROR', 'credential resolver returned an invalid URL')
    }
    if (url.protocol !== admitted.protocol || url.hostname !== admitted.hostname || url.port !== admitted.port || url.username || url.password) {
      this.deps.record(caller, host, 'denied')
      throw new PlansBridgeError('CAPABILITY_DENIED', `the credential resolver may not change the scheme, host or port of a request to ${host}`)
    }
    return url
  }

  /** A `lookup` that connects only to checked addresses of a declared name. */
  private pinnedLookup(caller: BackendNetworkCaller, host: string, local: boolean): LookupFunction {
    return ((hostname: string, options: { all?: boolean }, callback: (...args: unknown[]) => void) => {
      this.lookupImpl(hostname, { all: true }, (error, addresses) => {
        if (error) return callback(error)
        const list = (addresses as LookupAddress[])
          .filter((entry) => !isNeverAddress(entry.address) && (local || !isLocalAddress(entry.address)))
        if (list.length === 0) {
          this.deps.record(caller, host, 'denied')
          const refused = Object.assign(new Error(`host ${host} resolves only to a local address`), { code: 'NAVIDE_LOCAL_ADDRESS' })
          return callback(refused)
        }
        if (options?.all) return callback(null, list)
        return callback(null, list[0].address, list[0].family)
      })
    }) as unknown as LookupFunction
  }

  private resolve(
    caller: BackendNetworkCaller,
    kind: BackendNetworkSlotKind,
    url: string,
    headers: Record<string, string>,
    body: string | undefined,
    initialUrl: string = url,
    crossOriginRedirect = false,
  ): { url: string; headers: Record<string, string>; body: string | undefined; redact: string[] } {
    const resolver = this.deps.resolver()
    if (!resolver) {
      if (hasSlot(url, body, ...Object.values(headers))) {
        throw new PlansBridgeError('INVALID_ARGUMENT', 'credential slots ({{secret.<key>}}) need a Host credential resolver, and none is registered')
      }
      return { url, headers, body, redact: [] }
    }
    let answer: ReturnType<BackendNetworkCredentialResolver>
    try {
      answer = resolver({
        pluginId: caller.pluginId, kind, url, headers: { ...headers }, ...(body === undefined ? {} : { body }),
        initialUrl, crossOriginRedirect,
      })
    } catch {
      throw new PlansBridgeError('INTERNAL_ERROR', 'credential resolver failed')
    }
    if ('refuse' in answer) throw new PlansBridgeError('CAPABILITY_DENIED', answer.refuse)
    return {
      url: answer.url,
      headers: answer.headers,
      body: answer.body === undefined ? body : answer.body,
      redact: redactionForms(answer.redact.filter((secret) => typeof secret === 'string' && secret.length > 0)),
    }
  }

  private async fetch(caller: BackendNetworkCaller, raw: JsonValue, context: PlansBridgeContext): Promise<JsonValue> {
    const what = 'network.fetch'
    const args = record(raw, what)
    onlyKeys(args, ['url', 'method', 'headers', 'body', 'bodyEncoding', 'responseEncoding', 'timeoutMs', 'followRedirects', 'streamBody'], what)
    if (typeof args.url !== 'string') throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.url must be a string`)
    const method = (optionalString(args, 'method', what) ?? 'GET').toUpperCase()
    if (!FETCH_METHODS.has(method)) throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.method must be one of ${[...FETCH_METHODS].join(', ')}`)
    const headers = headersArg(args.headers, HOST_OWNED_HEADERS, what)
    const bodyEncoding = encodingArg(args, 'bodyEncoding', what)
    const responseEncoding = encodingArg(args, 'responseEncoding', what)
    const rawBody = optionalString(args, 'body', what)
    if (rawBody !== undefined && bodyEncoding === 'base64' && hasSlot(rawBody)) {
      throw new PlansBridgeError('INVALID_ARGUMENT', 'a base64 body cannot carry credential slots')
    }
    const limits = this.limits()
    const maxTimeout = limits.timeoutMs ?? FETCH_TIMEOUT_CEILING_MS
    const timeoutValue = args.timeoutMs ?? Math.min(BACKEND_FETCH_DEFAULT_TIMEOUT_MS, maxTimeout)
    if (typeof timeoutValue !== 'number' || !Number.isInteger(timeoutValue) || timeoutValue < 1 || timeoutValue > maxTimeout) {
      throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.timeoutMs must be an integer from 1 to ${maxTimeout}`)
    }
    if (args.followRedirects !== undefined && typeof args.followRedirects !== 'boolean') {
      throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.followRedirects must be a boolean`)
    }
    if (args.streamBody !== undefined && typeof args.streamBody !== 'boolean') {
      throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.streamBody must be a boolean`)
    }
    const follow = args.followRedirects !== false
    const stream = args.streamBody === true ? { context, maxBytes: limits.responseBytes } : null

    // The timeout covers the whole call, a wait for a fetch slot included; the
    // bridge has no timeout of its own for a fetch.
    const timeout = new AbortController()
    const timer = setTimeout(() => timeout.abort('timeout'), timeoutValue)
    const signal = AbortSignal.any([context.signal, timeout.signal])
    let release: (() => void) | null = null
    const initialUrl = args.url
    let target = args.url
    let currentMethod = method
    let slotBody = bodyEncoding === 'utf8' ? rawBody : undefined
    let binaryBody = bodyEncoding === 'base64' && rawBody !== undefined ? Buffer.from(rawBody, 'base64') : undefined
    let hopHeaders = headers
    let crossOrigin = false
    let firstHost: string | null = null
    try {
      release = await this.acquireFetch(caller.pluginId, signal)
      for (let hop = 0; ; hop++) {
        const admitted = this.admit(caller, target, { secure: 'https:', plain: 'http:' })
        const { host, local } = admitted
        firstHost ??= host
        const resolved = this.resolve(caller, 'fetch', target, hopHeaders, slotBody, initialUrl, crossOrigin)
        const url = this.replaced(caller, admitted.url, host, resolved.url)
        const body = binaryBody ?? (resolved.body === undefined ? undefined : Buffer.from(resolved.body, 'utf8'))
        const response = await this.send(caller, url, host, local, currentMethod, resolved.headers, body, signal)
        const location = response.headers.location
        if (follow && REDIRECT_STATUSES.has(response.statusCode ?? 0) && typeof location === 'string') {
          response.destroy()
          if (hop + 1 > BACKEND_FETCH_MAX_REDIRECTS) {
            this.deps.record(caller, host, 'error')
            throw new PlansBridgeError('BACKEND_UNAVAILABLE', `more than ${BACKEND_FETCH_MAX_REDIRECTS} redirects`)
          }
          this.deps.record(caller, host, 'allowed')
          let next: URL
          try {
            next = new URL(location, url)
          } catch {
            throw new PlansBridgeError('BACKEND_UNAVAILABLE', 'redirect to an invalid URL')
          }
          const status = response.statusCode ?? 0
          if (status === 303 || ((status === 301 || status === 302) && currentMethod === 'POST')) {
            currentMethod = currentMethod === 'HEAD' ? 'HEAD' : 'GET'
            slotBody = undefined
            binaryBody = undefined
            hopHeaders = Object.fromEntries(Object.entries(hopHeaders).filter(([name]) => !name.startsWith('content-')))
          }
          if (next.origin !== url.origin) {
            // As a browser's fetch does: credentials never follow to another
            // origin, neither the plain ones nor any header carrying a slot.
            crossOrigin = true
            hopHeaders = Object.fromEntries(Object.entries(hopHeaders)
              .filter(([name, value]) => name !== 'authorization' && name !== 'cookie' && !value.includes(SECRET_SLOT)))
          }
          target = next.href
          continue
        }
        const result = stream
          ? await this.streamResponse(response, url, resolved.redact, currentMethod, stream.context, stream.maxBytes)
          : await this.readResponse(response, url, resolved.redact, currentMethod, responseEncoding)
        this.deps.record(caller, host, 'allowed')
        return result
      }
    } catch (error) {
      if (error instanceof PlansBridgeError && error.code !== 'USER_CANCELLED' && error.code !== 'TIMEOUT') throw error
      if (context.signal.aborted) throw new PlansBridgeError('USER_CANCELLED')
      if (timeout.signal.aborted) {
        if (firstHost) this.deps.record(caller, firstHost, 'error')
        throw new PlansBridgeError('TIMEOUT', `no answer within ${timeoutValue} ms`)
      }
      const code = (error as { code?: unknown })?.code
      if (code === 'NAVIDE_LOCAL_ADDRESS') {
        throw new PlansBridgeError('CAPABILITY_DENIED', (error as Error).message)
      }
      if (firstHost) this.deps.record(caller, firstHost, 'error')
      throw new PlansBridgeError('BACKEND_UNAVAILABLE', `network request failed${typeof code === 'string' ? ` (${code})` : ''}`)
    } finally {
      clearTimeout(timer)
      release?.()
    }
  }

  private send(
    caller: BackendNetworkCaller,
    url: URL,
    host: string,
    local: boolean,
    method: string,
    headers: Record<string, string>,
    body: Buffer | undefined,
    signal: AbortSignal,
  ): Promise<IncomingMessage> {
    const outgoing: OutgoingHttpHeaders = { ...headers }
    if (body !== undefined) outgoing['content-length'] = String(body.length)
    const request = url.protocol === 'https:' ? httpsRequest : httpRequest
    return new Promise((resolvePromise, reject) => {
      const req = request(url, {
        method,
        headers: outgoing,
        lookup: this.pinnedLookup(caller, host, local),
        signal,
        // The proxy variables of the Host's environment are not consulted.
        agent: false,
      }, resolvePromise)
      req.on('error', reject)
      req.end(body)
    })
  }

  /** The answer's headers: redacted, without what a decoded body no longer has. */
  private responseHeaders(response: IncomingMessage, decoded: boolean, redact: readonly string[]): Record<string, string> {
    const headers: Record<string, string> = {}
    for (const [name, value] of Object.entries(response.headers)) {
      if (value === undefined) continue
      if (decoded && (name === 'content-encoding' || name === 'content-length')) continue
      headers[name] = redactString(Array.isArray(value) ? value.join(', ') : value, redact)
    }
    return headers
  }

  private decoded(response: IncomingMessage): { stream: Readable; decoder: Readable | null } {
    const coding = String(response.headers['content-encoding'] ?? '').trim().toLowerCase()
    const decoder = coding === 'gzip' || coding === 'x-gzip' ? createGunzip()
      : coding === 'deflate' ? createInflate()
        : coding === 'br' ? createBrotliDecompress()
          : null
    return { stream: decoder ? response.pipe(decoder) : response, decoder }
  }

  /** `streamBody`: the body as `network.fetch.body` events of at most
   *  BACKEND_WEBSOCKET_CHUNK_BYTES (base64, `more` on every part but the
   *  last), up to `maxBytes` (null: all of it); the answer carries no body.
   *  A backend reading its events slower than they come pauses the read. */
  private async streamResponse(
    response: IncomingMessage,
    url: URL,
    redact: readonly string[],
    method: string,
    context: PlansBridgeContext,
    maxBytes: number | null,
  ): Promise<JsonValue> {
    const { stream, decoder } = this.decoded(response)
    // The last bytes of what was read wait for the next chunk, so a secret
    // cut between two chunks is whole when it is redacted.
    const hold = Math.max(longestSecret(redact) - 1, 0)
    let carry: Buffer = Buffer.alloc(0)
    let sent = 0
    let truncated = false
    const backlog = context.eventBacklog
    const emit = async (bytes: Buffer, last: boolean): Promise<void> => {
      let offset = 0
      do {
        const part = bytes.subarray(offset, offset + BACKEND_WEBSOCKET_CHUNK_BYTES)
        offset += part.length
        const more = !last || offset < bytes.length
        if (part.length === 0 && more) return
        // requestId: the bridge request the part belongs to, since one origin
        // may have several fetches streaming at once.
        context.emit('network.fetch.body', { requestId: context.requestId, data: part.toString('base64'), encoding: 'base64', more })
        sent += part.length
      } while (offset < bytes.length)
      while (backlog && !context.signal.aborted && backlog.bytes() > BACKEND_WEBSOCKET_BACKPRESSURE_BYTES) {
        await backlog.drained()
      }
    }
    const room = (): number => (maxBytes === null ? Infinity : maxBytes - sent)
    try {
      if (method !== 'HEAD') {
        for await (const chunk of stream) {
          if (context.signal.aborted) throw new PlansBridgeError('USER_CANCELLED')
          const all = redactBuffer(Buffer.concat([carry, chunk as Buffer]), redact)
          const ready = all.subarray(0, Math.max(all.length - hold, 0))
          carry = all.subarray(ready.length)
          if (ready.length >= room()) {
            await emit(ready.subarray(0, room()), false)
            truncated = true
            carry = Buffer.alloc(0)
            break
          }
          await emit(ready, false)
        }
      }
      if (!truncated && carry.length > room()) {
        carry = carry.subarray(0, room())
        truncated = true
      }
      await emit(carry, true)
    } finally {
      response.destroy()
      decoder?.destroy()
    }
    return {
      status: response.statusCode ?? 0,
      statusText: redactString(response.statusMessage ?? '', redact),
      headers: this.responseHeaders(response, decoder !== null, redact),
      url: redactString(url.href, redact),
      body: '',
      bodyEncoding: 'base64',
      bodyBytes: sent,
      bodyStreamed: true,
      truncated,
    }
  }

  private async readResponse(
    response: IncomingMessage,
    url: URL,
    redact: readonly string[],
    method: string,
    encoding: 'utf8' | 'base64',
  ): Promise<JsonValue> {
    const { stream, decoder } = this.decoded(response)
    // Read past the cap by the longest secret, so a secret that starts before
    // the cut is whole when it is redacted.
    const window = BACKEND_FETCH_MAX_BODY_BYTES + longestSecret(redact)
    const chunks: Buffer[] = []
    let read = 0
    let more = false
    try {
      if (method !== 'HEAD') {
        for await (const chunk of stream) {
          const buffer = chunk as Buffer
          chunks.push(buffer)
          read += buffer.length
          if (read > window) {
            more = true
            break
          }
        }
      }
    } finally {
      response.destroy()
      decoder?.destroy()
    }
    let body = redactBuffer(Buffer.concat(chunks), redact)
    let truncated = more || body.length > BACKEND_FETCH_MAX_BODY_BYTES
    const headers = this.responseHeaders(response, decoder !== null, redact)
    let limit = BACKEND_FETCH_MAX_BODY_BYTES
    for (;;) {
      const cut = encoding === 'utf8' ? utf8Cut(body, limit) : Math.min(body.length, limit)
      if (cut < body.length) truncated = true
      const slice = body.subarray(0, cut)
      const result = {
        status: response.statusCode ?? 0,
        statusText: redactString(response.statusMessage ?? '', redact),
        headers,
        url: redactString(url.href, redact),
        body: slice.toString(encoding),
        bodyEncoding: encoding,
        bodyBytes: slice.length,
        truncated,
      }
      if (Buffer.byteLength(JSON.stringify(result)) <= FETCH_RESULT_BUDGET_BYTES || limit === 0) return result
      limit = Math.floor(limit / 2)
      body = body.subarray(0, Math.min(body.length, limit + 3))
    }
  }

  private async websocketOpen(caller: BackendNetworkCaller, raw: JsonValue, context: PlansBridgeContext): Promise<JsonValue> {
    const what = 'network.websocket_open'
    const args = record(raw, what)
    onlyKeys(args, ['url', 'headers', 'protocols'], what)
    if (typeof args.url !== 'string') throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.url must be a string`)
    const headers = headersArg(args.headers, WEBSOCKET_HOST_OWNED_HEADERS, what)
    const protocols = args.protocols ?? []
    if (!Array.isArray(protocols) || protocols.some((entry) => typeof entry !== 'string' || !HEADER_NAME.test(entry))) {
      throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.protocols must be an array of protocol tokens`)
    }
    const maxSockets = this.limits().webSockets
    if (maxSockets !== null && this.openSockets(caller.pluginId) >= maxSockets) {
      throw new PlansBridgeError('RESOURCE_LIMIT', `at most ${maxSockets} open WebSockets per Navide plugin (Settings → General → Resource limits)`)
    }
    const admitted = this.admit(caller, args.url, { secure: 'wss:', plain: 'ws:' })
    const { host, local } = admitted
    const resolved = this.resolve(caller, 'websocket_open', args.url, headers, undefined)
    const url = this.replaced(caller, admitted.url, host, resolved.url)
    if (context.signal.aborted) throw new PlansBridgeError('USER_CANCELLED')
    const socketId = randomUUID()
    const ws = new WebSocket(url, protocols as string[], {
      headers: resolved.headers,
      lookup: this.pinnedLookup(caller, host, local),
      followRedirects: false,
      maxPayload: BACKEND_WEBSOCKET_MAX_MESSAGE_BYTES,
      handshakeTimeout: WEBSOCKET_HANDSHAKE_TIMEOUT_MS,
    })
    const socket: OpenSocket = { pluginId: caller.pluginId, url: url.href, ws, redact: resolved.redact, rawUrl: args.url }
    this.sockets.set(socketId, socket)
    return new Promise((resolvePromise, reject) => {
      let opened = false
      let failure: PlansBridgeError | null = null
      const onAbort = (): void => {
        ws.close(1001, 'Navide closed the request')
        if (!opened) ws.terminate()
      }
      context.signal.addEventListener('abort', onAbort, { once: true })
      ws.on('unexpected-response', (_request, response) => {
        failure = new PlansBridgeError('BACKEND_UNAVAILABLE', `WebSocket handshake refused (HTTP ${response.statusCode ?? 0})`)
        response.destroy()
        this.deps.record(caller, host, 'error')
        ws.terminate()
      })
      ws.on('open', () => {
        opened = true
        this.deps.record(caller, host, 'allowed')
        context.emit('network.websocket.open', { socketId, protocol: ws.protocol })
      })
      // Backpressure, not a limit: while the backend's queued events exceed the
      // bound, stop reading the socket (TCP slows the server), then resume.
      const backlog = context.eventBacklog
      let paused = false
      const relieve = async (): Promise<void> => {
        if (!backlog) return
        paused = true
        ws.pause()
        try {
          while (!context.signal.aborted && ws.readyState === WebSocket.OPEN && backlog.bytes() > BACKEND_WEBSOCKET_BACKPRESSURE_BYTES) {
            await backlog.drained()
          }
        } finally {
          paused = false
          if (ws.readyState === WebSocket.OPEN) ws.resume()
        }
      }
      ws.on('message', (data, isBinary) => {
        const buffer = redactBuffer(
          Array.isArray(data) ? Buffer.concat(data) : Buffer.isBuffer(data) ? data : Buffer.from(data as ArrayBuffer),
          socket.redact,
        )
        // Every part travels base64-encoded (4/3 of its bytes), never as a
        // JSON string a control character would escape to six bytes; a text
        // frame is still cut on UTF-8 boundaries, so each part decodes alone.
        let offset = 0
        do {
          const rest = buffer.subarray(offset)
          const size = isBinary ? Math.min(rest.length, BACKEND_WEBSOCKET_CHUNK_BYTES) : utf8Cut(rest, BACKEND_WEBSOCKET_CHUNK_BYTES)
          const part = rest.subarray(0, size)
          offset += size
          context.emit('network.websocket.message', {
            socketId, data: part.toString('base64'), encoding: 'base64', text: !isBinary, more: offset < buffer.length,
          })
        } while (offset < buffer.length)
        if (!paused && backlog && backlog.bytes() > BACKEND_WEBSOCKET_BACKPRESSURE_BYTES) void relieve()
      })
      ws.on('error', (error) => {
        if (failure) return
        const code = (error as { code?: unknown }).code
        if (code === 'NAVIDE_LOCAL_ADDRESS') {
          failure = new PlansBridgeError('CAPABILITY_DENIED', error.message)
          return
        }
        if (!opened) {
          this.deps.record(caller, host, 'error')
          failure = new PlansBridgeError('BACKEND_UNAVAILABLE', `WebSocket connection failed${typeof code === 'string' ? ` (${code})` : ''}`)
        }
      })
      ws.on('close', (code, reason) => {
        this.sockets.delete(socketId)
        context.signal.removeEventListener('abort', onAbort)
        if (context.signal.aborted) return reject(new PlansBridgeError('USER_CANCELLED'))
        if (!opened) return reject(failure ?? new PlansBridgeError('BACKEND_UNAVAILABLE', 'WebSocket connection failed'))
        resolvePromise({
          socketId,
          code,
          reason: redactString(reason.toString('utf8'), socket.redact),
          wasClean: code !== 1006,
        })
      })
    })
  }

  private socketFor(caller: BackendNetworkCaller, args: Record<string, unknown>, what: string): [string, OpenSocket] {
    const socketId = args.socketId
    if (typeof socketId !== 'string') throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.socketId must be a string`)
    const socket = this.sockets.get(socketId)
    if (!socket || socket.pluginId !== caller.pluginId) throw new PlansBridgeError('INVALID_ARGUMENT', `${what}: no open WebSocket has that socketId`)
    return [socketId, socket]
  }

  private async websocketSend(caller: BackendNetworkCaller, raw: JsonValue): Promise<JsonValue> {
    const what = 'network.websocket_send'
    const args = record(raw, what)
    onlyKeys(args, ['socketId', 'data', 'encoding'], what)
    const [, socket] = this.socketFor(caller, args, what)
    if (typeof args.data !== 'string') throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.data must be a string`)
    const encoding = encodingArg(args, 'encoding', what)
    if (socket.ws.readyState !== WebSocket.OPEN) throw new PlansBridgeError('INVALID_ARGUMENT', `${what}: the WebSocket is not open`)
    let payload: Buffer | string
    if (encoding === 'base64') {
      if (hasSlot(args.data)) throw new PlansBridgeError('INVALID_ARGUMENT', 'base64 data cannot carry credential slots')
      payload = Buffer.from(args.data, 'base64')
    } else {
      const resolved = this.resolve(caller, 'websocket_send', socket.rawUrl, {}, args.data, socket.rawUrl, false)
      for (const secret of resolved.redact) if (!socket.redact.includes(secret)) socket.redact.push(secret)
      payload = resolved.body ?? args.data
    }
    await new Promise<void>((resolvePromise, reject) => {
      socket.ws.send(payload, { binary: encoding === 'base64' }, (error) => {
        if (error) reject(new PlansBridgeError('BACKEND_UNAVAILABLE', 'WebSocket send failed'))
        else resolvePromise()
      })
    })
    return { sent: true }
  }

  private async websocketClose(caller: BackendNetworkCaller, raw: JsonValue): Promise<JsonValue> {
    const what = 'network.websocket_close'
    const args = record(raw, what)
    onlyKeys(args, ['socketId', 'code', 'reason'], what)
    const [, socket] = this.socketFor(caller, args, what)
    const code = args.code ?? 1000
    if (typeof code !== 'number' || !Number.isInteger(code) || !(code === 1000 || (code >= 3000 && code <= 4999))) {
      throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.code must be 1000 or 3000–4999`)
    }
    const reason = optionalString(args, 'reason', what) ?? ''
    if (Buffer.byteLength(reason) > 123) throw new PlansBridgeError('INVALID_ARGUMENT', `${what}.reason is at most 123 bytes`)
    socket.ws.close(code, reason)
    return { closing: true }
  }
}
