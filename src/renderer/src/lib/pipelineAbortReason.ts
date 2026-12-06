// Why a run was aborted. The user's Abort and an agent's pipeline_abort are
// 'user'; the backend names its own stops of a webhook run, so the run log and
// the stored abort event say what really happened.

export type PipelineAbortReason = 'user' | 'approval-timeout' | 'run-timeout'

const BACKEND_REASONS: ReadonlySet<string> = new Set(['approval-timeout', 'run-timeout'])

/** The reason ui.pipeline.abort was given, or 'user' for anything else. */
export function pipelineAbortReason(raw: unknown): PipelineAbortReason {
  return typeof raw === 'string' && BACKEND_REASONS.has(raw) ? (raw as PipelineAbortReason) : 'user'
}

/** The run log's line for an abort. */
export function pipelineAbortLogLine(reason: PipelineAbortReason): string {
  if (reason === 'approval-timeout') return 'Pipeline stopped: nobody answered the approval prompt in time'
  if (reason === 'run-timeout') return 'Pipeline stopped: the run reached its time limit'
  return 'Pipeline aborted by user'
}
