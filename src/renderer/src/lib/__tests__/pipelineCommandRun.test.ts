// One layer of command nodes against the real WS client and DAG engine, with
// a stand-in backend that runs a few at a time, as pipeline_command.py does.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createWsClient, type WsConstructor } from '../../../../shared/wsClient'
import { usePipelineDag } from '../../composables/usePipelineDag'
import { runCommandCalls, type CommandRunDeps } from '../pipelineCommandRun'
import type { GraphNode, PipelineGraph } from '../pipelineGraph'

const MIN = 60_000

/** Runs at most `cap` commands at once, each for `takesMs`; counts starts. */
function fakeBackend(cap: number, takesMs: number, exitCode: (command: string, start: number) => number = () => 0) {
  const starts: Record<string, number> = {}
  class Socket {
    static readonly CONNECTING = 0
    static readonly OPEN = 1
    readyState = 0
    private on = new Map<string, (ev: unknown) => void>()
    private queue: Array<() => void> = []
    private running = 0
    constructor() { queueMicrotask(() => { this.readyState = 1; this.on.get('open')?.({}) }) }
    addEventListener(type: string, cb: (ev: unknown) => void): void { this.on.set(type, cb) }
    close(): void { this.readyState = 3 }
    send(data: string): void {
      const req = JSON.parse(data) as { id: string; type: string; payload: { command: string } }
      const start = (): void => {
        this.running++
        const command = req.payload.command
        starts[command] = (starts[command] ?? 0) + 1
        const exit_code = exitCode(command, starts[command])
        setTimeout(() => {
          this.running--
          this.on.get('message')?.({ data: JSON.stringify({
            id: req.id, type: req.type, ok: true, error: null, timestamp: '',
            payload: { exit_code, timed_out: false, stdout: command, stderr: '', output: null, output_error: '', duration_ms: takesMs },
          }) })
          this.queue.shift()?.()
        }, takesMs)
      }
      if (this.running < cap) start()
      else this.queue.push(start)
    }
  }
  return { Socket: Socket as unknown as WsConstructor, starts }
}

async function layerOf(count: number, retry?: { maxTries: number; waitMs?: number }) {
  const commands: GraphNode[] = Array.from({ length: count }, (_, i) => ({
    id: `c${i}`, kind: 'command', position: { x: 0, y: 0 },
    command: { command: `seg ${i}`, timeoutMs: 10 * MIN }, ...(retry ? { retry } : {}),
  }))
  const graph: PipelineGraph = {
    version: 1,
    nodes: [{ id: 'trigger', kind: 'trigger', position: { x: 0, y: 0 } }, ...commands],
    edges: commands.map((c) => ({ id: `e-${c.id}`, from: 'trigger', to: c.id, kind: 'main' })),
  }
  const dag = usePipelineDag({
    send: async (type) => (type === 'pipelines.graph.get' ? { derived: false, graph } : {}),
    log: () => {},
    workspacePath: () => '/ws',
  })
  await dag.begin('p', [])
  return dag
}

function deps(dag: CommandRunDeps['dag'], Socket: WsConstructor, isCurrent = () => true): CommandRunDeps {
  const ws = createWsClient({ WebSocketImpl: Socket })
  ws.connect('ws://x')
  return { send: (type, payload, timeoutMs) => ws.send(type, payload, timeoutMs), dag, isCurrent, log: () => {}, sleep: (ms) => new Promise((r) => setTimeout(r, ms)) }
}

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers() })

describe('a layer of command nodes', () => {
  it('waits out the queue: 38 segments near their timeout, 8 at once, each run once', async () => {
    const dag = await layerOf(38, { maxTries: 2 })
    const backend = fakeBackend(8, 9.5 * MIN)
    const turn = dag.nextCall(0)
    if (turn?.kind !== 'command') throw new Error('no command turn')
    const done = runCommandCalls(turn.commands, '/ws', deps(dag, backend.Socket))
    await vi.advanceTimersByTimeAsync(5 * 9.5 * MIN + 1000)
    await done

    const states = Array.from({ length: 38 }, (_, i) => dag.nodeStates.value[`c${i}`])
    expect(states.filter((s) => s.status === 'done')).toHaveLength(38)
    expect(dag.nextCall(0)).toBeNull()
    expect(Object.values(backend.starts)).toEqual(Array(38).fill(1))
  })

  it('waits before another try, as long as its retry policy says', async () => {
    const dag = await layerOf(1, { maxTries: 2, waitMs: 30_000 })
    const backend = fakeBackend(8, 1000, (_c, start) => (start === 1 ? 1 : 0))
    const d = deps(dag, backend.Socket)
    for (const [wait, starts] of [[0, 1], [30_000, 2]]) {
      const turn = dag.nextCall(0)
      if (turn?.kind !== 'command') throw new Error('no command turn')
      const done = runCommandCalls(turn.commands, '/ws', d)
      if (wait) {
        await vi.advanceTimersByTimeAsync(wait - 1000)
        expect(backend.starts['seg 0']).toBe(starts - 1)
        // Under way meanwhile: nothing may take the run past it.
        expect(dag.nodeStates.value.c0.status).toBe('running')
      }
      await vi.advanceTimersByTimeAsync(5000)
      await done
      expect(backend.starts['seg 0']).toBe(starts)
    }
    expect(dag.nodeStates.value.c0.status).toBe('done')
  })

  it('drops an answer that comes after its run ended', async () => {
    const dag = await layerOf(1)
    const backend = fakeBackend(8, 1000)
    const turn = dag.nextCall(0)
    if (turn?.kind !== 'command') throw new Error('no command turn')
    const token = dag.runToken()
    const done = runCommandCalls(turn.commands, '/ws', deps(dag, backend.Socket, () => dag.runToken() === token))
    await dag.end('aborted')
    await dag.begin('p', [])
    await vi.advanceTimersByTimeAsync(2000)
    await done
    expect(dag.nodeStates.value.c0.status).toBe('pending')
  })
})
