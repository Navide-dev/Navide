// Runs one layer's command nodes through the backend (pipeline_command.py):
// what App.vue does with a CallTurn of kind 'command'.
import { fenceExternalContent } from './agentMessaging'
import type { NodeRunState } from './pipelineGraph'
import type { CommandCall } from '../composables/usePipelineDag'
import type { WsResponse } from '../../../shared/wsClient'

/** What pipeline.command.run answers. */
interface CommandRunResult {
  exit_code: number | null
  timed_out: boolean
  stdout: string
  stderr: string
  output: unknown
  output_error: string
  duration_ms: number
}

/** How much of a command's stdout becomes its output when it printed no
 *  ---OUTPUT-START--- block. */
const OUTPUT_TAIL_CHARS = 4000

/** How much of why a command failed is kept, for the node and the log. */
const REASON_CHARS = 300

/** setTimeout's longest delay: no deadline here. The backend ends a command at
 *  its own timeout, counted from when it starts, and how long it waits for a
 *  free slot before that is not known. A lost connection still rejects. */
const NO_DEADLINE_MS = 2 ** 31 - 1

/** How often a step takes its command back after the connection dropped
 *  before it fails. */
const MAX_CLAIMS = 5

export interface CommandRunDeps {
  send: (type: string, payload: Record<string, unknown>, timeoutMs: number) => Promise<WsResponse<CommandRunResult>>
  dag: { callStarted(nodeId: string): void; callFinished(nodeId: string, state: NodeRunState): void }
  /** False once the run these calls belong to has ended, even when another
   *  one is going by then: an answer that comes after it is dropped. */
  isCurrent: () => boolean
  log: (line: string) => void
  sleep: (ms: number) => Promise<void>
  /** Resolves once the window is connected to the backend again (false: it
   *  will not be). The backend holds a command whose window went away, so
   *  the step takes it back rather than failing (or running it twice). */
  reconnected?: () => Promise<boolean>
}

/** Run `calls` in parallel; resolves once each has its result recorded. The
 *  backend runs each approved line past Guard, at most Settings → Pipelines'
 *  cap at once, and its exit code decides the node: 0 done, else failed. Its
 *  output is the JSON it printed between ---OUTPUT-START--- and
 *  ---OUTPUT-END---, else the end of its stdout, as external content. The
 *  string "branch" of an output object is the node's branch value. The log
 *  names the step, never its line: an argument can be a secret. */
export async function runCommandCalls(calls: readonly CommandCall[], workspacePath: string, deps: CommandRunDeps): Promise<void> {
  await Promise.all(calls.map(async (call) => {
    deps.dag.callStarted(call.nodeId)
    const fail = (reason: string): void => {
      const why = reason.length > REASON_CHARS ? `${reason.slice(0, REASON_CHARS)}…` : reason
      deps.dag.callFinished(call.nodeId, { status: 'failed', error: why })
      deps.log(`◇ Command node "${call.label}" ✕ ${why}`)
    }
    if (call.waitMs) await deps.sleep(call.waitMs)
    if (!deps.isCurrent()) return
    deps.log(`◇ Command node "${call.label}" started`)
    const ask = {
      command: call.command, cwd: call.cwd, timeout_ms: call.timeoutMs, workspace_path: workspacePath, node_id: call.nodeId,
    }
    let resp: WsResponse<CommandRunResult> | undefined
    for (let claims = 0; !resp; claims++) {
      try {
        resp = await deps.send('pipeline.command.run', claims ? { ...ask, claim: true } : ask, NO_DEADLINE_MS)
      } catch (err) {
        // The backend keeps running it: take it back once connected again.
        const back = claims < MAX_CLAIMS && deps.reconnected ? await deps.reconnected() : false
        if (!deps.isCurrent()) return
        if (!back) {
          fail(`INTERNAL_ERROR: ${String((err as Error)?.message ?? err)}`)
          return
        }
        deps.log(`◇ Command node "${call.label}" connection lost — taking it back`)
      }
    }
    if (!deps.isCurrent()) return
    const r = resp.payload
    if (!resp.ok || !r) {
      fail(`${resp.error?.code ?? 'INTERNAL_ERROR'}: ${resp.error?.message ?? 'the command node failed'}`)
      return
    }
    if (r.exit_code !== 0) {
      fail(r.timed_out
        ? `timed out after ${Math.round(call.timeoutMs / 1000)}s`
        : `exit ${r.exit_code}` + (r.stderr.trim() ? `: ${r.stderr.trim().split('\n').slice(-3).join(' / ')}` : ''))
      return
    }
    const output = r.output ?? r.stdout.slice(-OUTPUT_TAIL_CHARS)
    const text = typeof output === 'string' ? output : JSON.stringify(output)
    const branch = (r.output as { branch?: unknown } | null)?.branch
    deps.dag.callFinished(call.nodeId, {
      status: 'done', output, summary: fenceExternalContent(`${call.label}:\n${text}`),
      ...(typeof branch === 'string' ? { branch } : {}),
    })
    deps.log(`◇ Command node "${call.label}" ✓ ${Math.round(r.duration_ms / 100) / 10}s` + (r.output_error ? ` (output block: ${r.output_error})` : ''))
  }))
}
