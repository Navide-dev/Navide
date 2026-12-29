import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { createWsClient, type WsClientStatus } from './wsClient'

// Same minimal WebSocket stand-in the useBackend tests use: records instances,
// lets a test flip readyState and fire events.
class FakeWebSocket {
  static CONNECTING = 0
  static OPEN = 1
  static CLOSING = 2
  static CLOSED = 3
  static instances: FakeWebSocket[] = []

  url: string
  readyState = FakeWebSocket.CONNECTING
  sent: string[] = []
  closed = false
  private listeners = new Map<string, Set<(ev: unknown) => void>>()

  constructor(url: string) {
    this.url = url
    FakeWebSocket.instances.push(this)
  }

  addEventListener(type: string, cb: (ev: unknown) => void): void {
    let set = this.listeners.get(type)
    if (!set) { set = new Set(); this.listeners.set(type, set) }
    set.add(cb)
  }

  send(data: string): void { this.sent.push(data) }

  closeCode?: number
  closeReason?: string

  close(code?: number, reason?: string): void {
    this.closed = true
    this.closeCode = code
    this.closeReason = reason
    this.readyState = FakeWebSocket.CLOSED
    this.fire('close', {})
  }

  /** A server-pushed event, as `terminal.output` arrives. */
  push(type: string): void {
    this.fire('message', { data: JSON.stringify({ id: '', type, payload: {}, timestamp: '' }) })
  }

  fire(type: string, ev: unknown): void {
    this.listeners.get(type)?.forEach((cb) => cb(ev))
  }

  open(): void {
    this.readyState = FakeWebSocket.OPEN
    this.fire('open', {})
  }

  lastReq(): { id: string; type: string; payload: unknown } {
    return JSON.parse(this.sent[this.sent.length - 1])
  }

  reply(id: string, type: string, payload: unknown, ok = true): void {
    this.fire('message', {
      data: JSON.stringify({ id, type: `${type}.result`, ok, payload, error: null, timestamp: '' })
    })
  }
}

describe('createWsClient', () => {
  const URL = 'ws://127.0.0.1:8765/ws'
  let statuses: WsClientStatus[]

  beforeEach(() => {
    vi.useFakeTimers()
    FakeWebSocket.instances = []
    statuses = []
    vi.stubGlobal('WebSocket', FakeWebSocket)
  })

  afterEach(() => {
    vi.runOnlyPendingTimers()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  function makeClient() {
    return createWsClient({ onStatus: (s) => statuses.push(s) })
  }

  it('connects and reports connecting → connected', () => {
    const c = makeClient()
    c.connect(URL)
    expect(statuses).toEqual(['connecting'])
    expect(FakeWebSocket.instances).toHaveLength(1)
    FakeWebSocket.instances[0].open()
    expect(statuses).toEqual(['connecting', 'connected'])
  })

  it('round-trips a request to a response by id', async () => {
    const c = makeClient()
    c.connect(URL)
    const sock = FakeWebSocket.instances[0]
    sock.open()
    const p = c.send('fs.read_file', { rel_path: 'a.txt' })
    const req = sock.lastReq()
    expect(req.type).toBe('fs.read_file')
    sock.reply(req.id, 'fs.read_file', { content: 'hi' })
    await expect(p).resolves.toMatchObject({ ok: true, payload: { content: 'hi' } })
  })

  it('queues sends made before open and flushes them on connect', async () => {
    const c = makeClient()
    c.connect(URL)
    const sock = FakeWebSocket.instances[0]
    const p = c.send('fs.list_dir', {})
    expect(sock.sent).toHaveLength(0) // parked in the queue
    sock.open()
    expect(sock.sent).toHaveLength(1) // flushed
    const req = sock.lastReq()
    sock.reply(req.id, 'fs.list_dir', { entries: [] })
    await expect(p).resolves.toMatchObject({ ok: true })
  })

  it('rechecks a queued request before dispatch and drops a stale denial', async () => {
    const c = makeClient()
    c.connect(URL)
    const sock = FakeWebSocket.instances[0]
    const beforeDispatch = vi.fn(() => false)
    const p = c.send('fs.write_file', {}, 10_000, { beforeDispatch })
    sock.open()
    expect(beforeDispatch).toHaveBeenCalledTimes(1)
    expect(sock.sent).toHaveLength(0)
    await expect(p).rejects.toThrow('request denied before dispatch')
  })

  it('dispatches server-pushed events by type', () => {
    const c = makeClient()
    c.connect(URL)
    const sock = FakeWebSocket.instances[0]
    sock.open()
    const seen: unknown[] = []
    c.on('git.changed', (p) => seen.push(p))
    sock.fire('message', {
      data: JSON.stringify({ id: 'evt', type: 'git.changed', payload: { workspace_path: '/repo' }, timestamp: '' })
    })
    expect(seen).toEqual([{ workspace_path: '/repo' }])
  })

  it('reconnects with backoff after an unexpected close', () => {
    const c = makeClient()
    c.connect(URL)
    FakeWebSocket.instances[0].open()
    FakeWebSocket.instances[0].close()
    expect(statuses).toContain('disconnected')
    vi.advanceTimersByTime(1_500) // first backoff step
    expect(FakeWebSocket.instances).toHaveLength(2)
  })

  it('reset() tears down without reconnecting and rejects in-flight with the reason', async () => {
    const c = makeClient()
    c.connect(URL)
    const sock = FakeWebSocket.instances[0]
    sock.open()
    const inflight = c.send('fs.read_file', {}).catch((e: Error) => e)
    c.reset('backend changed')
    await expect(inflight).resolves.toMatchObject({ message: 'backend changed' })
    expect(sock.closed).toBe(true)
    vi.advanceTimersByTime(60_000)
    expect(FakeWebSocket.instances).toHaveLength(1) // no reconnect scheduled
  })

  it('markErrored() makes sends fail fast instead of queueing', async () => {
    const c = makeClient()
    c.connect(URL)
    c.reset('backend gone')
    c.markErrored()
    await expect(c.send('fs.read_file', {})).rejects.toThrow('ws not open')
  })

  it('isHealthyFor reflects the current url and socket state', () => {
    const c = makeClient()
    c.connect(URL)
    FakeWebSocket.instances[0].open()
    expect(c.isHealthyFor(URL)).toBe(true)
    expect(c.isHealthyFor('ws://other/ws')).toBe(false)
    c.reset('x')
    expect(c.isHealthyFor(URL)).toBe(false)
  })

  it('never probes an idle socket and never closes one from this side', async () => {
    const c = makeClient()
    c.connect(URL)
    const sock = FakeWebSocket.instances[0]
    sock.open()
    // A backend saturated by terminal output answers late or not at all. That
    // is not this client's call to make: it sends nothing unprompted, and the
    // socket is only ever closed by the peer (or by reset/dispose).
    await vi.advanceTimersByTimeAsync(300_000)
    expect(sock.sent).toEqual([])
    expect(sock.closed).toBe(false)
    expect(statuses).toEqual(['connecting', 'connected'])
  })

  it('reconnects immediately on reconnectNow, without waiting out the backoff', async () => {
    const c = makeClient()
    c.connect(URL)
    const first = FakeWebSocket.instances[0]
    first.open()

    c.reconnectNow('system resumed')

    // A new socket exists right away — no timer had to fire.
    expect(FakeWebSocket.instances).toHaveLength(2)
    expect(first.closed).toBe(true)
    expect(statuses).toEqual(['connecting', 'connected', 'disconnected', 'connecting'])

    // The discarded socket's close must not schedule a competing reconnect.
    await vi.advanceTimersByTimeAsync(30_000)
    expect(FakeWebSocket.instances).toHaveLength(2)
  })

  it('a superseded socket no longer emits messages', () => {
    const c = makeClient()
    c.connect(URL)
    const first = FakeWebSocket.instances[0]
    first.open()
    const seen: unknown[] = []
    c.on('agent_msg.deliver', (p) => seen.push(p))

    c.reconnectNow('system resumed')
    const second = FakeWebSocket.instances[1]
    second.open()

    // The old TCP side can still deliver a broadcast after the swap; only
    // the active socket may reach the listeners, or every event lands twice.
    first.push('agent_msg.deliver')
    expect(seen).toHaveLength(0)
    second.push('agent_msg.deliver')
    expect(seen).toHaveLength(1)
  })

  it('connect() to the same url keeps a socket that is already open or connecting', () => {
    const c = makeClient()
    c.connect(URL)
    c.connect(URL) // second caller racing the first (init() vs backend:changed)
    expect(FakeWebSocket.instances).toHaveLength(1)
    const sock = FakeWebSocket.instances[0]
    sock.open()
    c.connect(URL)
    expect(FakeWebSocket.instances).toHaveLength(1)
    expect(sock.closed).toBe(false)
    expect(statuses).toEqual(['connecting', 'connected'])
  })

  it('connect() to another url closes the socket it replaces and rejects its in-flight requests', async () => {
    const c = makeClient()
    c.connect(URL)
    const first = FakeWebSocket.instances[0]
    first.open()
    const seen: unknown[] = []
    c.on('git.changed', (p) => seen.push(p))
    const inflight = c.send('fs.read_file', {}).catch((e: Error) => e)

    c.connect('ws://127.0.0.1:9999/ws')
    expect(FakeWebSocket.instances).toHaveLength(2)
    expect(first.closed).toBe(true)
    await expect(inflight).resolves.toMatchObject({ message: 'socket superseded' })

    first.push('git.changed')
    expect(seen).toHaveLength(0)
    // The replaced socket's close must not schedule a competing reconnect.
    await vi.advanceTimersByTimeAsync(30_000)
    expect(FakeWebSocket.instances).toHaveLength(2)
  })

  it('handles a replayed event once, across a reconnect', () => {
    const c = makeClient()
    c.connect(URL)
    FakeWebSocket.instances[0].open()
    const seen: unknown[] = []
    for (const type of ['agent.activity', 'git.changed']) c.on(type, (p) => seen.push([type, p]))
    const event = (id: string, type: string, payload: unknown) =>
      FakeWebSocket.instances[FakeWebSocket.instances.length - 1].fire('message', {
        data: JSON.stringify({ id, type, payload, timestamp: '' }),
      })
    event('e1', 'agent.activity', 1)
    c.reconnectNow('system resumed')
    FakeWebSocket.instances[1].open()
    event('e1', 'agent.activity', 1) // sent again: the backend cannot tell it arrived
    event('e2', 'agent.activity', 2)
    // Without an id, or of a kind that is never replayed: as before.
    event('', 'agent.activity', 3)
    event('', 'agent.activity', 3)
    event('g1', 'git.changed', 4)
    event('g1', 'git.changed', 4)
    expect(seen).toEqual([
      ['agent.activity', 1], ['agent.activity', 2], ['agent.activity', 3], ['agent.activity', 3],
      ['git.changed', 4], ['git.changed', 4],
    ])
  })

  it('forgets the oldest event ids first once it holds too many', () => {
    const c = makeClient()
    c.connect(URL)
    FakeWebSocket.instances[0].open()
    let count = 0
    c.on('agent.activity', () => { count += 1 })
    const event = (id: string) => FakeWebSocket.instances[0].fire('message', {
      data: JSON.stringify({ id, type: 'agent.activity', payload: {}, timestamp: '' }),
    })
    for (let i = 0; i <= 5000; i++) event(`e${i}`)
    expect(count).toBe(5001)
    event('e5000')
    event('e1')
    expect(count).toBe(5001)
    event('e0')
    expect(count).toBe(5002)
  })

  it('ignores reconnectNow after dispose', () => {
    const c = makeClient()
    c.connect(URL)
    FakeWebSocket.instances[0].open()
    c.dispose('shutting down')
    c.reconnectNow('system resumed')
    expect(FakeWebSocket.instances).toHaveLength(1)
  })
})
