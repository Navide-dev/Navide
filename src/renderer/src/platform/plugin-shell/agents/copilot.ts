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
  // The tool approval box and the folder-trust box at launch, read off real
  // screens (1.0.125): "Do you want to run this command?" over "❯ 1. Yes /
  // 2. Yes, and don't ask again for … / 3. No, and tell Copilot what to do
  // differently (Esc to stop)", and "Do you trust the files in this folder?"
  // over "1. Yes / 2. Yes, and remember this folder … / 3. No (Esc)". Both
  // live in the alternate screen and are repainted away once answered. Each
  // is anchored together with the box's own footer ("↑/↓ to navigate · enter
  // to select · esc to cancel"), so a reply quoting the words does not match. The
  // notification hook (copilot_hooks.py) reports the approval wait too, so a
  // screen without the box does not end it.
  awaitingInput: {
    pattern: /(?:\d\. No, and tell Copilot what to do differently|Do you trust the files in this folder\?).{0,600}?↑\/↓ to navigate · enter to select · esc to cancel/,
    clearsOnMiss: false,
  },
  hint: 'generalist',
  // Quota failover: copilot.py reports one monthly premium-requests window.
  quotaSemantics: { hard: ['monthly'], required: ['monthly'] },
} as const satisfies AgentSpec
