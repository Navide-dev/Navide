/** Pi — per-vendor agent spec (see types.ts; assembled by index.ts). */

import { declared } from './_declared'
import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'pi',
  ...declared('pi'),
  needsSessionMarker: true,
  turnEndInferredFromSilence: true,
  supportsRebuild: true,
  // Restore-pin self-heals: `pi --session-id <id>` is documented as "Use exact
  // project session ID, creating it if missing", so a pin that never gets
  // replaced still resumes/claims a real session instead of dead-ending.
  supportsRestorePin: true,
  hint: 'generalist',
  // Quota failover: pi.py reports OpenRouter credits with usage/limit; a
  // null limit is an uncapped pool and says nothing about headroom.
  quotaSemantics: { hard: ['credits'], required: ['credits'] },
} as const satisfies AgentSpec
