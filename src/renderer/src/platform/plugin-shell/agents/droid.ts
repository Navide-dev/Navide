/** Droid (Factory) — per-vendor agent spec (see types.ts; assembled by index.ts). */

import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'droid',
  label: 'Droid CLI (Factory)',
  defaultCommand: 'droid',
  // No model or effort flag: `droid --help` (the interactive command Navide
  // spawns) declares neither, and its `-r` means --resume there while
  // meaning --reasoning-effort under `droid exec`. Passing effort through
  // would resume a session named after the level, so both are refused.
  // Droid has no boolean "skip every prompt" flag on its INTERACTIVE command:
  // `droid --help` (0.204.0) lists only `--auto <level>` with low|medium|high.
  // `--skip-permissions-unsafe` exists, but `droid exec --help` is the only
  // place that documents it, and the interactive binary silently ignores
  // unknown flags (verified: a deliberately bogus flag still starts the TUI),
  // so "it did not error" proves nothing here. `--auto high` is the documented
  // unattended level and is what YOLO mode appends.
  skipPermissionFlag: '--auto high',
  // `-r, --resume [sessionId]` — the id is the session file's stem.
  resumeArgs: (id) => `--resume ${id}`,
  supportsRebuild: true,
  // Measured on a real PTY (0.204.0): droid emits `ESC[?2004h` during startup,
  // before it even finishes authenticating, and keeps it on.
  bracketedPaste: true,
  // Deliberately NOT fullScreenTui: the same PTY capture shows droid never
  // sends `ESC[?1049h`. It repaints the normal buffer (`ESC[2J ESC[3J ESC[H`)
  // instead of switching to the alternate screen, so the default
  // excludeAltBuffer snapshot already captures its conversation.
  //
  // Verbatim from the CLI on an expired/absent login:
  //   "Error during droid execution: Authentication failed. Please log in
  //    using /login or set a valid FACTORY_API_KEY environment variable."
  // Anchored on both halves so ordinary text mentioning /login can't match,
  // and tolerant of whitespace runs because a narrow pane hard-wraps it.
  loginExpired: {
    pattern: /authentication\s+failed.{0,60}?please\s+log\s+in\s+using\s+\/login(?:\s|$)/i,
    loginCommand: '/login',
  },
  // Droid names its session directory after the encoded cwd
  // (~/.factory/sessions/<encoded-cwd>/<uuid>.jsonl), so a session is scoped to
  // a workspace — but it cannot pin a session id at launch (`--session-id`
  // exists only on `droid exec`, not on the interactive command), so two panes
  // in one workspace would be indistinguishable. The kickoff marker is what
  // separates them, exactly as it does for the other markered vendors.
  needsSessionMarker: true,
  // The approval box Droid draws before a command or edit runs (droid
  // 0.204.0, read from the binary's strings — not yet seen on a signed-in
  // screen):
  //   Command to approve · low risk          (or "Edit <file>" / "Create <file>")
  //   ↳ echo navide-probe > navide-probe.txt
  //   ╭──────────────────────────────────────────╮
  //   │  Yes, allow                              │
  //   │  Yes, and always allow <autonomy level>  │   (only when it can raise it)
  //   │  No, cancel                              │
  //   ╰──────────────────────────────────────────╯
  //   ↑↓ navigate · Enter select · Esc cancel · Alt/Option+E to inspect …
  // No numbers and no cursor glyph (the selected row is only bold), and the
  // menu takes no character keys. Anchored on the options inside the box's
  // "│" sides, its "╰─╯" bottom and the help line right under it: prose
  // quoting the options, or what is left once the box closed, has neither.
  awaitingInput: {
    pattern: /│ Yes, allow(?: all)?\b.{0,600}?│ No, cancel(?: all)?\b.{0,200}?╰─+╯ ↑↓ navigate · Enter select · Esc cancel/,
  },
  // "Yes, and always allow …" raises the session's autonomy level and "Always
  // allow <tool>" / "Always allow all … tools" keep an MCP tool allowed; "Yes,
  // allow" lets this one through and "No, cancel" refuses.
  optionScopes: (options) =>
    options.map((o) =>
      /^(?:Yes, and always allow|Always allow)\b/.test(o)
        ? 'permanent'
        : /^(?:Yes, allow(?: all)?|No, cancel(?: all)?)$/.test(o)
          ? 'once'
          : null,
    ),
  //
  // verifiedTurnText stays unset: the reader carries turn text, but it has not
  // been validated against a real authenticated session yet — the same bar the
  // other eleven unflagged vendors are held to.
  hint: 'generalist',
  // Quota failover, from droid 0.206.0's bundle (vendor-owner source read,
  // not reproduced on a live account): the session JSONL records
  // agent_turn_outcome.reason, and the reader hands it over as the
  // turn_complete `detail`. "model_usage_exhausted" is exhaustion; its
  // neighbours (model_authentication_failed, model_request_rejected,
  // model_provider_unreachable, prompt_rejected) and the retry classes
  // (overloaded, rate_limited, timeout, network) are not and are left out.
  // The TUI strings are the same event as text.
  quotaExhausted: {
    pattern: /(Standard Usage limit reached|standard credit limits are exhausted|usage quota is exhausted\. Limits reset at)/i,
    turnDetail: 'model_usage_exhausted',
  },
} as const satisfies AgentSpec
