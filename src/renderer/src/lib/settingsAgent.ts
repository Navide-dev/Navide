// What the main window shows of a setting an agent changed or asked to change
// (settings_* MCP tools, backend settings_changes.py).

type Translate = (key: string, args?: Record<string, unknown>) => string

/** The setting as the backend names it; label_key is its row label in Settings. */
export interface AgentSetting {
  key: string
  title: string
  label_key: string
  settings_path: string
}

/** One row of the backend's settings_audit, as settings.agent_changed carries it. */
export interface AgentSettingChange {
  id: string
  key: string
  old: unknown
  new: unknown
  status: string
  actor?: { address?: string; pane_id?: string; kind?: string }
  setting?: AgentSetting | null
}

export function settingLabel(t: Translate, setting: AgentSetting | null | undefined, key: string): string {
  if (setting?.label_key) return t(setting.label_key)
  return setting?.title || key
}

export function formatAgentSettingValue(t: Translate, value: unknown): string {
  if (value === null || value === undefined || value === 'unlimited') return t('settings-agent.no-limit')
  if (value === true) return t('settings-agent.on')
  if (value === false) return t('settings-agent.off')
  if (value === 'auto') return t('settings-agent.auto')
  return String(value)
}

/** The notice text for a change, or null for one the user made themselves (an undo). */
export function agentSettingChangeText(t: Translate, change: AgentSettingChange): string | null {
  if (change.actor?.kind === 'user') return null
  return t('settings-agent.changed', {
    caller: change.actor?.address || change.actor?.pane_id || t('settings-agent.an-agent'),
    setting: settingLabel(t, change.setting, change.key),
    from: formatAgentSettingValue(t, change.old),
    to: formatAgentSettingValue(t, change.new),
  })
}
