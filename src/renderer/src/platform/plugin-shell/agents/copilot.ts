/** Copilot CLI — per-vendor agent spec (see types.ts; assembled by index.ts). */

import { declared } from './_declared'
import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'copilot',
  // No supportsRestorePin: whether `--resume=<id>` creates a session on a
  // miss cannot be settled without a live session (see copilot.rs), and a
  // stale pin has no documented guarantee of self-healing on this flag.
  ...declared('copilot'),
  needsSessionMarker: true,
  // The `=` form, which the generic --resume shape would not match.
  resumeCommandPattern: /^copilot\s+--resume(?:=|\s+)\S+/,
  supportsRebuild: true,
  // Measured on a real PTY: the CLI itself emits `ESC[?1049h` during startup
  // (probe read 333 bytes of startup output) and keeps the conversation there.
  fullScreenTui: true,
  hint: 'generalist',
  // Quota failover: copilot.py reports one monthly premium-requests window.
  quotaSemantics: { hard: ['monthly'], required: ['monthly'] },
} as const satisfies AgentSpec
