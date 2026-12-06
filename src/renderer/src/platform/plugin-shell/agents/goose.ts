/** Goose (AAIF) — per-vendor agent spec (see types.ts; assembled by index.ts). */

import { declared } from './_declared'
import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'goose',
  ...declared('goose'),
  needsSessionMarker: true,
  supportsRebuild: true,
  // Measured on a real PTY (1.55.0): `ESC[?2004h` at startup, never
  // `ESC[?1049h` — it draws in the normal buffer.
  bracketedPaste: true,
  // The tool-approval select shown under GOOSE_MODE=approve/smart_approve,
  // read off a real PTY capture. cliclack marks the live question with ◆ and
  // rewrites it to ◇ once answered, so only the waiting prompt matches.
  awaitingInput: {
    pattern: /◆\s+Goose would like to call the above tool, do you allow\?/,
  },
  hint: 'generalist'
} as const satisfies AgentSpec
