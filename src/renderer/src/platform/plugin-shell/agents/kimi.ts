/** Kimi Code — per-vendor agent spec (see types.ts; assembled by index.ts). */

import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'kimi',
  label: 'Kimi Code CLI (Moonshot AI)',
  defaultCommand: 'kimi',
  // Effort lives in ~/.kimi-code/config.toml ([thinking] effort) and an
  // invalid value is silently clamped there, so it is not exposed here.
  modelArgs: (m) => `--model ${m}`,
  skipPermissionFlag: '--yolo',
  // id is the `session_<uuid>` dir name.
  resumeArgs: (id) => `--session ${id}`,
  // Short flag is uppercase `-S` (verified with `kimi --help`); kimi does not
  // accept a lowercase `-s`, so it is not matched here.
  resumeCommandPattern: /^kimi\s+(?:--session|-S)\s+\S+/,
  // wire.jsonl carries no turn-end record: a turn is closed by the NEXT
  // turn.prompt, and the latest one only after an 8s quiet window
  // (_TURN_IDLE_MS in cli_vendors/kimi.py). The newest turn — the one the
  // messaging gate asks about — is therefore always silence-inferred.
  turnEndInferredFromSilence: true,
  needsSessionMarker: true,
  bracketedPaste: true,
  // The two waits Kimi Code draws (kimi 0.39.0, read from the binary's
  // approval-panel.ts and question-dialog.ts — not yet seen on a signed-in
  // screen). Tool approval:
  //   ▶ Run this command?        (Write this file? / Apply these edits? / Approve <tool>?)
  //     $ echo navide-probe > navide-probe.txt
  //     ▶ 1. Approve once
  //       2. Approve for this session
  //       3. Reject
  //       4. Reject with feedback
  //     ↑/↓ select · 1/2/3/4 choose · ↵ confirm
  // and the agent's own question (AskUserQuestion), framed by a rule and
  // " question", one tab per question and a Submit tab:
  //   ──────────
  //    question
  //     Target   (○) Scope   Submit
  //    ? Which file should I write the probe to?
  //     → [1] navide-probe.txt
  //       [2] Other
  //     ↑↓ select  1-2 / ↵ choose  ←/→/tab switch  esc cancel
  // A multi-select page draws "[✓] label" / "[ ] label" over "↵ toggle", typing
  // into "Other" puts "type answer  ↵ save" under it, and the Submit tab's
  // "→ [1] Submit" / "[2] Cancel" sit over "1/2 choose  ↵ confirm".
  // "4. Reject with feedback" opens a feedback line on its row, the help line
  // then "Type feedback · ↵ submit.": still a wait, answered by Enter.
  // The approval panel is anchored on its "▶" cursor row and its help line,
  // the question on its frame, a row of the page and the page's help line:
  // prose quoting the options draws neither cursor nor frame.
  awaitingInput: {
    pattern:
      /▶ \d\. Reject with feedback\b.{0,400}?Type feedback · ↵ submit|(?:▶ 1\. Approve once\b|\b1\. Approve once\b.{0,300}?▶ \d\. ).{0,600}?↑\/↓ select · [\d/]+ choose · ↵ confirm|─ question .{0,3000}?(?:→ \[\d\] .{0,1500}?↑↓ select 1(?:-\d+)? \/ ↵ choose|\[[✓ ]\] .{0,1500}?↑↓ select 1(?:-\d+)? \/ ↵ toggle|\[(?:\d|[✓ ])\] Other: .{0,1500}?type answer ↵ save|→ \[\d\] (?:Submit|Cancel)\b.{0,200}?↑↓ select 1\/2 choose ↵ confirm)/,
  },
  // "Approve for this session" keeps approving for the rest of the session;
  // the others allow this one or refuse.
  optionScopes: (options) =>
    options.map((o) =>
      /^Approve for this session\b/.test(o)
        ? 'permanent'
        : /^(?:Approve once|Reject(?: with feedback)?)$/.test(o)
          ? 'once'
          : null,
    ),
  supportsRebuild: true,
  hint: 'generalist',
  // Quota failover: kimi.py reports weekly always and a "Rate limit (5h)"
  // session window only when the plan has one — enforced when present.
  quotaSemantics: { hard: ['weekly', 'session'], required: ['weekly'] },
} as const satisfies AgentSpec
