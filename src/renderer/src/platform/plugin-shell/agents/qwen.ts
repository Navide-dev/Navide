/** Qwen Code — per-vendor agent spec (see types.ts; assembled by index.ts). */

import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'qwen',
  label: 'Qwen Code (Alibaba Cloud)',
  defaultCommand: 'qwen',
  // Effort is settings-only (model.reasoningEffort) plus the in-session
  // /effort command; no launch flag.
  modelArgs: (m) => `--model ${m}`,
  skipPermissionFlag: '--yolo',
  resumeArgs: (id) => `--resume ${id}`,
  needsSessionMarker: true,
  turnEndInferredFromSilence: true,
  supportsRebuild: true,
  // Measured on a real PTY: the CLI itself emits `ESC[?1049h` during startup
  // (probe read 17768 bytes of startup output) and keeps the conversation there.
  fullScreenTui: true,
  // A line appended to the file the pane was launched watching. It reaches the
  // CLI's own message queue, never its composer, so someone typing in the pane
  // has nothing to lose by a message arriving — `holdsInputBox` is false.
  //
  // The mid-turn hold is still kept, and deliberately: the CLI aggregates
  // several plain queued messages into ONE submission, so pushing a second
  // message into a busy pane can merge two agents' messages into a single turn.
  pushChannel: { kind: 'input-file', holdsInputBox: false },
  // The tool confirmation box (from 0.22.2's source, ToolConfirmationMessage):
  // a numbered list whose last row is "No, suggest changes (esc)" for a
  // command, an edit or a fetch, and "No, keep planning (esc)" for a plan.
  // Those rows exist only while the box waits; the TUI repaints it away. The
  // cursor row ("› 1.") is part of the anchor, so a reply quoting the
  // options does not match. The
  // labels follow qwen's own UI language, so only the English ones match.
  // The Notification hook (qwen_hooks.py) reports the same wait out of band,
  // so a screen without the box does not end it.
  awaitingInput: {
    pattern: /› \d\.(?: .{0,400}? \d\.)? No, (?:suggest changes|keep planning) \(esc\)/,
    clearsOnMiss: false,
  },
  hint: 'generalist',
  // Quota failover: qwen.py _QWEN_WINDOWS — per5Hour / perWeek / perBillMonth,
  // each only when the plan reports a total for it.
  quotaSemantics: { hard: ['session', 'weekly', 'monthly'], required: ['session'] },
} as const satisfies AgentSpec
