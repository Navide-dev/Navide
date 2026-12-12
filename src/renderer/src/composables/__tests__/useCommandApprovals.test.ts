// What the canvas and the Inspector know about command nodes' approvals: the
// folder each line runs in here, and that approving covers that folder.
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  approveAllCommands, approveCommand, commandApproved, commandChanged, commandFiles, commandFolder, refreshCommandApprovals,
} from '../useCommandApprovals'
import type { GraphNode } from '../../lib/pipelineGraph'

const node = (command: string, cwd?: string): GraphNode => ({
  id: command, kind: 'command', position: { x: 0, y: 0 }, command: { command, ...(cwd === undefined ? {} : { cwd }) },
})
type Sent = { type: string; payload: Record<string, unknown> }
/** A backend where lines are approved per folder; `/link` leads to `/real`. */
function backend(approvedIn: Record<string, string[]> = {}, scripts: Record<string, Record<string, string>> = {},
  changedIn: Record<string, string[]> = {}) {
  const sent: Sent[] = []
  const send = vi.fn(async (type: string, payload: Record<string, unknown> = {}) => {
    sent.push({ type, payload })
    if (type === 'pipeline.command.approve') return { ok: true, payload: { ok: true }, error: null }
    const commands = payload.commands as Array<{ command: string; cwd: string }>
    const folders = commands.map((c) => (c.cwd || String(payload.workspace_path)).replace('/link', '/real'))
    const approved = commands.map((c, i) => !!approvedIn[folders[i]]?.includes(c.command))
    const files = commands.map((c) => scripts[c.command] ?? {})
    const changed = commands.map((c) => changedIn[c.command] ?? [])
    return { ok: true, payload: { ok: true, approved, folders, files, changed }, error: null }
  })
  return { send: send as never, sent }
}

afterEach(() => { vi.unstubAllGlobals() })

describe('command approvals', () => {
  it('an approval in one workspace is not shown in another', async () => {
    const { send } = backend({ '/a': ['sh qc.sh'] })
    const qc = node('sh qc.sh')
    await refreshCommandApprovals(send, [qc], '/a')
    expect(commandApproved(qc)).toBe(true)
    await refreshCommandApprovals(send, [qc], '/b')
    expect(commandApproved(qc)).toBe(false)
    expect(commandFolder(qc)).toBe('/b')
  })

  it('approves the folder it shows, links resolved, and names the workspace', async () => {
    const { send, sent } = backend()
    const trustConfirm = vi.fn(async (..._a: unknown[]) => ({ nonce: 'n', expires: '1', mac: 'm' }))
    vi.stubGlobal('window', { agentTeam: { trustConfirm } })
    const linked = node('pwd', '/link')
    await refreshCommandApprovals(send, [linked], '/ws')
    expect(commandFolder(linked)).toBe('/real')
    expect(await approveCommand(send, 'pwd', '/link')).toBe('')
    expect(trustConfirm).toHaveBeenCalledWith('pipeline.command.approve', '', '{"command":"pwd","cwd":"/real","files":{}}')
    expect(sent.at(-1)?.payload).toMatchObject({ command: 'pwd', cwd: '/link', workspace_path: '/ws' })
    expect(commandApproved(linked)).toBe(true)
  })

  it('confirms the scripts the line names as shown, and says which changed', async () => {
    const sha = 'a'.repeat(64)
    const { send } = backend({}, { 'python3 qc.py': { '/ws/qc.py': sha } }, { 'python3 qc.py': ['/ws/qc.py'] })
    const trustConfirm = vi.fn(async (..._a: unknown[]) => ({ nonce: 'n', expires: '1', mac: 'm' }))
    vi.stubGlobal('window', { agentTeam: { trustConfirm } })
    const qc = node('python3 qc.py')
    await refreshCommandApprovals(send, [qc], '/ws')
    expect(commandFiles(qc)).toEqual({ '/ws/qc.py': sha })
    expect(commandChanged(qc)).toEqual(['/ws/qc.py'])
    expect(await approveCommand(send, 'python3 qc.py', '')).toBe('')
    expect(trustConfirm).toHaveBeenCalledWith('pipeline.command.approve', '',
      `{"command":"python3 qc.py","cwd":"/ws","files":{"/ws/qc.py":"${sha}"}}`)
    expect(commandApproved(qc)).toBe(true)
    expect(commandChanged(qc)).toEqual([])
  })

  it('reads a line it does not know before approving it, so it confirms the folder it runs in', async () => {
    const { send, sent } = backend()
    const trustConfirm = vi.fn(async (..._a: unknown[]) => ({ nonce: 'n', expires: '1', mac: 'm' }))
    vi.stubGlobal('window', { agentTeam: { trustConfirm } })
    await refreshCommandApprovals(send, [], '/ws')
    expect(await approveCommand(send, 'not read yet', '')).toBe('')
    expect(sent.map((s) => s.type)).toEqual(['pipeline.command.approvals', 'pipeline.command.approve'])
    expect(trustConfirm).toHaveBeenCalledWith('pipeline.command.approve', '', '{"command":"not read yet","cwd":"/ws","files":{}}')
  })

  it('approves every unapproved command of a pipeline in one go', async () => {
    const { send, sent } = backend({ '/ws': ['ls'] })
    const trustConfirm = vi.fn(async (..._a: unknown[]) => ({ nonce: 'n', expires: '1', mac: 'm' }))
    vi.stubGlobal('window', { agentTeam: { trustConfirm } })
    const nodes = [node('ls'), node('sh a.sh'), node('sh b.sh', '/other'), node('sh a.sh')]
    await refreshCommandApprovals(send, nodes, '/ws')
    expect(await approveAllCommands(send, nodes)).toEqual([])
    const approvals = sent.filter((s) => s.type === 'pipeline.command.approve').map((s) => [s.payload.command, s.payload.cwd])
    expect(approvals).toEqual([['sh a.sh', ''], ['sh b.sh', '/other']])
    expect(nodes.map(commandApproved)).toEqual([true, true, true, true])
  })

  it('reads more command nodes than one request takes', async () => {
    const { send, sent } = backend({ '/big': ['c1100'] })
    const nodes = Array.from({ length: 1101 }, (_, i) => node(`c${i}`))
    await refreshCommandApprovals(send, nodes, '/big')
    expect(sent.map((s) => (s.payload.commands as unknown[]).length)).toEqual([500, 500, 101])
    expect(commandApproved(nodes[0])).toBe(false)
    expect(commandApproved(nodes[1100])).toBe(true)
  })
})
