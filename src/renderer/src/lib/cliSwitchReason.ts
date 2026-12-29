import { i18n } from '@navide/plugin-ui/foundation'

// A switch refusal's error_code as short user-facing text (paneCliSwitch.reason.*).
// The raw error stays in the MCP answer; it is never shown here.
const REASON_OF_CODE: Record<string, string> = {
  'pane-busy': 'busy',
  'still-writing': 'still-writing',
  'switch-spawn-failed': 'spawn-failed',
  'cli-not-installed': 'not-installed',
  'same-cli': 'same-cli',
  'unknown-account': 'unknown-account',
  'switch-in-progress': 'in-progress',
  'pane-not-open': 'not-open',
  'switch-locked': 'locked',
  'not-agent-pane': 'unsupported',
  'remote-unsupported': 'unsupported',
  'acp-unsupported': 'unsupported',
  'login-pane-input-refused': 'unsupported',
  'switch-missing-pane': 'gone',
  'pane-gone': 'gone',
  'unknown-cli': 'unknown-cli',
}

export function cliSwitchReason(code: string | undefined, agent = ''): string {
  return i18n.global.t(`paneCliSwitch.reason.${REASON_OF_CODE[code ?? ''] ?? 'generic'}`, { agent })
}
