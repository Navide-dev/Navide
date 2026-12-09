/**
 * The Formatted view of a pane whose CLI keeps no log Navide reads: the
 * window records the prompts it sends and, at each turn end, the screen text
 * the turn added (the backend keeps them, `rich.record`).
 */
import { RICH_OUTPUT_VENDORS } from './richTurns'

/** Whether a pane's turns come from Navide's own record rather than its
 *  CLI's log: a CLI without a reader, or one running where its log is out of
 *  reach (a remote or SSH pane). A plain terminal has no turns. */
export function recordsScreenTurns(pane: { agentKey?: string; remote?: unknown; sshRemote?: unknown }): boolean {
  const key = pane.agentKey ?? ''
  if (!key || key === 'terminal') return false
  return !!pane.remote || !!pane.sshRemote || !RICH_OUTPUT_VENDORS.has(key)
}

/** Screen lines (scrollback included) a turn's text is read from. */
export const RICH_SCREEN_RECORD_LINES = 5000

/** Navide's own injections that are not prompts: commands it types to drive
 *  the CLI, a sign-in fix, the session marker. */
const NOT_PROMPT_LABELS = new Set(['set-model', 'mcp-reconnect', 'login-fix'])

/** Whether an injection under `label` is a prompt worth keeping. */
export function isRecordedPromptLabel(label: string | undefined): boolean {
  if (!label) return false
  return !NOT_PROMPT_LABELS.has(label) && !label.startsWith('session-marker')
}

/** Leading characters a TUI draws around an echoed input line. */
const ECHO_CHROME = /^[\s>❯›│┃|$#%»▌]+/u

/** What a turn added to the screen: the lines of `after` past those it shares
 *  with `before` (the screen when the last turn ended), without the echo of
 *  the prompt at its head, and without the blank lines and the CLI's empty
 *  input line under it.
 *
 *  A CLI that writes below its earlier output shares a long run of leading
 *  lines with it; one that repaints a full screen shares few, so its new
 *  lines are the ones `before` did not show at all. */
export function screenTurnText(before: string, after: string, prompt = ''): string {
  const a = before.split('\n')
  const b = after.split('\n')
  let shared = 0
  while (shared < a.length && shared < b.length && a[shared] === b[shared]) shared++
  let added: string[]
  if (shared >= Math.min(a.length, b.length) / 2) {
    added = b.slice(shared)
  } else {
    const seen = new Map<string, number>()
    for (const line of a) seen.set(line, (seen.get(line) ?? 0) + 1)
    added = b.filter((line) => {
      const n = seen.get(line) ?? 0
      if (n > 0 && line.trim()) {
        seen.set(line, n - 1)
        return false
      }
      return true
    })
  }
  const asked = prompt.replace(/\s+/g, ' ').trim()
  let start = 0
  while (start < added.length) {
    const line = added[start].replace(ECHO_CHROME, '').replace(/\s+/g, ' ').trim()
    if (line && !(asked && asked.includes(line))) break
    start++
  }
  // Trailing blank lines and the CLI's empty input line under the reply.
  let end = added.length
  while (end > start && !added[end - 1].replace(ECHO_CHROME, '').trim()) end--
  return added.slice(start, end).join('\n')
}
