/** Copilot CLI — per-vendor agent spec (see types.ts; assembled by index.ts). */

import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'copilot',
  label: 'GitHub Copilot CLI',
  defaultCommand: 'copilot',
  // `--effort` is an accepted alias; the long form is used here. GitHub's
  // published CLI reference documents only the settings.json `effortLevel`
  // and omits this flag entirely — the values come from the binary's own
  // --help, which exits 1 listing them. Individual models may still refuse
  // one of them.
  modelArgs: (m) => `--model ${m}`,
  effortArgs: (e) => `--reasoning-effort ${e}`,
  knownEfforts: ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'],
  // --yolo ≡ --allow-all-tools --allow-all-paths --allow-all-urls
  skipPermissionFlag: '--yolo',
  // NOTE the `=` form. Verified against 1.0.78 `--help`: this flag is scoped
  // to an id that already exists ("optionally specify existing session ID,
  // task ID, ID prefix, or name"), while the create-if-missing behaviour lives
  // on a DIFFERENT flag, --session-id ("Resume an existing session or task by
  // ID, or set the UUID for a new session"). An older note here credited
  // --resume= with creating on a miss; whether it still does cannot be settled
  // without a live session, so supportsRestorePin stays off — a stale pin has
  // no documented guarantee of self-healing on this flag.
  resumeArgs: (id) => `--resume=${id}`,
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
