// Which pipeline command lines the user approved (pipeline_command.py). A
// command node runs only once its exact command was approved here for the
// folder it runs in and the files it names as they are now (script_files), through a confirmation only the main process mints for a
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
/** What the backend says of one line here. */
interface Known {
  approved: boolean
  /** The folder it runs in (absolute, links resolved; '' when there is none). */
  folder: string
  /** {path: sha256} of the files it names, which approving it locks. */
  files: Record<string, string>
  /** Those files changed since it was approved. */
  changed: string[]
  /** Why approving it does not lock all it runs (REASONS in command_scripts.py). */
  unlocked: string[]
}
/** Per workspace, command and cwd. */
const known = reactive(new Map<string, Known>())

function keyOf(command: string, cwd: string): string {
  return canonicalJson({ command, cwd, workspace: workspace.value })
}
function entryOf(node: GraphNode): Known | undefined {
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

/** The files `node`'s line names, with their sha256, that approving it locks. */
export function commandFiles(node: GraphNode): Record<string, string> {
  return entryOf(node)?.files ?? {}
}

/** The files named by `node`'s line that changed since it was approved. */
export function commandChanged(node: GraphNode): string[] {
  return entryOf(node)?.changed ?? []
}

/** Why approving `node`'s line does not lock all it runs: keys of
 *  pipelineEditor.inspector.command-unlocked-*; [] when it does. */
export function commandUnlocked(node: GraphNode): string[] {
  return entryOf(node)?.unlocked ?? []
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
      const resp = await send<{
        approved?: boolean[]; folders?: string[]; files?: Array<Record<string, string>>; changed?: string[][]; unlocked?: string[][]
      }>('pipeline.command.approvals', { workspace_path: workspacePath, commands: part })
      const { approved, folders, files, changed, unlocked } = resp.payload ?? {}
      if (!resp.ok || !Array.isArray(approved) || !Array.isArray(folders)) return
      keys.forEach((key, i) => known.set(key, {
        approved: approved[i] === true, folder: folders[i] ?? '', files: files?.[i] ?? {}, changed: changed?.[i] ?? [],
        unlocked: unlocked?.[i] ?? [],
      }))
    } catch {
      return // Unknown stays unknown; the run itself still refuses an unapproved line.
    }
    if (workspace.value !== workspacePath) return // the window moved on; its own read follows
  }
}

/** Approve `command` in `cwd` ('' is the workspace) for the folder and the
 *  files shown. '' on success, else why not. */
export async function approveCommand(send: Send, command: string, cwd: string): Promise<string> {
  const key = keyOf(command, cwd)
  const workspacePath = workspace.value
  // Not read yet (or the read failed): read it now, so what is confirmed is
  // the folder and files it would run with.
  if (!known.has(key)) {
    await refreshCommandApprovals(send, [{ id: '', kind: 'command', position: { x: 0, y: 0 }, command: { command, cwd } }], workspacePath)
  }
  const folder = known.get(key)?.folder ?? ''
  const files = known.get(key)?.files ?? {}
  // Without a folder there is nothing to confirm: the backend says why.
  const confirm = folder
    ? await window.agentTeam?.trustConfirm(COMMAND_APPROVE_ACTION, '', canonicalJson({ command, cwd: folder, files }))
    : null
  if (folder && !confirm) return 'this window cannot confirm the approval'
  try {
    const resp = await send(COMMAND_APPROVE_ACTION, { command, cwd, workspace_path: workspacePath, confirm })
    if (!resp.ok) return resp.error?.message ?? 'the approval failed'
  } catch (err) {
    return err instanceof Error ? err.message : String(err)
  }
  known.set(key, { approved: true, folder, files, changed: [], unlocked: known.get(key)?.unlocked ?? [] })
  return ''
}

/** Approve every command line of `nodes` not approved yet, each for the
 *  folder and files shown — one confirmation each, as one at a time would.
 *  Returns why each that failed did not. */
export async function approveAllCommands(send: Send, nodes: readonly GraphNode[]): Promise<string[]> {
  const errors: string[] = []
  const seen = new Set<string>()
  for (const n of nodes) {
    if (n.kind !== 'command' || !n.command?.command || commandApproved(n) !== false) continue
    const cwd = n.command.cwd ?? ''
    const key = keyOf(n.command.command, cwd)
    if (seen.has(key)) continue
    seen.add(key)
    const error = await approveCommand(send, n.command.command, cwd)
    if (error) errors.push(`${n.label || n.id}: ${error}`)
  }
  return errors
}
