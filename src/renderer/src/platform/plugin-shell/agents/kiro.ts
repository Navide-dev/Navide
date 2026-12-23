/** Kiro CLI (AWS) — per-vendor agent spec (see types.ts; assembled by
 *  index.ts). */

import { declared } from './_declared'
import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'kiro',
  ...declared('kiro'),
  // bracketedPaste / fullScreenTui not measured (the docs leave bracketed paste out; the
  // alternate screen is used only after `/fullscreen`).
  // The tool approval, from the docs (kiro.dev/docs/permissions, read
  // 2026-12-13), not from a signed-in pane: rows Allow, Always allow, Deny,
  // Always deny, the always rows hidden when no saved rule can be derived.
  // The unnumbered "❯" select is the signed-out login screen's (3.10.2).
  // The select is the last thing on screen, so the rows count only there, not
  // quoted in a reply; a key-hint footer after them (arrows, Esc, Enter) is
  // allowed, since a missed approval would let a message's Enter answer it. Also V3's first-launch "Trust this workspace?", from
  // the docs and `chat --help` (3.10.2), not a capture: the title with both
  // of its choices, "Trust, continue" and "Don't trust, exit".
  awaitingInput: {
    pattern: /(?:(?:❯ Allow (?:Always allow )?|Allow ❯ (?:Always allow )?|Allow Always allow ❯ )Deny(?: Always deny)?|Allow Always allow Deny ❯ Always deny)(?: (?:[↑↓←→↵⏎]|[Ee]sc\b|[Ee]nter\b)[^❯]{0,600})? ?$|Trust this workspace\?.{0,600}?(?:[❯›>] )?Trust, continue (?:[❯›>] )?Don['’]t trust, exit\b/,
  },
  hint: 'generalist',
} as const satisfies AgentSpec
