/** Devin CLI (Cognition) — per-vendor agent spec (see types.ts; assembled by
 *  index.ts). */

import { declared } from './_declared'
import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'devin',
  ...declared('devin'),
  // bracketedPaste / fullScreenTui not measured.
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
