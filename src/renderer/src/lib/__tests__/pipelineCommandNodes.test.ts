import { describe, expect, it } from 'vitest'
import { usePipelineDag } from '../../composables/usePipelineDag'
import {
  applyGraphOps,
  COMMAND_DEFAULT_TIMEOUT_MS,
  deriveStagesFromGraph,
  validateGraph,
  type CommandNodeConfig,
  type GraphNode,
  type PipelineGraph,
} from '../pipelineGraph'

function slot(id: string): GraphNode {
  return { id, kind: 'slot', label: id, position: { x: 0, y: 0 }, slot: { agentKey: 'claude', roleKey: '', label: id, kickoffBody: '' } }
}
function cmd(id: string, command: Partial<CommandNodeConfig> | undefined = { command: `run ${id}` }): GraphNode {
  return { id, kind: 'command', label: id, position: { x: 0, y: 0 }, command: command as CommandNodeConfig }
}

/** trigger → a → {c1, c2, c3} → b: three command nodes on one layer. */
function graph(opts: { retry?: number; errorEdge?: boolean } = {}): PipelineGraph {
  const g: PipelineGraph = {
    version: 1,
    nodes: [
      { id: 'trigger', kind: 'trigger', position: { x: 0, y: 0 } },
      slot('a'),
      cmd('c1'),
      { ...cmd('c2'), command: { command: 'run c2', cwd: '/elsewhere', timeoutMs: 5000 } },
      cmd('c3'),
      slot('b'),
    ],
    edges: [
      { id: 'e-trigger-a', from: 'trigger', to: 'a', kind: 'main' },
      ...['c1', 'c2', 'c3'].flatMap((c) => [
        { id: `e-a-${c}`, from: 'a', to: c, kind: 'main' as const },
        { id: `e-${c}-b`, from: c, to: 'b', kind: 'main' as const },
      ]),
    ],
  }
  if (opts.retry) g.nodes[2].retry = { maxTries: opts.retry }
  if (opts.errorEdge) {
    g.nodes.push(slot('alert'))
    g.edges.push({ id: 'x-c1-alert', from: 'c1', to: 'alert', kind: 'error' })
  }
  return g
}

function dagFor(g: PipelineGraph) {
  const dag = usePipelineDag({
    send: async (type) => (type === 'pipelines.graph.get' ? { derived: false, graph: g } : {}),
    log: () => {},
    workspacePath: () => '/ws',
  })
  return { dag, stages: deriveStagesFromGraph(g) }
}

async function afterA(g: PipelineGraph) {
  const t = dagFor(g)
  await t.dag.begin('p', t.stages)
  t.dag.slotStarted(0, 'a', 'pane-a')
  t.dag.slotFinished(0, 'a', 'a did it')
  return t
}

describe('the graph takes command nodes', () => {
  it('accepts a well-formed one, with retry and an error edge', () => {
    expect(validateGraph(graph({ retry: 2, errorEdge: true }))).toEqual([])
  })

  it.each([
    [null],
    [{}],
    [{ command: '  ' }],
    [{ command: 'ls', cwd: 3 }],
    [{ command: 'ls', timeoutMs: 999 }],
    [{ command: 'ls', timeoutMs: 1.5e3 + 0.5 }],
    [{ command: 'ls', extra: 1 }],
    [{ command: 'ls', cwd: 'sub/folder' }],
    [{ command: 'x'.repeat(8001) }],
  ])('refuses a malformed config %j', (config) => {
    const g = graph()
    g.nodes[2] = cmd('c1', config as Partial<CommandNodeConfig>)
    expect(validateGraph(g).some((e) => e.includes('command node c1'))).toBe(true)
  })

  it.each(['', '/tmp', '~', '~/video', 'C:\\work', '\\\\host\\share'])('accepts cwd %j', (cwd) => {
    const g = graph()
    g.nodes[2] = cmd('c1', { command: 'ls', cwd })
    expect(validateGraph(g)).toEqual([])
  })

  it('merges a partial command on update_node', () => {
    const g = applyGraphOps(graph(), [{ op: 'update_node', id: 'c1', command: { cwd: '/tmp' } }])
    expect(g.nodes.find((n) => n.id === 'c1')?.command).toEqual({ command: 'run c1', cwd: '/tmp' })
  })
})

describe('a run takes one layer of command nodes together', () => {
  it('hands every pending command of the layer over at once, lines verbatim', async () => {
    const t = await afterA(graph())
    expect(t.dag.nextCall(1)).toEqual({
      kind: 'command', nodeId: 'c1', commands: [
        { nodeId: 'c1', label: 'c1', command: 'run c1', cwd: '', timeoutMs: COMMAND_DEFAULT_TIMEOUT_MS },
        { nodeId: 'c2', label: 'c2', command: 'run c2', cwd: '/elsewhere', timeoutMs: 5000 },
        { nodeId: 'c3', label: 'c3', command: 'run c3', cwd: '', timeoutMs: COMMAND_DEFAULT_TIMEOUT_MS },
      ],
    })
  })

  it('goes on to the next stage once all of them are done', async () => {
    const t = await afterA(graph())
    for (const c of ['c1', 'c2', 'c3']) {
      t.dag.callStarted(c)
      t.dag.callFinished(c, { status: 'done', output: { ok: c } })
    }
    expect(t.dag.nextCall(1)).toBeNull()
  })

  it('runs a failed command again while its retry policy has tries left', async () => {
    const t = await afterA(graph({ retry: 2 }))
    for (const c of ['c1', 'c2', 'c3']) t.dag.callStarted(c)
    t.dag.callFinished('c1', { status: 'failed', error: 'exit 1' })
    t.dag.callFinished('c2', { status: 'done' })
    t.dag.callFinished('c3', { status: 'done' })
    const again = t.dag.nextCall(1)
    expect(again?.kind === 'command' && again.commands.map((c) => c.nodeId)).toEqual(['c1'])
  })

  it('takes the error edge of a failed command with no tries left', async () => {
    const t = await afterA(graph({ errorEdge: true }))
    for (const c of ['c1', 'c2', 'c3']) t.dag.callStarted(c)
    t.dag.callFinished('c1', { status: 'failed', error: 'exit 2' })
    t.dag.callFinished('c2', { status: 'done' })
    t.dag.callFinished('c3', { status: 'done' })
    expect(t.dag.nextCall(1)).toBeNull()
    expect(t.dag.nodeStates.value.c1).toMatchObject({ status: 'failed', errorRouted: true })
  })
})

describe('a pipeline of command nodes alone', () => {
  /** trigger → {c1, c2} → c3: no slot node, so no stage at all. */
  const onlyCommands = (): PipelineGraph => ({
    version: 1,
    nodes: [{ id: 'trigger', kind: 'trigger', position: { x: 0, y: 0 } }, cmd('c1'), cmd('c2'), cmd('c3')],
    edges: [
      { id: 'e-trigger-c1', from: 'trigger', to: 'c1', kind: 'main' },
      { id: 'e-trigger-c2', from: 'trigger', to: 'c2', kind: 'main' },
      { id: 'e-c1-c3', from: 'c1', to: 'c3', kind: 'main' },
      { id: 'e-c2-c3', from: 'c2', to: 'c3', kind: 'main' },
    ],
  })

  it('has work to run though it derives no stage', async () => {
    const t = dagFor(onlyCommands())
    expect(t.stages).toEqual([])
    expect(await t.dag.hasCallNodes('p', t.stages)).toBe(true)
  })

  it('an empty pipeline has none', async () => {
    const t = dagFor({ version: 1, nodes: [{ id: 'trigger', kind: 'trigger', position: { x: 0, y: 0 } }], edges: [] })
    expect(await t.dag.hasCallNodes('p', [])).toBe(false)
  })

  it('runs layer by layer before the run completes', async () => {
    const t = dagFor(onlyCommands())
    expect(await t.dag.begin('p', t.stages)).toBe(0)
    const first = t.dag.nextCall(0)
    expect(first?.kind === 'command' && first.commands.map((c) => c.nodeId)).toEqual(['c1', 'c2'])
    for (const c of ['c1', 'c2']) {
      t.dag.callStarted(c)
      t.dag.callFinished(c, { status: 'done' })
    }
    const second = t.dag.nextCall(0)
    expect(second?.kind === 'command' && second.commands.map((c) => c.nodeId)).toEqual(['c3'])
    t.dag.callStarted('c3')
    t.dag.callFinished('c3', { status: 'done' })
    expect(t.dag.nextCall(0)).toBeNull()
  })
})
