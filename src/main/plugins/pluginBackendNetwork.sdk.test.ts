// The Python SDK's network_fetch (backend/navide_plugin_sdk/host_bridge.py) against the
// Host's real network port: parts joined whole, secrets cut between parts redacted, the
// user's response limit an error.
import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { createServer, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { BACKEND_WEBSOCKET_CHUNK_BYTES, BackendNetwork, type BackendNetworkLimits } from './pluginBackendNetwork'
import type { PlansBridgeContext } from './plansBridge'
import { PlansBridgeError } from './plansBridge'

const MB = 1024 * 1024
const ROOT = join(__dirname, '../../..')
const SCRIPT = join(__dirname, 'test-fixtures/sdk-network-fetch.py')
const blob = (size: number): Buffer => Buffer.alloc(size, 'ab')
const sha = (bytes: Buffer): string => createHash('sha256').update(bytes).digest('hex')
// "sekret-value" straddles the first 32 KiB part boundary, and is sent in two writes.
const SPLIT_AT = BACKEND_WEBSOCKET_CHUNK_BYTES - 5
const splitHead = Buffer.concat([Buffer.alloc(SPLIT_AT, 'h'), Buffer.from('sekret')])
const splitTail = Buffer.from('-value after')

let server: Server
let port = 0

beforeAll(async () => {
  server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://x')
    if (url.pathname === '/secret-split') {
      response.writeHead(200)
      response.write(splitHead)
      setTimeout(() => response.end(splitTail), 20)
      return
    }
    response.writeHead(200)
    response.end(blob(Number(url.searchParams.get('size'))))
  })
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
  port = (server.address() as AddressInfo).port
})

afterAll(() => new Promise<void>((resolve) => server.close(() => resolve())))

type Done = { url: string, bytes?: number, sha256?: string, secret?: boolean, error?: string }

async function fetchFromPython(urls: string[], limits: BackendNetworkLimits): Promise<Done[]> {
  const network = new BackendNetwork({
    record: () => undefined,
    resolver: () => ({ url, headers }) => ({ url, headers, redact: ['sekret-value'] }),
    lookup: ((_host: string, _options: unknown, callback: (error: null, addresses: unknown) => void) =>
      callback(null, [{ address: '127.0.0.1', family: 4 }])) as never,
    limits: () => limits,
  })
  const child = spawn('python3', ['-I', '-c', `import sys; sys.path.insert(0, ${JSON.stringify(join(ROOT, 'backend'))}); sys.argv = sys.argv[1:]; exec(open(sys.argv[0]).read())`, SCRIPT, ...urls], { stdio: ['pipe', 'pipe', 'inherit'] })
  const send = (frame: unknown): void => { child.stdin.write(`${JSON.stringify(frame)}\n`) }
  const done: Done[] = []
  try {
    await new Promise<void>((resolve, reject) => {
      child.on('error', reject)
      createInterface({ input: child.stdout }).on('line', (line) => {
        const frame = JSON.parse(line)
        if (frame.done) {
          done.push(frame.done)
          if (done.length === urls.length) resolve()
          return
        }
        const origin = frame.params.origin
        const context = {
          runtime: { pluginId: 'acme.relay', packageVersion: '1.0.0', workspaceId: 'ws', instanceId: 'i', contributionKey: 'k', hostWindowId: 'w', initiator: { kind: 'user', id: 'u' } },
          requestId: frame.id,
          signal: new AbortController().signal,
          emit: (event: string, payload: unknown) => send({ jsonrpc: '2.0', method: 'navide/host/event', params: { origin, event, payload } }),
        } as unknown as PlansBridgeContext
        network.dispatch({ pluginId: 'acme.relay', packageVersion: '1.0.0', workspace: '/ws', hosts: ['127.0.0.1'] }, 'fetch', frame.params.arguments, context)
          .then((value) => send({ jsonrpc: '2.0', id: frame.id, result: { resultType: 'complete', value } }))
          .catch((error: unknown) => send({ jsonrpc: '2.0', id: frame.id, error: { code: 1000, message: 'failed', data: { code: error instanceof PlansBridgeError ? error.code : 'BACKEND_UNAVAILABLE' } } }))
      })
    })
  } finally {
    child.stdin.end()
    child.kill()
  }
  return done
}

const limits: BackendNetworkLimits = { timeoutMs: 120_000, requests: 64, webSockets: 64, responseBytes: 16 * MB }

describe('navide_plugin_sdk network_fetch over the Host network port', () => {
  it('returns 1 MB and 10 MB bodies whole', async () => {
    const urls = [1 * MB, 10 * MB].map((size) => `http://127.0.0.1:${port}/blob?size=${size}`)
    const done = await fetchFromPython(urls, limits)
    for (const [url, size] of [[urls[0], 1 * MB], [urls[1], 10 * MB]] as const) {
      expect(done.find((d) => d.url === url)).toMatchObject({ bytes: size, sha256: sha(blob(size)) })
    }
  }, 60_000)

  it('redacts a secret cut between two parts', async () => {
    const [done] = await fetchFromPython([`http://127.0.0.1:${port}/secret-split`], limits)
    expect(done.error).toBeUndefined()
    expect(done.secret).toBe(false)
    expect(done.bytes).toBeGreaterThan(BACKEND_WEBSOCKET_CHUNK_BYTES)
  }, 30_000)

  it('is an error past the user response limit', async () => {
    const [done] = await fetchFromPython([`http://127.0.0.1:${port}/blob?size=${2 * MB}`], { ...limits, responseBytes: 1 * MB })
    expect(done).toMatchObject({ error: 'RESPONSE_TOO_LARGE' })
  }, 30_000)
})
