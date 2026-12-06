/** Cursor CLI — per-vendor agent spec (see types.ts; assembled by index.ts). */

import { declared } from './_declared'
import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'cursor',
  ...declared('cursor'),
  needsSessionMarker: true,
  // Executable is `agent` (the installer also creates the legacy
  // `cursor-agent`); accept both, `=` and space forms, so a command saved by
  // an older build still reads as a resume rather than a custom command.
  resumeCommandPattern: /^(?:cursor-)?agent\s+--resume(?:=|\s+)\S+/,
  supportsRebuild: true,
  hint: 'generalist',
  // Quota failover: cursor.py reports the plan "cycle" and, when enabled, an
  // "on-demand" pool that keeps requests flowing once the cycle is spent.
  quotaSemantics: { hard: ['cycle'], required: ['cycle'], alternate: ['on-demand'] },
} as const satisfies AgentSpec
