/**
 * Restore-scope answers given from a chat (backend channels RESTORE_ANSWER_EVENT): with the
 * resume setting "ask every time", the user picks the scope on the chat's card, and the
 * window takes it in place of asking. Held per workspace for a short while only, so a late
 * one never answers a question the user opens much later.
 */
import type { RestoreScope } from './resumeBehavior'

export const RESTORE_ANSWER_EVENT = 'channels.restore_scope.answer'
export const RESTORE_ANSWER_TTL_MS = 2 * 60_000

export type RestoreAnswer = Exclude<RestoreScope, 'auto'> | 'fresh'

const ANSWERS: readonly RestoreAnswer[] = ['single', 'page', 'tab', 'all', 'fresh']

/** `{workspacePath, selection}` from the event payload, or null for anything else. */
export function parseRestoreAnswer(raw: unknown): { workspacePath: string; selection: RestoreAnswer } | null {
  if (typeof raw !== 'object' || raw === null) return null
  const record = raw as Record<string, unknown>
  const workspacePath = record.workspace_path
  const selection = record.selection
  if (typeof workspacePath !== 'string' || !workspacePath) return null
  if (!ANSWERS.includes(selection as RestoreAnswer)) return null
  return { workspacePath, selection: selection as RestoreAnswer }
}

export function createRestoreAnswers(norm: (path: string) => string, now: () => number = Date.now) {
  const held = new Map<string, { selection: RestoreAnswer; at: number }>()
  return {
    hold(workspacePath: string, selection: RestoreAnswer): void {
      held.set(norm(workspacePath), { selection, at: now() })
    },
    /** The held answer for the workspace, once; undefined when none or too old. */
    take(workspacePath: string): RestoreAnswer | undefined {
      const key = norm(workspacePath)
      const answer = held.get(key)
      held.delete(key)
      if (!answer || now() - answer.at > RESTORE_ANSWER_TTL_MS) return undefined
      return answer.selection
    },
  }
}
