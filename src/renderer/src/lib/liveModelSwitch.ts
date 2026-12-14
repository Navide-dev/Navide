/**
 * cli_set_model: how a running pane's model is switched in place.
 *
 * - codex: `/model <id>` with an argument switches the running session only
 *   (checked by hand against codex 0.166).
 * - claude: `/model <id>` would also save the model as the default for new
 *   sessions, so its bare `/model` picker is opened instead and the row is
 *   picked with `s` ("use this session only"; lib/paneAnswerKeys
 *   modelPickerKeys). `claudePickerLabel` names the row to look for.
 *
 * Every other CLI, and any switch with an effort, restarts onto `--model`.
 */
const LIVE_MODEL_COMMANDS: Readonly<Record<string, (model: string) => string>> = {
  codex: (m) => `/model ${m}`,
}

/** The CLIs whose running session switches its model in place: claude through
 *  its picker, the rest through LIVE_MODEL_COMMANDS. Every other CLI restarts
 *  (ui.pane.setModel). Mirrored by the backend's VendorSpec.live_model_switch,
 *  which says so in the model chip's menu and the chat /model; a guard test
 *  (test_pane_model_ws) keeps the two in step. */
export const LIVE_MODEL_SWITCH_CLIS: ReadonlySet<string> = new Set(['claude', 'codex'])

/** The command to type into the pane, or null when the switch needs a
 *  restart (or, for claude, the picker). An effort always restarts: neither
 *  command takes one. */
export function liveModelCommand(agentKey: string, model: string, effort: string): string | null {
  if (effort.trim()) return null
  const build = LIVE_MODEL_COMMANDS[agentKey]
  return build ? build(model.trim()) : null
}

const CLAUDE_FAMILIES = new Set(['opus', 'sonnet', 'haiku', 'fable'])
const CLAUDE_MODEL_ID = /^claude-(opus|sonnet|haiku|fable)-(\d+)-(\d+)$/

const title = (family: string) => family[0].toUpperCase() + family.slice(1)

/** The name claude's /model picker shows for a model id: an alias ("opus")
 *  is the bare family, which the picker matches to the newest row of that
 *  family; "default" is the Default row; a full id ("claude-opus-5-5") is
 *  "Opus 5.5". Null for anything else (dated ids, "[1m]" variants, other
 *  names), so the switch restarts instead of guessing at a row. */
export function claudePickerLabel(model: string): string | null {
  const id = model.trim().toLowerCase()
  if (id === 'default') return 'Default'
  if (CLAUDE_FAMILIES.has(id)) return title(id)
  const m = CLAUDE_MODEL_ID.exec(id)
  return m ? `${title(m[1])} ${m[2]}.${m[3]}` : null
}

const PICKER_ROW_NAME = /^(opus|sonnet|haiku|fable) (\d+)\.(\d+)$/

/** The model id a picker row's name stands for, the inverse of
 *  claudePickerLabel: "Opus 4.8" is claude-opus-4-8, the Default row is
 *  "default". Null for a row no id names ("Opus 5.5 (1M context)"). */
export function claudeModelId(rowName: string): string | null {
  const name = rowName.trim().toLowerCase()
  if (name === 'default' || name.startsWith('default (')) return 'default'
  const m = PICKER_ROW_NAME.exec(name)
  return m ? `claude-${m[1]}-${m[2]}-${m[3]}` : null
}
