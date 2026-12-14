/** MiniMax Code (mcode) — per-vendor agent spec (see types.ts; assembled by index.ts). */

import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'mcode',
  label: 'MiniMax Code',
  defaultCommand: 'mcode',
  // Every optional capability below is deliberately absent, verified against
  // mcode 0.4.12 rather than inferred from the docs — the published reference
  // lists `--model`, `--effort`, `--permission` and `--resume` together with
  // the interactive flags, but each of those belongs to `mcode exec`, which
  // Navide never spawns.
  //
  // `mcode --help` gives the interactive command exactly five options:
  //   --lane <lane>, --session [id], -c/--continue, --tui-mode <mode>, -V
  //
  // No modelArgs / effortArgs: unlike the CLIs that quietly ignore an unknown
  // flag, mcode is strict — `mcode --bogus-flag-xyz` answers
  // `error: unknown option '--bogus-flag-xyz'` and exits. Declaring either one
  // would not degrade the pane, it would stop the pane from ever opening.
  //
  // No skipPermissionFlag: the interactive command has no unattended switch at
  // all. mcode's equivalent is a setting — `permissionMode` in
  // <data-dir>/config.yaml, or Alt+M in the TUI — so YOLO mode has no argv to
  // append for this vendor.
  //
  // No resumeArgs even though `--session <id>` exists: resuming requires being
  // able to name the id of a session Navide started, which requires a log
  // reader, and mcode keeps its history in SQLite
  // (<data-dir>/v2/sqlite/runtime-state.sqlite) rather than per-session JSONL.
  // The backend spec records that schema; both sides stay unset until a reader
  // can be written against a real authenticated session.
  //
  // bracketedPaste is likewise unset: it is a property of the live PTY stream
  // and has not been measured for mcode, and the other vendors' flags were all
  // set from a real capture.
  // The two waits MiniMax Code draws (mcode 0.4.12, read from its
  // launcher chunk — not yet seen on a signed-in screen). Tool approval, shown
  // in the default Auto mode only when it rates the action high-risk, and on
  // every sensitive action in Ask mode:
  //   ╭─ ◆ Approval required ──────────── Bash ─╮
  //   │ Run this command?                        │
  //   │   $ echo navide-probe > navide-probe.txt  │
  //   │ › 1 Allow for this conversation           │
  //   │     MCode asks again in a new conversation│
  //   │   2 Always allow matching actions         │   (absent when it cannot be saved)
  //   │   3 Deny and guide MCode                  │
  //   ├──────────────────────────────────────────┤
  //   │ ↑/↓ choose · Enter confirm · Esc deny · … │
  // and the agent's own question, "› 1  label" rows over
  //   ↑↓ move · 1-N select · Enter send
  // A multi-select question draws "→ ● 1  label" rows ("○" unticked) and an
  // "o  Other…" row over "↑↓ move · Space toggle · Enter send". "Other…"
  // opens a typing screen, "Type your answer · Enter send · Esc back" under
  // the box's rule.
  // "3 Deny and guide MCode" opens "× Deny action", a guidance line over
  // "Enter deny · Esc go back": still a wait, answered by Enter.
  // Anchored on the approval box's "╭─ ◆" title and its "│" option rows, or
  // on the question's "› n" cursor row and help line: prose quoting either
  // has no box and no cursor row.
  awaitingInput: {
    pattern: /× Deny action\b.{0,1200}?Enter deny · Esc go back|╭─ ◆ Approval required\b.{0,2000}?│ (?:› )?\d (?:Allow for this conversation|Deny and guide MCode)\b|› \d \S.{0,1500}?↑↓ move · 1-\d+ select · Enter (?:send|next)\b|→ (?:[●○] \d \S|o Other…).{0,1500}?↑↓ move · Space toggle · Enter (?:send|next)\b|├─+┤ │ Type your answer · Enter (?:send|next) · Esc (?:back|cancel)\b/,
  },
  // There is no allow-once: "Allow for this conversation" holds until the
  // conversation ends and "Always allow matching actions" saves a rule.
  optionScopes: (options) =>
    options.map((o) =>
      /^(?:Allow for this conversation|Always allow matching actions)$/.test(o)
        ? 'permanent'
        : /^Deny and guide MCode$/.test(o)
          ? 'once'
          : null,
    ),
  hint: 'generalist',
  // Quota failover, from mcode 0.4.12's chunks (vendor-owner source read, not
  // reproduced live): error kinds usage_limit ("LLM usage limit reached") and
  // credits_exhausted ("LLM credits exhausted") are quota; rate_limited ("LLM
  // provider rate limited the request") is not and is left out. The Codex-
  // OAuth route prints "You have hit your ChatGPT usage limit". Conversations
  // live in SQLite with no Navide reader yet, so PTY text is the only source.
  quotaExhausted: {
    pattern: /(LLM usage limit reached|LLM credits exhausted|hit your ChatGPT usage limit|usage_limited\(provider_quota\))/i,
  },
} as const satisfies AgentSpec
