/** AI CLI panes a plugin opens in the main window, declared with `aiCli` in
 *  `permissions.system` (API 1.6.0, Navide 0.2.59).
 *
 *  `aiCli.openAgents` asks the user once for the whole batch, on a card with
 *  a row per pane (its name and CLI), then opens every pane with its task.
 *  Declined is `USER_CANCELLED`. No `model` opens the CLI's default; `effort`
 *  is passed only when given. `aiCli.closeAgent` closes a pane the plugin
 *  opened in the bound workspace; any other id is `NOT_FOUND`. Removing the
 *  plugin leaves its panes open. */

/** Most panes one `aiCli.openAgents` call may open. */
export const AI_CLI_OPEN_AGENTS_MAX = 8
/** Longest pane name, in characters (no "/" or control characters). */
export const AI_CLI_PANE_NAME_MAX_LENGTH = 64
/** Longest task, in characters: the same text rules as `aiCli.dispatch`. */
export const AI_CLI_TASK_MAX_LENGTH = 4000

export interface AiCliOpenAgent {
  /** An agent from `aiCli.listProfiles`. */
  agentKey: string
  model?: string
  effort?: string
  name: string
  task: string
}

export interface AiCliAgentParams {
  'aiCli.openAgents': { agents: AiCliOpenAgent[] }
  'aiCli.closeAgent': { paneId: string }
}

export interface AiCliAgentResults {
  /** `name` is the pane's actual name (a taken one gets a suffix). `failed`
   *  lists, by their place in `agents`, the panes that did not open. */
  'aiCli.openAgents': {
    panes: Array<{ paneId: string; name: string; agentKey: string }>
    failed?: Array<{ index: number; name: string; agentKey: string; reason: string }>
  }
  'aiCli.closeAgent': { ok: boolean }
}
