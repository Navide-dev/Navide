/** Hermes Agent (Nous Research) — per-vendor agent spec (see types.ts;
 *  assembled by index.ts). Measured against Hermes Agent v0.23.0 on
 *  2026-11-10 (plan openclaw-hermes-0-2-40_a50148; backend
 *  cli_vendors/hermes.py has the details). */

import type { AgentSpec } from './types'

/** Every session name Navide hands Hermes starts with this. */
const SESSION_PREFIX = 'navide-'

export const SPEC = {
  agentKey: 'hermes',
  label: 'Hermes Agent',
  // `hermes chat` is the same interactive chat a bare `hermes` opens (it
  // honours display.interface too), on Windows as well. The subcommand,
  // because `--create-if-missing` — what lets Navide name the session — only
  // exists there (`hermes chat --help`).
  defaultCommand: 'hermes chat',
  // `chat --yolo` skips the dangerous-command approval prompt.
  skipPermissionFlag: '--yolo',
  // No modelArgs / effortArgs: every pane launches through `--continue`, and
  // Hermes v0.23.1 refuses `-m` / `--reasoning` on any `--continue` launch,
  // creation included (exit 2, "creation overrides are unsupported on
  // resume"). Its `/model` and `/reasoning` slash commands work only when
  // typed raw into the PTY, which no launch path does yet.
  // `--continue <name>` resumes the latest session in that name's lineage
  // (Hermes titles a continuation `<name> #2`).
  resumeArgs: (id) => `--continue ${id}`,
  resumeCommandPattern: /^hermes\s+chat\b.*\s(?:--continue|-c)\s+\S+/,
  supportsRebuild: true,
  // A fresh pane names its own session: `--create-if-missing` makes the named
  // session when none matches, so the pane owns it from the first byte and
  // the reader reports it under the same name.
  pinsSessionIdAtLaunch: {
    flag: '--create-if-missing --continue',
    handwritten: /(?:^|\s)(?:--continue|-c)[=\s]+(navide-[0-9A-Za-z-]+)(?=\s|$)/,
    generateId: () => `${SESSION_PREFIX}${crypto.randomUUID()}`,
  },
  // No turnEndInferredFromSilence: the reader closes a turn on an assistant
  // row's finish_reason in state.db, a record rather than a timer.
  // bracketedPaste / fullScreenTui not measured.
  // The dangerous-command approval, read from the source (hermes-agent
  // 8dda6c9f, 2026-12-13), not from a signed-in pane: the classic panel
  // (cli_tui_mixin.py) numbers its rows "❯ 1. Allow once" … "4. Deny", the
  // TUI box (ui-tui prompts.tsx) "▸ 1. Allow once" … "4. Deny"; a smart-deny
  // override offers "1. Allow once" and "2. Deny" only. Both close when
  // answered, leaving "→ allowed once" or nothing. A row under the cursor
  // counts only with the panel's hint line after it ("↑/↓ to select, Enter to
  // confirm", seen on a real v1.0.3 pane; the TUI's "↑/↓ select · Enter
  // confirm") or its "Dangerous Command" title before it, so a reply quoting
  // the rows is not a wait. English strings only: hermes localises them.
  awaitingInput: {
    pattern: /[❯▸] \d\. (?:Allow|Add to|Always|Deny|No, and)\b.{0,800}?↑\/↓ (?:to select, Enter to confirm|select · Enter confirm)|Dangerous Command.{0,800}?[❯▸] \d\. (?:Allow|Add to|Always|Deny|No, and)\b/,
  },
  hint: 'generalist',
  kind: 'agent',
} as const satisfies AgentSpec
