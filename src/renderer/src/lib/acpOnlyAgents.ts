// CLIs Navide runs only as ACP panes: they have no terminal declaration (no
// file under platform/plugin-shell/agents/, nothing in cli_vendors/), so no
// list of spawnable terminal CLIs, setting or terminal path ever sees them.
//
// acpOnlyAgentSpec is the one way to reach one: App.vue's paneAgentSpec falls
// back to it for an ACP spawn (display 'acp') while Settings → CLI Agents →
// ACP (experimental) is on, and the ＋ menu's ACP rows read the label from it.
// Off, or for any other display, it answers nothing, so every existing lookup
// is exactly what it was. The backend's half is acp_vendors.VERIFIED_LAUNCHES.

import type { AgentSpec } from '../platform/plugin-shell/agents/types'

export const ACP_ONLY_AGENT_SPECS = [
  { agentKey: 'gemini', label: 'Gemini CLI', defaultCommand: 'gemini' },
] as const satisfies readonly AgentSpec[]

export function acpOnlyAgentSpec(
  agentKey: string | undefined,
  display: string | undefined,
  acpEnabled: boolean,
): AgentSpec | undefined {
  if (display !== 'acp' || !acpEnabled) return undefined
  return ACP_ONLY_AGENT_SPECS.find((s) => s.agentKey === agentKey)
}

let spawning = false

/** Run `spawn` as an ACP spawn: acpSpawnInProgress() is true only while it
 *  runs synchronously, and false again however it ends (returns, returns
 *  early, or throws). For an async spawn that is up to its first await. */
export function duringAcpSpawn<T>(spawn: () => T): T {
  spawning = true
  try {
    return spawn()
  } finally {
    spawning = false
  }
}

export function acpSpawnInProgress(): boolean {
  return spawning
}
