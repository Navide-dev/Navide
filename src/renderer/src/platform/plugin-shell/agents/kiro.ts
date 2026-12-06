/** Kiro CLI (AWS) — per-vendor agent spec (see types.ts; assembled by
 *  index.ts). */

import { declared } from './_declared'
import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'kiro',
  ...declared('kiro'),
  // bracketedPaste / fullScreenTui not measured (the docs leave bracketed paste out; the
  // alternate screen is used only after `/fullscreen`).
  hint: 'generalist',
} as const satisfies AgentSpec
