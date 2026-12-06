/** OpenCode — per-vendor agent spec (see types.ts; assembled by index.ts). */

import { declared } from './_declared'
import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'opencode',
  ...declared('opencode'),
  needsSessionMarker: true,
  // Also the short flag, which the pattern derived from the declaration
  // (Navide's own resume command) does not know.
  resumeCommandPattern: /^opencode\s+(?:--session|-s)\s+\S+/,
  supportsRebuild: true,
  // Measured on a real PTY: the CLI itself emits `ESC[?1049h` during startup
  // (probe read 8626 bytes of startup output) and keeps the conversation there.
  fullScreenTui: true,
  // The pane is spawned with a port and a message is appended to the composer
  // and submitted over it. `holdsInputBox` because that is literally what
  // `/tui/append-prompt` does — verified on 1.15.12, repeated calls concatenate
  // into the same composer — so a half-written line still has to be protected.
  pushChannel: { kind: 'tui-http', holdsInputBox: true },
  hint: 'generalist'
} as const satisfies AgentSpec
