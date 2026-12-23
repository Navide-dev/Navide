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
  // The approval menu Cursor draws before a shell command, file write or MCP
  // tool runs (cursor-agent 2026.08.25, read from its bundle's
  // decision-logic.ts — not yet seen on a signed-in screen):
  //   Run this command?
  //     → Run (once) (y)
  //       Add Shell(echo) to allowlist? (tab)
  //       Run Everything (shift+tab)
  //       Skip & tell the agent what to do instead (esc or n)
  // "Write to this file?" offers Proceed (y) / Reject & propose changes
  // (esc or n or p) / allowlist / Run Everything; "Run this MCP tool?" ends on
  // Skip (esc or n). Anchored on the question, the "→" cursor row and the
  // refusing row's key hint: prose quoting the menu has no cursor row.
  awaitingInput: {
    pattern: /(?:Run this (?:command|MCP tool)(?: outside the sandbox)?|Write to this file|Delete this file)\? (?:[^→]{0,1500}? )?→ \S.{0,1500}?\(esc or n(?: or p)?\)/,
  },
  // Allowlisting a command or tool and "Run Everything" (shift+tab, and its
  // "Run in Sandbox" form) keep allowing after this prompt; "(once)" and
  // Proceed allow this one only, and Skip / Reject refuse.
  optionScopes: (options) =>
    options.map((o) =>
      /allowlist|^Run Everything\b|^Run in Sandbox\b|^Always allow\b/i.test(o)
        ? 'permanent'
        : /\(once\)|^Proceed\b|^(?:Skip|Reject)\b/i.test(o)
          ? 'once'
          : null,
    ),
  supportsRebuild: true,
  hint: 'generalist',
  // Quota failover: cursor.py reports the plan "cycle" and, when enabled, an
  // "on-demand" pool that keeps requests flowing once the cycle is spent.
  quotaSemantics: { hard: ['cycle'], required: ['cycle'], alternate: ['on-demand'] },
} as const satisfies AgentSpec
