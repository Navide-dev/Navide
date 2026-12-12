// Which pipeline command lines the user approved (pipeline_command.py). A
// command node runs only once its exact command was approved here for the
// folder it runs in, through a confirmation only the main process mints for a
// window. Module state, so the canvas cards and the Inspector read the same
// answer.
import { reactive, ref } from 'vue'
import { canonicalJson } from '../../../shared/canonicalJson'
import type { GraphNode } from '../lib/pipelineGraph'
import type { useBackend } from './useBackend'

type Send = ReturnType<typeof useBackend>['send']

export const COMMAND_APPROVE_ACTION = 'pipeline.command.approve'
/** Lines one request asks about (MAX_APPROVALS_ASKED in pipeline_command.py). */
const PER_REQUEST = 500

/** The workspace the nodes on screen would run in. */
const workspace = ref('')
/** Per workspace, command and cwd: whether it may run, and the folder it runs
 *  in (absolute, links resolved by the backend; '' when there is none). */
const known = reactive(new Map<string, { approved: boolean; folder: string }>())

function keyOf(command: string, cwd: string): string {
  return canonicalJson({ command, cwd, workspace: workspace.value })
}
function entryOf(node: GraphNode): { approved: boolean; folder: string } | undefined {
  if (node.kind !== 'command' || !node.command) return undefined
  return known.get(keyOf(node.command.command, node.command.cwd ?? ''))
}

/** true / false once known; undefined while it has not been read. */
export function commandApproved(node: GraphNode): boolean | undefined {
  return entryOf(node)?.approved
}

/** The folder `node` runs in, which is what approving it covers; '' while
 *  unknown or when it has none (a relative or missing directory). */
export function commandFolder(node: GraphNode): string {
  return entryOf(node)?.folder ?? ''
}

/** Read the approval of every command node in `nodes`, run in
 *  `workspacePath`, from the backend. */
export async function refreshCommandApprovals(send: Send, nodes: readonly GraphNode[], workspacePath: string): Promise<void> {
  workspace.value = workspacePath
  const commands = nodes
    .filter((n) => n.kind === 'command' && n.command?.command)
    .map((n) => ({ command: n.command!.command, cwd: n.command!.cwd ?? '' }))
  for (let at = 0; at < commands.length; at += PER_REQUEST) {
    const part = commands.slice(at, at + PER_REQUEST)
    const keys = part.map((c) => keyOf(c.command, c.cwd))
    try {
      const resp = await send<{ approved?: boolean[]; folders?: string[] }>('pipeline.command.approvals', {
        workspace_path: workspacePath, commands: part,
      })
      const { approved, folders } = resp.payload ?? {}
      if (!resp.ok || !Array.isArray(approved) || !Array.isArray(folders)) return
      keys.forEach((key, i) => known.set(key, { approved: approved[i] === true, folder: folders[i] ?? '' }))
    } catch {
      return // Unknown stays unknown; the run itself still refuses an unapproved line.
    }
    if (workspace.value !== workspacePath) return // the window moved on; its own read follows
  }
}

/** Approve `command` in `cwd` ('' is the workspace) for the folder shown.
 *  '' on success, else why not. */
export async function approveCommand(send: Send, command: string, cwd: string): Promise<string> {
  const key = keyOf(command, cwd)
  const workspacePath = workspace.value
  const folder = known.get(key)?.folder ?? ''
  // Without a folder there is nothing to confirm: the backend says why.
  const confirm = folder
    ? await window.agentTeam?.trustConfirm(COMMAND_APPROVE_ACTION, '', canonicalJson({ command, cwd: folder }))
    : null
  if (folder && !confirm) return 'this window cannot confirm the approval'
  try {
    const resp = await send(COMMAND_APPROVE_ACTION, { command, cwd, workspace_path: workspacePath, confirm })
    if (!resp.ok) return resp.error?.message ?? 'the approval failed'
  } catch (err) {
    return err instanceof Error ? err.message : String(err)
  }
  known.set(key, { approved: true, folder })
  return ''
}
