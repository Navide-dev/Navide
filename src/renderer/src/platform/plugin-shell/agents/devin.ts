/** Devin CLI (Cognition) — per-vendor agent spec (see types.ts; assembled by
 *  index.ts). */

import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'devin',
  label: 'Devin CLI (Cognition)',
  // Bare `devin` in the project directory opens the interactive TUI, on
  // Windows too (docs.devin.ai/cli, read 2026-11-07). Sign-in (`/login`) and
  // the cloud handoff (`/handoff`) are Devin's own commands inside the TUI.
  defaultCommand: 'devin',
  // `dangerous` (aliases yolo / bypass) auto-approves every tool call; admin
  // deny and ask rules still apply (docs/cli/reference/commands). From the
  // docs, not a live install.
  skipPermissionFlag: '--permission-mode dangerous',
  // No modelArgs: `--model` is documented but could not be checked against an
  // invalid value without an install. No resumeArgs: `-r <id>` exists but no
  // reader can name the id of a session Navide started (see the backend
  // spec). bracketedPaste / fullScreenTui not measured.
  // The tool approval, from the docs and the binary (3000.17.16), not from a
  // signed-in pane: options "Yes, allow once", "Yes, always allow `<cmd>`
  // commands in …", "No, deny", answered by number key; the row shape
  // ("❭ 1 …", no dot) is the sign-in picker's, the one list a signed-out
  // install shows. Anchored on the numbered row under the cursor only, so a
  // reply listing the options is not a wait; "❭ 1 Yes," and "❯ 1. Yes" both
  // count, since the signed-in list may number its rows either way.
  awaitingInput: {
    pattern: /[❭❯] \d\.? (?:Yes|No)\b/,
  },
  hint: 'generalist',
} as const satisfies AgentSpec
