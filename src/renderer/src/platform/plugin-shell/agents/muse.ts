/**
 * Meta Muse Code — identity, spawn, permission bypass and resume.
 *
 * Meta's public documentation (https://dev.meta.ai/docs/muse-code/, checked
 * 2026-08-11) now covers permissions, interactive use and headless runs, so
 * the parts it pins down exactly are wired here: `muse resume <id>` is a
 * SUBCOMMAND (like codex's), and the approval layer has documented opt-out
 * flags.
 *
 * A log reader now exists (cli_vendors/muse.py, written against real session
 * files), so the two capabilities that depend on it are wired: the reader
 * binds a session to its pane through the `at-pane:` marker, which lands
 * verbatim in muse's command-intake record, and it discovers the session id
 * (the session DIRECTORY's name) that Rebuild needs.
 *
 * `turnEndInferredFromSilence` stays unset because it would be wrong: muse
 * writes an explicit `terminal` record and the reader emits turn_complete
 * only from it. `verifiedTurnText` also stays unset — the reader carries turn
 * text, which is enough for inter-CLI messaging, but per the types.ts note it
 * is deliberately withheld until the text has been validated against real
 * multi-turn sessions with a real provider (the samples this was built from
 * ran the `echo` provider). Paste protocol and login recovery stay unset:
 * neither is a reader question and neither has been observed.
 */

import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'muse',
  label: 'Muse Code (Meta)',
  defaultCommand: 'muse',
  // Values from the binary's --help, which lists one more (`max`) than the
  // published configuration docs. Meta-hosted models reject `none`.
  modelArgs: (m) => `--model ${m}`,
  effortArgs: (e) => `--reasoning-effort ${e}`,
  knownEfforts: ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'],
  // Two documented ways to stop the prompting: `--yolo` drops BOTH the
  // approval layer and the OS sandbox (Meta scopes it to "CI containers
  // only"), while `--disable-approval` drops only the approval prompts and
  // keeps the sandbox confining writes to the workspace. YOLO mode here means
  // "don't stop to ask", not "remove OS containment", so the narrower flag is
  // the match; `--yolo` remains available to type as a custom command.
  skipPermissionFlag: '--disable-approval',
  // Subcommand, NOT a --flag. `muse resume --help` (0.1.0) states
  // `muse resume <session-uuid>`, and the reader verified that uuid against
  // real session files: it is the session DIRECTORY's name, which equals the
  // `stream.id` every record carries — NOT the internal command id that also
  // appears in the log under `owner.session_id` / `command_id`.
  resumeArgs: (id) => `resume ${id}`,
  resumeCommandPattern: /^muse\s+resume\s+\S+/,
  // Muse can't be told a session id at launch, and its session directory is
  // named by a uuid it coins itself — so a fresh pane embeds the `at-pane:`
  // marker in its kickoff and the reader matches the resulting session file
  // back by finding it in the recorded prompt.
  needsSessionMarker: true,
  supportsRebuild: true,
  // Muse's approval box, captured from a real pane (muse 1.4.28 started with
  // `--approval-judge off`; with the judge on, Muse's own model answers most
  // prompts before one is drawn):
  //   Would you like to run the following command?
  //     $ echo navide-probe > /tmp/muse-probe.txt
  //     Stage 1/1
  //   ⟩ 1. Allow this stage once (y)
  //     2. Abort the entire command (esc)
  //   Change approval defaults in /permissions
  // Anchored on the option rows, each naming its key, and the "⟩" cursor on
  // one of them: prose quoting the options draws no cursor.
  awaitingInput: {
    pattern: /(?:⟩ 1\. Allow [^()]{1,160}\(y\)|\b1\. Allow [^()]{1,160}\(y\).{0,400}?⟩ \d\. ).{0,800}?\((?:esc|n)\)/,
  },
  // "Allow this stage once" and every refusal last for this prompt only; an
  // allow that names a session, project or always is remembered. The hint in
  // brackets is dropped first, so "(y)" never reads as part of the wording.
  optionScopes: (options) =>
    options.map((o) => {
      const row = o.replace(/\s*\([^()]*\)$/, '')
      if (/^(?:Abort|Deny|Reject|Skip)\b/.test(row) || /^Allow\b.*\bonce$/.test(row)) return 'once'
      return /^Allow\b.*\b(?:session|project|always)\b/i.test(row) ? 'permanent' : null
    }),
  hint: 'generalist',
  // Quota failover, from muse 1.3.0's binary strings (vendor-owner source
  // read, not reproduced live): "usage limit reached" is its own error class,
  // separate from "rate limited"; the goal state prints "usage limited" /
  // "limited by budget" and the provider class is provider_tier_limit. The
  // session-JSONL quota_hit record has no captured sample yet, so only the
  // printed forms are declared.
  quotaExhausted: {
    pattern: /(usage limit reached|limited by budget|provider_tier_limit|quota_hit)/i,
  },
} as const satisfies AgentSpec
