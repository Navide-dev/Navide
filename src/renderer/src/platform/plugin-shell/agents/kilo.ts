/** Kilo Code — per-vendor agent spec (see types.ts; assembled by index.ts). */

import { declared } from './_declared'
import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'kilo',
  ...declared('kilo'),
  needsSessionMarker: true,
  // Also the short flag, which the pattern derived from the declaration
  // (Navide's own resume command) does not know.
  resumeCommandPattern: /^kilo\s+(?:--session|-s)\s+\S+/,
  supportsRebuild: true,
  // Measured on a real PTY: the CLI itself emits `ESC[?1049h` during startup
  // (probe read 11490 bytes of startup output) and keeps the conversation there.
  fullScreenTui: true,
  // Same `/tui/*` channel as OpenCode (its upstream), password-protected here.
  pushChannel: { kind: 'tui-http', holdsInputBox: true },
  // The permission prompt (verified on a real kilo 7.4.22 screen; opencode
  // 1.15.12's source draws the same one): "△ Permission required" over a row
  // of three choices, "Allow once   Allow always   Reject", with "⇆ select
  // enter confirm" beside them, or under them in a narrow pane, cut short
  // ("enter conf" at 44 columns). Anchored on that row alone in the prompt's
  // border ("┃"), followed by the border or the hint, which only exist while
  // the prompt waits, so a reply naming the choices does not match: the TUI
  // runs in the alternate screen and repaints it away.
  // Picking "Allow always" asks once more, "△ Always allow" over "Confirm
  // Cancel" in the prompt's bordered row (kilo 7.4.22): the pane still waits.
  awaitingInput: {
    pattern: /┃ Allow once Allow always Reject (?:┃|ctrl\+f|⇆)|△ Always allow .{0,1500}?┃ Confirm Cancel (?:┃|⇆)/,
  },
  hint: 'generalist',
  // Quota failover: kilo.py reports a prepaid balance as a "credits" window
  // (its `balance` field is the datum) and/or a Kilo Pass "period" window —
  // either alone is a complete reading.
  quotaSemantics: { hard: ['credits', 'period'], required: [] },
} as const satisfies AgentSpec
