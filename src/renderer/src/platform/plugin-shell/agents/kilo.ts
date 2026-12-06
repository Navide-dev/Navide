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
  hint: 'generalist',
  // Quota failover: kilo.py reports a prepaid balance as a "credits" window
  // (its `balance` field is the datum) and/or a Kilo Pass "period" window —
  // either alone is a complete reading.
  quotaSemantics: { hard: ['credits', 'period'], required: [] },
} as const satisfies AgentSpec
