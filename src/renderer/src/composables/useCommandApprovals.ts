// Which pipeline command lines the user approved (pipeline_command.py). A
// command node runs only once its exact command and cwd were approved here,
// through a confirmation only the main process mints for a window. Module
// state, so the canvas cards and the Inspector read the same answer.
import { reactive } from 'vue'
import { canonicalJson } from '../../../shared/canonicalJson'
import type { GraphNode } from '../lib/pipelineGraph'
import type { useBackend } from './useBackend'

type Send = ReturnType<typeof useBackend>['send']

export const COMMAND_APPROVE_ACTION = 'pipeline.command.approve'

const approved = reactive(new Map<string, boolean>())

function keyOf(command: string, cwd: string): string {
  return canonicalJson({ command, cwd })
}

/** true / false once known; undefined while it has not been read. */
export function commandApproved(node: GraphNode): boolean | undefined {
  if (node.kind !== 'command' || !node.command) return undefined
  return approved.get(keyOf(node.command.command, node.command.cwd ?? ''))
}

/** Read the approval of every command node in `nodes` from the backend. */
export async function refreshCommandApprovals(send: Send, nodes: readonly GraphNode[]): Promise<void> {
  const commands = nodes
    .filter((n) => n.kind === 'command' && n.command?.command)
    .map((n) => ({ command: n.command!.command, cwd: n.command!.cwd ?? '' }))
  if (!commands.length) return
  try {
    const resp = await send<{ approved?: boolean[] }>('pipeline.command.approvals', { commands })
    const answer = resp.payload?.approved
    if (!resp.ok || !Array.isArray(answer)) return
    commands.forEach((c, i) => approved.set(keyOf(c.command, c.cwd), answer[i] === true))
  } catch {
    // Unknown stays unknown; the run itself still refuses an unapproved line.
  }
}

/** Approve `command` in `cwd` ('' is the run's workspace). '' on success,
 *  else why not. */
export async function approveCommand(send: Send, command: string, cwd: string): Promise<string> {
  const subject = keyOf(command, cwd)
  const confirm = await window.agentTeam?.trustConfirm(COMMAND_APPROVE_ACTION, '', subject)
  if (!confirm) return 'this window cannot confirm the approval'
  try {
    const resp = await send(COMMAND_APPROVE_ACTION, { command, cwd, confirm })
    if (!resp.ok) return resp.error?.message ?? 'the approval failed'
  } catch (err) {
    return err instanceof Error ? err.message : String(err)
  }
  approved.set(subject, true)
  return ''
}
