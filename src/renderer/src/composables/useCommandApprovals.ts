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
 *  `workspacePath`, from the backend. Whether all of them were read. */
export async function refreshCommandApprovals(send: Send, nodes: readonly GraphNode[], workspacePath: string): Promise<boolean> {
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
      if (!resp.ok || !Array.isArray(approved) || !Array.isArray(folders)) return false
      keys.forEach((key, i) => known.set(key, {
        approved: approved[i] === true, folder: folders[i] ?? '', files: files?.[i] ?? {}, changed: changed?.[i] ?? [],
        unlocked: unlocked?.[i] ?? [],
      }))
    } catch {
      return false // Unknown stays unknown; the run itself still refuses an unapproved line.
    }
    if (workspace.value !== workspacePath) return false // the window moved on; its own read follows
  }
  return true
}

/** approveCommand's answer when the line's folder and files were not known, so
 *  never shown: nothing is approved, and they were read now to be. */
export const COMMAND_READ_FIRST = 'READ_FIRST'

/** confirmLine's answer when the user took it back before it was sent. */
const STOPPED = 'STOPPED'

/** Ask the backend to approve one line for the folder and files the user was
 *  shown; it refuses when they are not what it finds. '' on success, STOPPED
 *  when `stopped` by the time there is something to send. */
async function confirmLine(
  send: Send, workspacePath: string, line: { command: string; cwd: string }, shown: Pick<Known, 'folder' | 'files'>,
  stopped: () => boolean = () => false,
): Promise<string> {
  // Without a folder there is nothing to confirm: the backend says why.
  const confirm = shown.folder
    ? await window.agentTeam?.trustConfirm(COMMAND_APPROVE_ACTION, '',
        canonicalJson({ command: line.command, cwd: shown.folder, files: shown.files }))
    : null
  if (stopped()) return STOPPED
  if (shown.folder && !confirm) return 'this window cannot confirm the approval'
  try {
    const resp = await send(COMMAND_APPROVE_ACTION, { ...line, workspace_path: workspacePath, confirm })
    if (!resp.ok) return resp.error?.message ?? 'the approval failed'
  } catch (err) {
    return err instanceof Error ? err.message : String(err)
  }
  return ''
}

function asNode(command: string, cwd: string): GraphNode {
  return { id: '', kind: 'command', position: { x: 0, y: 0 }, command: { command, cwd } }
}

/** Approve `command` in `cwd` ('' is the workspace) for the folder and the
 *  files shown. '' on success, COMMAND_READ_FIRST when there were none to
 *  show yet, else why not. */
export async function approveCommand(send: Send, command: string, cwd: string): Promise<string> {
  const key = keyOf(command, cwd)
  const workspacePath = workspace.value
  const shown = known.get(key)
  if (!shown) {
    await refreshCommandApprovals(send, [asNode(command, cwd)], workspacePath)
    return COMMAND_READ_FIRST
  }
  const error = await confirmLine(send, workspacePath, { command, cwd }, shown)
  if (!error) known.set(key, { ...shown, approved: true, changed: [] })
  // Refused, mostly because the folder or a file is not what was shown: show
  // what is there now, for the user to look at before approving again.
  else if (workspace.value === workspacePath) await refreshCommandApprovals(send, [asNode(command, cwd)], workspacePath)
  return error
}

/** One line of the list the user reads before approving several: a snapshot,
 *  which is all that approving the list covers. */
export interface CommandReview {
  command: string
  cwd: string
  folder: string
  files: Record<string, string>
  changed: string[]
  unlocked: string[]
  /** The steps that run it, by name. */
  label: string
  workspace: string
  /** 'changed': the step, its folder or a file is not what was listed. */
  state: 'open' | 'approved' | 'changed' | 'failed'
  error: string
}

/** The unapproved command lines of `nodes`, read from the backend now, for the
 *  user to check; `unread` when that failed. Approves nothing. */
export async function reviewCommands(
  send: Send, nodes: readonly GraphNode[], workspacePath: string,
): Promise<{ items: CommandReview[]; unread: boolean }> {
  if (!await refreshCommandApprovals(send, nodes, workspacePath)) return { items: [], unread: true }
  const items = new Map<string, CommandReview>()
  for (const n of nodes) {
    const entry = entryOf(n)
    if (!entry || entry.approved) continue
    const { command, cwd = '' } = n.command!
    const key = keyOf(command, cwd)
    const label = n.label || n.id
    const listed = items.get(key)
    if (listed) listed.label += `, ${label}`
    else {
      items.set(key, {
        command, cwd, folder: entry.folder, files: { ...entry.files }, changed: [...entry.changed], unlocked: [...entry.unlocked],
        label, workspace: workspacePath, state: 'open', error: '',
      })
    }
  }
  return { items: [...items.values()], unread: false }
}

/** Whether a step of `nodes` still runs the line as `item` lists it. */
export function reviewIsCurrent(item: CommandReview, nodes: readonly GraphNode[]): boolean {
  return workspace.value === item.workspace
    && nodes.some((n) => n.kind === 'command' && n.command?.command === item.command && (n.command.cwd ?? '') === item.cwd)
}

/** Approve the lines of a list the user read, each exactly as listed. One that
 *  is not the same any more — in the graph `nodes` gives at that moment, or as
 *  the backend finds its folder and files — is not approved, and is marked.
 *  Once `stopped` (the list was closed), nothing more is sent. */
export async function approveReviewed(
  send: Send, items: CommandReview[], nodes: () => readonly GraphNode[], stopped: () => boolean = () => false,
): Promise<void> {
  for (const item of items) {
    if (stopped()) return
    if (item.state !== 'open') continue
    if (!reviewIsCurrent(item, nodes())) { item.state = 'changed'; continue }
    const key = keyOf(item.command, item.cwd)
    const error = await confirmLine(send, item.workspace, { command: item.command, cwd: item.cwd }, item, stopped)
    if (error === STOPPED) return
    item.error = error
    if (!error) {
      item.state = 'approved'
      known.set(key, { approved: true, folder: item.folder, files: item.files, changed: [], unlocked: item.unlocked })
      continue
    }
    // Refused: for what it finds now, or for some other reason?
    item.state = 'failed'
    if (workspace.value !== item.workspace) continue
    const read = await refreshCommandApprovals(send, [asNode(item.command, item.cwd)], item.workspace)
    const now = read ? known.get(key) : undefined
    if (now && canonicalJson({ folder: now.folder, files: now.files }) !== canonicalJson({ folder: item.folder, files: item.files })) {
      item.state = 'changed'
    }
  }
}
