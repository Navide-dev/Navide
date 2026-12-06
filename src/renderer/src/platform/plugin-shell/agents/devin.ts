/** Devin CLI (Cognition) — per-vendor agent spec (see types.ts; assembled by
 *  index.ts). */

import { declared } from './_declared'
import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'devin',
  ...declared('devin'),
  // bracketedPaste / fullScreenTui not measured.
  hint: 'generalist',
} as const satisfies AgentSpec
