import { createServer, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { gzipSync } from 'node:zlib'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { WebSocketServer } from 'ws'
import type { PlansBridgeContext } from './plansBridge'
import type { JsonValue } from './pluginBackendSupervisor'
import {
  BACKEND_FETCH_MAX_BODY_BYTES,
  BACKEND_WEBSOCKET_BACKPRESSURE_BYTES,
  BackendNetwork,
  isLocalAddress,
  isNeverAddress,
  redactBuffer,
  redactionForms,
  type BackendNetworkCaller,
  type BackendNetworkCredentialResolver,
  type BackendNetworkLimits,
} from './pluginBackendNetwork'

type Row = { host: string; outcome: string; undeclared?: boolean }

// Smaller than the defaults (64 each), so the limit tests stay quick.
const BACKEND_FETCH_MAX_IN_FLIGHT = 16
const BACKEND_WEBSOCKET_MAX_SOCKETS = 16
let limits: BackendNetworkLimits = {
  timeoutMs: 120_000, requests: BACKEND_FETCH_MAX_IN_FLIGHT, webSockets: BACKEND_WEBSOCKET_MAX_SOCKETS, responseBytes: 16 * 1024 * 1024,
}

let server: Server
let port = 0
let rows: Row[] = []
let resolver: BackendNetworkCredentialResolver | null = null
let lookup = vi.fn()
let closedSockets = 0
let slowRequests: Array<() => void> = []

function network(): BackendNetwork {
  return new BackendNetwork({
    record: (_caller, host, outcome, undeclared) => rows.push({ host, outcome, ...(undeclared ? { undeclared } : {}) }),
    resolver: () => resolver,
    lookup: lookup as never,
    limits: () => limits,
  })
}

function caller(hosts: string[] = ['127.0.0.1']): BackendNetworkCaller {
  return { pluginId: 'acme.relay', packageVersion: '1.0.0', workspace: '/ws', hosts }
}

function context(
  signal: AbortSignal = new AbortController().signal,
  emit = vi.fn(),
  eventBacklog?: PlansBridgeContext['eventBacklog'],
): PlansBridgeContext {
  return {
    ...(eventBacklog ? { eventBacklog } : {}),
    runtime: {
      pluginId: 'acme.relay', packageVersion: '1.0.0', workspaceId: 'ws', instanceId: 'i',
      contributionKey: 'k', hostWindowId: 'w', initiator: { kind: 'user', id: 'u' } as never,
    },
    requestId: 'bridge:1',
    signal,
    emit,
  }
}

const base = (): string => `http://127.0.0.1:${port}`
const b64 = (text: string): string => Buffer.from(text).toString('base64')

beforeEach(async () => {
  limits = {
    timeoutMs: 120_000, requests: BACKEND_FETCH_MAX_IN_FLIGHT, webSockets: BACKEND_WEBSOCKET_MAX_SOCKETS, responseBytes: 16 * 1024 * 1024,
  }
  rows = []
  resolver = null
  closedSockets = 0
  slowRequests = []
  lookup = vi.fn((_host: string, _options: unknown, callback: (error: Error | null, addresses: unknown) => void) => {
    callback(null, [{ address: '127.0.0.1', family: 4 }])
  })
  server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://x')
    if (url.pathname === '/redirect') {
      response.writeHead(302, { location: url.searchParams.get('to') ?? '/' })
      return response.end()
    }
    if (url.pathname === '/secret-split') {
      response.writeHead(200, { 'content-type': 'text/plain' })
      response.write('before sekret-')
      setTimeout(() => response.end('value after'), 20)
      return
    }
    if (url.pathname === '/big') {
      response.writeHead(200, { 'content-type': 'text/plain' })
      return response.end('x'.repeat(BACKEND_FETCH_MAX_BODY_BYTES + 5000))
    }
    if (url.pathname === '/redirect-stream') {
      // A redirect whose body never ends: the Host must close it, not drain it.
      response.writeHead(302, { location: '/echo' })
      const tick = setInterval(() => response.write('z'.repeat(16 * 1024)), 5)
      response.on('close', () => clearInterval(tick))
      return
    }
    if (url.pathname === '/bad-gzip') {
      response.writeHead(200, { 'content-encoding': 'gzip' })
      response.write(Buffer.from('this is not gzip at all'))
      const tick = setInterval(() => response.write('more'), 5)
      response.on('close', () => clearInterval(tick))
      return
    }
    if (url.pathname === '/slow') {
      slowRequests.push(() => response.end('slow'))
      return
    }
    if (url.pathname.startsWith('/lower')) {
      response.writeHead(200, { location: request.url ?? '' })
      return response.end(String(request.url).toLowerCase())
    }
    if (url.pathname === '/gzip') {
      response.writeHead(200, { 'content-encoding': 'gzip' })
      return response.end(gzipSync(Buffer.from('compressed hello')))
    }
    const chunks: Buffer[] = []
    request.on('data', (chunk: Buffer) => chunks.push(chunk))
    request.on('end', () => {
      response.writeHead(200, { 'content-type': 'application/json', 'x-echo': request.headers['x-token'] ?? '' })
      response.end(JSON.stringify({
        method: request.method, path: request.url, body: Buffer.concat(chunks).toString(), auth: request.headers.authorization ?? null,
      }))
    })
  })
  server.on('connection', (socket) => socket.on('close', () => { closedSockets++ }))
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
  port = (server.address() as AddressInfo).port
})

afterEach(async () => {
  for (const finish of slowRequests) finish()
  server.closeAllConnections()
  await new Promise<void>((resolve) => server.close(() => resolve()))
})

describe('isLocalAddress', () => {
  it('refuses loopback, link-local, unspecified and multicast, and allows public and private LAN', () => {
    for (const address of ['127.0.0.1', '127.8.8.8', '169.254.169.254', '0.0.0.0', '224.0.0.1', '::1', '::', 'fe80::1', 'ff02::1', '::ffff:127.0.0.1', 'not-an-ip']) {
      expect(isLocalAddress(address), address).toBe(true)
    }
    for (const address of ['93.184.216.34', '10.0.0.5', '192.168.1.2', '172.16.0.1', '2606:4700::1111', '::ffff:8.8.8.8']) {
      expect(isLocalAddress(address), address).toBe(false)
    }
  })
})

describe('address normalization (review 0.2.53: SSRF, items c and d)', () => {
  it('judges IPv6 forms that embed an IPv4 address as that address', () => {
    for (const address of ['::127.0.0.1', '::7f00:1', '::ffff:7f00:1', '64:ff9b::7f00:1', '64:ff9b::127.0.0.1', '::ffff:a9fe:a9fe', 'fd00:ec2::254']) {
      expect(isLocalAddress(address), address).toBe(true)
    }
    for (const address of ['64:ff9b::808:808', '::ffff:808:808', '::8.8.8.8', '2001:db8::1']) {
      expect(isLocalAddress(address), address).toBe(false)
    }
  })

  it('names link-local and cloud metadata addresses as never reachable', () => {
    for (const address of ['169.254.169.254', '169.254.0.1', 'fe80::1', 'fd00:ec2::254', '::ffff:169.254.169.254', '64:ff9b::a9fe:a9fe']) {
      expect(isNeverAddress(address), address).toBe(true)
    }
    for (const address of ['127.0.0.1', '10.0.0.1', '::1', 'localhost']) expect(isNeverAddress(address), address).toBe(false)
  })

  it('refuses IP literal spellings of loopback that a wildcard would match, before any connection', async () => {
    for (const url of ['https://2130706433/', 'https://0x7f.1/', 'https://127.1/', 'https://0177.0.0.1/']) {
      await expect(network().dispatch(caller(['*.0.0.1', '*.1']), 'fetch', { url }, context()), url)
        .rejects.toMatchObject({ code: 'CAPABILITY_DENIED', message: expect.stringContaining('local address') })
    }
    expect(lookup).not.toHaveBeenCalled()
  })

  it('refuses a link-local or metadata address even when it is declared word for word', async () => {
    await expect(network().dispatch(caller(['169.254.169.254']), 'fetch', { url: 'http://169.254.169.254/latest/meta-data/' }, context()))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED', message: expect.stringContaining('metadata') })
    // A declared local name may reach loopback, never metadata.
    lookup.mockImplementation((_h: string, _o: unknown, cb: (e: null, a: unknown) => void) => cb(null, [{ address: '169.254.169.254', family: 4 }]))
    await expect(network().dispatch(caller(['localhost']), 'fetch', { url: 'http://localhost/' }, context()))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    // NAT64 of loopback behind a declared public name.
    lookup.mockImplementation((_h: string, _o: unknown, cb: (e: null, a: unknown) => void) => cb(null, [{ address: '64:ff9b::7f00:1', family: 6 }]))
    await expect(network().dispatch(caller(['api.example.com']), 'fetch', { url: 'https://api.example.com/' }, context()))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED', message: expect.stringContaining('local address') })
  })
})

describe('connections and load (review 0.2.53: items 2 and 4)', () => {
  it('closes a redirect response instead of reading its body', async () => {
    const result = await network().dispatch(caller(), 'fetch', { url: `${base()}/redirect-stream` }, context()) as Record<string, any>
    expect(JSON.parse(result.body).path).toBe('/echo')
    await vi.waitFor(() => expect(closedSockets).toBe(2))
  })

  it('closes the response when reading it fails', async () => {
    await expect(network().dispatch(caller(), 'fetch', { url: `${base()}/bad-gzip` }, context()))
      .rejects.toMatchObject({ code: 'BACKEND_UNAVAILABLE' })
    await vi.waitFor(() => expect(closedSockets).toBe(1))
  })

  it(`runs at most ${BACKEND_FETCH_MAX_IN_FLIGHT} fetches of a plugin at once and queues the rest, refusing none`, async () => {
    const net = network()
    const total = BACKEND_FETCH_MAX_IN_FLIGHT + 4
    const calls = Array.from({ length: total }, () => net.dispatch(caller(), 'fetch', { url: `${base()}/slow` }, context()))
    await vi.waitFor(() => expect(slowRequests).toHaveLength(BACKEND_FETCH_MAX_IN_FLIGHT))
    expect(net.fetchesInFlight('acme.relay')).toBe(BACKEND_FETCH_MAX_IN_FLIGHT)
    // Another plugin is not queued behind this one.
    const other = net.dispatch({ ...caller(), pluginId: 'acme.other' }, 'fetch', { url: `${base()}/echo` }, context())
    await expect(other).resolves.toMatchObject({ status: 200 })
    for (let served = 0; served < total;) {
      const batch = slowRequests.splice(0)
      batch.forEach((finish) => finish())
      served += batch.length
      if (served < total) await vi.waitFor(() => expect(slowRequests.length).toBeGreaterThan(0))
    }
    const results = await Promise.all(calls) as Array<Record<string, any>>
    expect(results.every((result) => result.body === 'slow')).toBe(true)
    expect(net.fetchesInFlight('acme.relay')).toBe(0)
  })

  it('lets a queued fetch be cancelled', async () => {
    const net = network()
    const running = Array.from({ length: BACKEND_FETCH_MAX_IN_FLIGHT }, () => net.dispatch(caller(), 'fetch', { url: `${base()}/slow` }, context()))
    await vi.waitFor(() => expect(slowRequests).toHaveLength(BACKEND_FETCH_MAX_IN_FLIGHT))
    const abort = new AbortController()
    const queued = net.dispatch(caller(), 'fetch', { url: `${base()}/slow` }, context(abort.signal))
    abort.abort()
    await expect(queued).rejects.toMatchObject({ code: 'USER_CANCELLED' })
    slowRequests.splice(0).forEach((finish) => finish())
    await Promise.all(running)
    expect(slowRequests).toHaveLength(0)
  })
})

describe('network.fetch', () => {
  it('fetches a declared local host and records the host only', async () => {
    const result = await network().dispatch(caller(), 'fetch', { url: `${base()}/echo?q=1`, method: 'POST', body: 'hi' }, context()) as Record<string, any>
    expect(result.status).toBe(200)
    expect(JSON.parse(result.body)).toMatchObject({ method: 'POST', path: '/echo?q=1', body: 'hi' })
    expect(result).toMatchObject({ bodyEncoding: 'utf8', truncated: false })
    expect(rows).toEqual([{ host: '127.0.0.1', outcome: 'allowed' }])
  })

  it('refuses an undeclared host before any socket opens, recorded as undeclared', async () => {
    await expect(network().dispatch(caller(['api.example.com']), 'fetch', { url: `${base()}/echo` }, context()))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    expect(rows).toEqual([{ host: '127.0.0.1', outcome: 'denied', undeclared: true }])
  })

  it('refuses plain http to a declared DNS name and a name that resolves to a local address', async () => {
    await expect(network().dispatch(caller(['svc.example.com']), 'fetch', { url: `http://svc.example.com:${port}/` }, context()))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    // DNS rebinding / SSRF: a declared public name pointing at loopback never connects.
    await expect(network().dispatch(caller(['svc.example.com']), 'fetch', { url: `https://svc.example.com:${port}/` }, context()))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED', message: expect.stringContaining('local address') })
    lookup.mockImplementation((_h: string, _o: unknown, cb: (e: null, a: unknown) => void) => cb(null, [{ address: '169.254.169.254', family: 4 }]))
    await expect(network().dispatch(caller(['*.example.com']), 'fetch', { url: 'https://meta.example.com/' }, context()))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
  })

  it('checks every redirect hop again', async () => {
    const ok = await network().dispatch(caller(), 'fetch', { url: `${base()}/redirect?to=/echo` }, context()) as Record<string, any>
    expect(JSON.parse(ok.body).path).toBe('/echo')
    await expect(network().dispatch(caller(), 'fetch', { url: `${base()}/redirect?to=${encodeURIComponent('http://localhost:1/')}` }, context()))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
  })

  it('caps the body at 128 KiB and decodes gzip', async () => {
    const big = await network().dispatch(caller(), 'fetch', { url: `${base()}/big` }, context()) as Record<string, any>
    expect(big.truncated).toBe(true)
    expect(big.bodyBytes).toBeLessThanOrEqual(BACKEND_FETCH_MAX_BODY_BYTES)
    const zipped = await network().dispatch(caller(), 'fetch', { url: `${base()}/gzip`, responseEncoding: 'base64' }, context()) as Record<string, any>
    expect(Buffer.from(zipped.body, 'base64').toString()).toBe('compressed hello')
    expect(zipped.headers).not.toHaveProperty('content-encoding')
  })

  it('streams a body past the answer cap as network.fetch.body events (streamBody)', async () => {
    const emit = vi.fn()
    const result = await network().dispatch(caller(), 'fetch', { url: `${base()}/big`, streamBody: true }, context(undefined, emit)) as Record<string, any>
    const parts = emit.mock.calls.filter(([event]) => event === 'network.fetch.body').map(([, payload]) => payload)
    const body = Buffer.concat(parts.map((part) => Buffer.from(part.data, 'base64')))
    expect(body.length).toBe(BACKEND_FETCH_MAX_BODY_BYTES + 5000)
    expect(parts.slice(0, -1).every((part) => part.more === true)).toBe(true)
    expect(parts.at(-1).more).toBe(false)
    expect(parts.every((part) => part.requestId === 'bridge:1')).toBe(true)
    expect(result).toMatchObject({ body: '', bodyStreamed: true, bodyBytes: BACKEND_FETCH_MAX_BODY_BYTES + 5000, truncated: false })
  })

  it('cuts a streamed body at the user limit, and streams all of it with no limit', async () => {
    limits = { ...limits, responseBytes: 1000 }
    const emit = vi.fn()
    const cut = await network().dispatch(caller(), 'fetch', { url: `${base()}/big`, streamBody: true }, context(undefined, emit)) as Record<string, any>
    expect(cut).toMatchObject({ bodyBytes: 1000, truncated: true })
    limits = { ...limits, responseBytes: null }
    const all = await network().dispatch(caller(), 'fetch', { url: `${base()}/big`, streamBody: true }, context()) as Record<string, any>
    expect(all).toMatchObject({ bodyBytes: BACKEND_FETCH_MAX_BODY_BYTES + 5000, truncated: false })
  })

  it('redacts a secret cut between two streamed chunks', async () => {
    resolver = ({ url, headers }) => ({ url, headers, redact: ['sekret-value'] })
    const emit = vi.fn()
    await network().dispatch(caller(), 'fetch', { url: `${base()}/secret-split`, streamBody: true }, context(undefined, emit))
    const body = Buffer.concat(emit.mock.calls.filter(([event]) => event === 'network.fetch.body')
      .map(([, payload]) => Buffer.from(payload.data, 'base64'))).toString()
    expect(body).not.toContain('sekret-value')
    expect(body).toContain('before')
    expect(body).toContain('after')
  })

  it('takes the longest timeout from the user limit, and any with no limit', async () => {
    limits = { ...limits, timeoutMs: 5_000 }
    await expect(network().dispatch(caller(), 'fetch', { url: base(), timeoutMs: 5_001 }, context())).rejects.toMatchObject({ code: 'INVALID_ARGUMENT' })
    limits = { ...limits, timeoutMs: null }
    const result = await network().dispatch(caller(), 'fetch', { url: `${base()}/echo`, timeoutMs: 600_000 }, context()) as Record<string, any>
    expect(result.status).toBe(200)
  })

  it('refuses invalid arguments', async () => {
    const cases: JsonValue[] = [{}, { url: 'ftp://127.0.0.1/' }, { url: base(), method: 'TRACE' }, { url: base(), timeoutMs: 120_001 }, { url: base(), streamBody: 'yes' }, { url: base(), extra: 1 }]
    for (const args of cases) {
      await expect(network().dispatch(caller(), 'fetch', args, context()), JSON.stringify(args)).rejects.toMatchObject({ code: 'INVALID_ARGUMENT' })
    }
    await expect(network().dispatch(caller(), 'nope', {}, context())).rejects.toMatchObject({ code: 'METHOD_NOT_FOUND' })
  })

  it('refuses a credential slot when no resolver is registered', async () => {
    const cases: JsonValue[] = [
      { url: `${base()}/bot{{secret.token}}/x` },
      { url: base(), headers: { authorization: 'Bearer {{secret.token}}' } },
      { url: base(), method: 'POST', body: '{"t":"{{secret.token}}"}' },
    ]
    for (const args of cases) {
      await expect(network().dispatch(caller(), 'fetch', args, context())).rejects.toMatchObject({ code: 'INVALID_ARGUMENT' })
    }
  })

  it('lets the Host resolver fill slots and redacts the secret from every answer', async () => {
    const secret = ['tok', 'en-', '42'].join('')
    resolver = vi.fn(({ url, headers, body }) => ({
      url: url.replace('{{secret.token}}', secret),
      headers: Object.fromEntries(Object.entries(headers).map(([k, v]) => [k, String(v).replace('{{secret.token}}', secret)])),
      ...(body === undefined ? {} : { body: body.replace('{{secret.token}}', secret) }),
      redact: [secret],
    }))
    const result = await network().dispatch(caller(), 'fetch', {
      url: `${base()}/bot{{secret.token}}/send`, method: 'POST', headers: { 'x-token': '{{secret.token}}' }, body: 'k={{secret.token}}',
    }, context()) as Record<string, any>
    const serialized = JSON.stringify(result)
    expect(serialized).not.toContain(secret)
    expect(JSON.parse(result.body)).toMatchObject({ path: '/bot[redacted]/send', body: 'k=[redacted]' })
    expect(result.headers['x-echo']).toBe('[redacted]')
    expect(result.url).toContain('/bot[redacted]/send')
    resolver = () => ({ refuse: 'not a channel host' })
    await expect(network().dispatch(caller(), 'fetch', { url: base() }, context())).rejects.toMatchObject({ code: 'CAPABILITY_DENIED', message: 'not a channel host' })
  })

  it('redacts a secret in its lowercased and percent-encoded forms too (item a)', async () => {
    const secret = ['Tok', '/en+', 'Ab 42?'].join('')
    resolver = ({ url, headers }) => ({ url: url.replace('{{secret.t}}', encodeURIComponent(secret)), headers, redact: [secret] })
    const result = await network().dispatch(caller(), 'fetch', { url: `${base()}/lower/{{secret.t}}` }, context()) as Record<string, any>
    const serialized = JSON.stringify(result)
    for (const form of [secret, encodeURIComponent(secret), encodeURIComponent(secret).toLowerCase()]) expect(serialized).not.toContain(form)
    expect(result.body).toBe('/lower/[redacted]')
    expect(result.url).toContain('/lower/[redacted]')
    expect(result.headers.location).toBe('/lower/[redacted]')
    expect(redactionForms(['Ab C'])).toEqual(expect.arrayContaining(['Ab C', 'ab c', 'Ab%20C', 'ab%20c']))
    // Mixed: the original case with lowercase hex, and + for a space (review item 2).
    expect(redactionForms(['Ab/C D'])).toEqual(expect.arrayContaining(['Ab%2fC%20D', 'Ab%2FC+D', 'Ab%2fC+D', 'ab%2fc+d']))
    expect(redactBuffer(Buffer.from('q=Ab%2fC+D&x=1'), redactionForms(['Ab/C D'])).toString()).toBe('q=[redacted]&x=1')
  })

  it('checks the declaration on the URL before replacement, and a resolver may not move the host', async () => {
    const calls: Array<Record<string, unknown>> = []
    resolver = (input) => {
      calls.push(input as never)
      return { url: input.url.replace('127.0.0.1', 'localhost'), headers: input.headers, redact: [] }
    }
    await expect(network().dispatch(caller(['127.0.0.1', 'localhost']), 'fetch', { url: `${base()}/echo` }, context()))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED', message: expect.stringContaining('may not change') })
    expect(calls[0]).toMatchObject({ kind: 'fetch', initialUrl: `${base()}/echo`, crossOriginRedirect: false })
    // An undeclared host never reaches the resolver, and its error names that host.
    calls.length = 0
    await expect(network().dispatch(caller(['api.example.com']), 'fetch', { url: `${base()}/{{secret.t}}` }, context()))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED', message: 'host 127.0.0.1 is not declared in permissions.network.hosts' })
    expect(calls).toHaveLength(0)
  })

  it('drops every header carrying a slot on a redirect to another origin, and tells the resolver', async () => {
    const secret = ['se', 'cret-', '9'].join('')
    const calls: Array<{ headers: Record<string, string>; crossOriginRedirect: boolean }> = []
    resolver = (input) => {
      calls.push({ headers: { ...input.headers }, crossOriginRedirect: input.crossOriginRedirect })
      return {
        url: input.url,
        headers: Object.fromEntries(Object.entries(input.headers).map(([k, v]) => [k, v.replace('{{secret.t}}', secret)])),
        redact: [secret],
      }
    }
    const to = encodeURIComponent(`http://localhost:${port}/echo`)
    const result = await network().dispatch(caller(['127.0.0.1', 'localhost']), 'fetch', {
      url: `${base()}/redirect?to=${to}`, headers: { 'x-token': 'Bot {{secret.t}}', 'x-plain': 'keep', authorization: 'Bearer x' },
    }, context()) as Record<string, any>
    expect(result.status).toBe(200)
    expect(calls).toHaveLength(2)
    expect(calls[0]).toMatchObject({ crossOriginRedirect: false, headers: { 'x-token': 'Bot {{secret.t}}' } })
    expect(calls[1].crossOriginRedirect).toBe(true)
    expect(calls[1].headers).toEqual({ 'x-plain': 'keep' })
    expect(result.headers['x-echo']).toBe('')
    expect(JSON.parse(result.body).auth).toBeNull()
  })
})

describe('redactBuffer', () => {
  it('replaces every occurrence', () => {
    expect(redactBuffer(Buffer.from('a SECRET b SECRET'), ['SECRET']).toString()).toBe('a [redacted] b [redacted]')
  })
})

describe('network.websocket', () => {
  let wss: WebSocketServer
  let wsPort = 0

  beforeEach(async () => {
    wss = new WebSocketServer({ port: 0, host: '127.0.0.1' })
    await new Promise<void>((resolve) => wss.once('listening', () => resolve()))
    wsPort = (wss.address() as AddressInfo).port
    wss.on('connection', (socket) => {
      socket.on('message', (data, isBinary) => {
        const text = data.toString()
        if (text === 'big') return socket.send('y'.repeat(70 * 1024))
        socket.send(isBinary ? data : `echo:${text}`, { binary: isBinary })
      })
    })
  })

  afterEach(async () => {
    for (const client of wss.clients) client.terminate()
    await new Promise<void>((resolve) => wss.close(() => resolve()))
  })

  async function open(net: BackendNetwork, emit = vi.fn(), signal?: AbortSignal) {
    const closed = net.dispatch(caller(), 'websocket_open', { url: `ws://127.0.0.1:${wsPort}/` }, context(signal, emit))
    await vi.waitFor(() => expect(emit).toHaveBeenCalledWith('network.websocket.open', expect.anything()))
    const socketId = (emit.mock.calls[0][1] as { socketId: string }).socketId
    return { closed, socketId, emit }
  }

  it('opens, pushes messages as events, sends and closes', async () => {
    const net = network()
    const { closed, socketId, emit } = await open(net)
    await expect(net.dispatch(caller(), 'websocket_send', { socketId, data: 'hi' }, context())).resolves.toEqual({ sent: true })
    await vi.waitFor(() => expect(emit).toHaveBeenCalledWith('network.websocket.message', { socketId, data: b64('echo:hi'), encoding: 'base64', text: true, more: false }))
    await net.dispatch(caller(), 'websocket_send', { socketId, data: Buffer.from([1, 2]).toString('base64'), encoding: 'base64' }, context())
    await vi.waitFor(() => expect(emit).toHaveBeenCalledWith('network.websocket.message', { socketId, data: 'AQI=', encoding: 'base64', text: false, more: false }))
    await net.dispatch(caller(), 'websocket_close', { socketId, code: 1000 }, context())
    await expect(closed).resolves.toMatchObject({ socketId, code: 1000 })
    expect(net.openSockets('acme.relay')).toBe(0)
    expect(rows).toContainEqual({ host: '127.0.0.1', outcome: 'allowed' })
  })

  it('splits a large message into parts', async () => {
    const net = network()
    const { closed, socketId, emit } = await open(net)
    await net.dispatch(caller(), 'websocket_send', { socketId, data: 'big' }, context())
    await vi.waitFor(() => {
      const parts = emit.mock.calls.filter(([event]) => event === 'network.websocket.message').map(([, payload]) => payload)
      expect(parts.length).toBeGreaterThan(1)
      expect(parts.at(-1).more).toBe(false)
      expect(parts.map((part: { data: string }) => Buffer.from(part.data, 'base64').toString()).join('')).toBe('y'.repeat(70 * 1024))
    })
    await net.dispatch(caller(), 'websocket_close', { socketId }, context())
    await closed
  })

  it('sends a text message of control characters at 4/3 of its size, not JSON-escaped (review item 1)', async () => {
    const net = network()
    const { socketId, emit, closed } = await open(net)
    const [server] = [...wss.clients]
    const payload = '\u0001'.repeat(64 * 1024)
    server.send(payload)
    await vi.waitFor(() => expect(emit.mock.calls.filter(([event]) => event === 'network.websocket.message').length).toBe(2))
    const parts = emit.mock.calls.filter(([event]) => event === 'network.websocket.message').map(([, value]) => value as { data: string; text: boolean })
    for (const part of parts) {
      expect(part.text).toBe(true)
      expect(Buffer.byteLength(JSON.stringify(part))).toBeLessThan(32 * 1024 * 4 / 3 + 200)
    }
    expect(parts.map((part) => Buffer.from(part.data, 'base64').toString()).join('')).toBe(payload)
    await net.dispatch(caller(), 'websocket_close', { socketId }, context())
    await closed
  })

  it('closes the socket when the open request is cancelled', async () => {
    const net = network()
    const controller = new AbortController()
    const { closed } = await open(net, vi.fn(), controller.signal)
    controller.abort()
    await expect(closed).rejects.toMatchObject({ code: 'USER_CANCELLED' })
    expect(net.openSockets('acme.relay')).toBe(0)
  })

  it('applies the credential resolver to send and redacts incoming messages', async () => {
    const secret = ['ws', '-se', 'cret'].join('')
    resolver = ({ url, headers, body }) => ({ url, headers, ...(body === undefined ? {} : { body: body.replace('{{secret.t}}', secret) }), redact: [secret] })
    const net = network()
    const { closed, socketId, emit } = await open(net)
    await net.dispatch(caller(), 'websocket_send', { socketId, data: 'id {{secret.t}}' }, context())
    await vi.waitFor(() => expect(emit).toHaveBeenCalledWith('network.websocket.message', { socketId, data: b64('echo:id [redacted]'), encoding: 'base64', text: true, more: false }))
    await net.dispatch(caller(), 'websocket_close', { socketId }, context())
    await closed
  })

  it('refuses undeclared hosts, plain ws to a DNS name, unknown sockets and slots without a resolver', async () => {
    const net = network()
    await expect(net.dispatch(caller(['api.example.com']), 'websocket_open', { url: `ws://127.0.0.1:${wsPort}/` }, context()))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    await expect(net.dispatch(caller(['api.example.com']), 'websocket_open', { url: 'ws://api.example.com/' }, context()))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    await expect(net.dispatch(caller(), 'websocket_send', { socketId: 'nope', data: 'x' }, context()))
      .rejects.toMatchObject({ code: 'INVALID_ARGUMENT' })
    await expect(net.dispatch(caller(), 'websocket_open', { url: `ws://127.0.0.1:${wsPort}/{{secret.t}}` }, context()))
      .rejects.toMatchObject({ code: 'INVALID_ARGUMENT' })
  })

  it('pauses reading while the backend\'s event backlog is over the bound, then resumes (review item 3)', async () => {
    const net = network()
    let backlog = BACKEND_WEBSOCKET_BACKPRESSURE_BYTES * 2
    let drain: (() => void) | null = null
    const eventBacklog = {
      bytes: () => backlog,
      drained: () => new Promise<boolean>((resolve) => { drain = () => { backlog = 0; resolve(true) } }),
    }
    const emit = vi.fn()
    const closed = net.dispatch(caller(), 'websocket_open', { url: `ws://127.0.0.1:${wsPort}/` }, context(undefined, emit, eventBacklog))
    await vi.waitFor(() => expect(emit).toHaveBeenCalledWith('network.websocket.open', expect.anything()))
    const socketId = (emit.mock.calls[0][1] as { socketId: string }).socketId
    const messages = (): number => emit.mock.calls.filter(([event]) => event === 'network.websocket.message').length
    const count = 400
    const [server] = [...wss.clients]
    for (let i = 0; i < count; i++) server.send('f'.repeat(4096))
    await vi.waitFor(() => expect(drain).not.toBeNull())
    await new Promise((resolve) => setTimeout(resolve, 100))
    expect(messages()).toBeLessThan(count)
    drain!()
    await vi.waitFor(() => expect(messages()).toBe(count))
    await net.dispatch(caller(), 'websocket_close', { socketId }, context())
    await closed
  })

  it('allows more sockets than the default with no limit set', async () => {
    limits = { ...limits, webSockets: null }
    const net = network()
    const opened = []
    for (let i = 0; i < BACKEND_WEBSOCKET_MAX_SOCKETS + 2; i++) opened.push(await open(net))
    expect(net.openSockets('acme.relay')).toBe(BACKEND_WEBSOCKET_MAX_SOCKETS + 2)
    for (const { socketId, closed } of opened) {
      await net.dispatch(caller(), 'websocket_close', { socketId }, context())
      await closed
    }
  })

  it(`allows at most ${BACKEND_WEBSOCKET_MAX_SOCKETS} sockets per plugin`, async () => {
    const net = network()
    const opened = []
    for (let i = 0; i < BACKEND_WEBSOCKET_MAX_SOCKETS; i++) opened.push(await open(net))
    await expect(net.dispatch(caller(), 'websocket_open', { url: `ws://127.0.0.1:${wsPort}/` }, context()))
      .rejects.toMatchObject({ code: 'RESOURCE_LIMIT' })
    for (const { socketId, closed } of opened) {
      await net.dispatch(caller(), 'websocket_close', { socketId }, context())
      await closed
    }
  })
})
