/** OpenClaw — per-vendor agent spec (see types.ts; assembled by index.ts).
 *  Measured against OpenClaw 2026.11.2 on 2026-11-10 (plan
 *  openclaw-hermes-0-2-40_a50148; backend cli_vendors/openclaw.py has the
 *  details). */

import { declared } from './_declared'
import type { AgentSpec } from './types'

/** Every session key Navide hands OpenClaw starts with this. */
const KEY_PREFIX = 'agent:main:navide-'

export const SPEC = {
  agentKey: 'openclaw',
  ...declared('openclaw'),
  // Wider than the pattern derived from the declaration: other arguments may
  // sit between `tui` and the flag, in the `=` or the spaced form.
  resumeCommandPattern: /^openclaw\s+tui\b.*\s--session(?:=|\s+)\S+/,
  supportsRebuild: true,
  // A fresh pane names its own session key, so the pane owns it from the
  // first byte and the reader reports it under that key.
  pinsSessionIdAtLaunch: {
    flag: '--session',
    handwritten: /--session[=\s]+(agent:[^\s'"]+)/,
    generateId: () => `${KEY_PREFIX}${crypto.randomUUID()}`,
  },
  // No turnEndInferredFromSilence: the reader closes a turn on an assistant
  // message's stopReason in openclaw-agent.sqlite, a record rather than a
  // timer. bracketedPaste / fullScreenTui not measured.
  // The TUI's plugin approval, read from the npm build (2026.12.10,
  // dist/tui-*.mjs), not from a signed-in pane: a pi-tui select under a
  // "plugin approval: <title>" header, rows "Allow once  Approve this change",
  // "Always allow …", "Deny …", the cursor row led by "→ ". Answered, the
  // overlay closes and the log keeps "plugin approval: allowed once". Only a
  // row under the cursor counts, so neither that log line nor a reply naming
  // the choices is a wait, and only with the "plugin approval:" header before
  // it or its description beside it, so an arrow in prose is not the cursor.
  // Either one alone will do: a narrow pane may cut the description, and a
  // missed approval would let a message's Enter answer it.
  // A header followed by "allowed" or "denied" is an answered one's log line
  // and vouches for nothing after it.
  awaitingInput: {
    pattern: /plugin approval: (?!(?:allowed|denied)\b).{0,600}?→ (?:Allow once|Always allow|Deny)\b|→ (?:Allow once Approve this change|Always allow Approve matching future changes|Deny Do not apply this change)\b/,
  },
  hint: 'generalist',
} as const satisfies AgentSpec
