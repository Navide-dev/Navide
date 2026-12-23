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
  // 1.63.0 also heads it "Do you allow this tool call?". The first select
  // row ("│  ● Allow") must follow, so the heading quoted in prose does not match.
  awaitingInput: {
    pattern: /◆\s+(?:Goose would like to call the above tool, do you allow|Do you allow this tool call)\?\s*│\s*[●○] /,
  },
  // Always Allow approves this tool for good; Allow, Deny and Cancel are for this call.
  optionScopes: (options) =>
    options.map((o) => (/^always allow\b/i.test(o) ? 'permanent' : /^(?:allow|deny|cancel)\b/i.test(o) ? 'once' : null)),
  hint: 'generalist'
} as const satisfies AgentSpec
