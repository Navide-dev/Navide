/** Claude Code — per-vendor agent spec (see types.ts; assembled by index.ts). */

import type { AgentSpec } from './types'

export const SPEC = {
  agentKey: 'claude',
  label: 'Claude Code (Anthropic)',
  defaultCommand: 'claude',
  // `--effort` warns and falls back to the default on an unknown value
  // (exit 0), so an unchecked typo would run at the wrong effort and look
  // like it worked — hence knownEfforts. `ultracode` is deliberately absent:
  // it is a Claude Code orchestration mode, not a model effort level.
  modelArgs: (m) => `--model ${m}`,
  effortArgs: (e) => `--effort ${e}`,
  knownEfforts: ['low', 'medium', 'high', 'xhigh', 'max'],
  skipPermissionFlag: '--dangerously-skip-permissions',
  resumeArgs: (id) => `--resume ${id}`,
  supportsRebuild: true,
  verifiedTurnText: true,
  bracketedPaste: true,
  // Measured on a real PTY: Claude Code emits `ESC[?1049h` within the first
  // dozen bytes of startup and keeps the conversation there.
  fullScreenTui: true,
  // Claude Code prints "Login expired · Please run /login" (also seen as
  // "Error during compaction: Login expired · Please run /login"). Require
  // BOTH "Login expired" and the nearby "Please run /login" instruction so
  // ordinary output that merely mentions the phrase (e.g. this very CLI's
  // assistant text discussing /login) can't spuriously match — the real error
  // always carries both, separated only by " · ". Tolerant of any whitespace
  // run between words (a narrow pane hard-wraps mid-phrase); a trailing
  // boundary after /login keeps "/login-helper" / "/login2" below the
  // threshold. The same instruction follows the two other dead-login errors:
  // "Login reached its time limit" (the login's absolute refresh limit passed,
  // so it cannot be renewed) and "OAuth token revoked".
  loginExpired: {
    pattern:
      /(?:login\s+expired|login\s+reached\s+its\s+time\s+limit|oauth\s+token\s+(?:has\s+been\s+)?revoked).{0,40}?please run\s+\/login(?:\s|$)/i,
    loginCommand: '/login',
  },
  // Restore-pin self-heals: the turn event's attributed id is adopted directly.
  supportsRestorePin: true,
  // A fresh pane can name its own session instead of waiting for the log
  // reader to attribute one. `handwritten` recognizes an id the USER typed
  // into a custom command — Claude only accepts a UUID here, so a strict match
  // is the deterministic parse and anything else yields no pin.
  pinsSessionIdAtLaunch: {
    flag: '--session-id',
    handwritten:
      /--session-id[=\s]+([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?![0-9a-fA-F-])/,
  },
  // Sessions are attributed by encoded cwd, so a pane whose saved id left no
  // transcript can be repointed at a real session from the same workspace.
  supportsGhostReconnect: true,
  // A background hook parked on the backend, woken with the envelope on its
  // stderr. It reaches the agent as a system reminder, never the input box, so
  // a pane someone is typing in can still take a message.
  //
  // This is the idle half of Stop-hook delivery, not a replacement for it: the
  // Stop hook covers a message that arrives while the agent is working, and the
  // push gate keeps this channel out of mid-turn even though acceptsMidTurnInput
  // lifts that hold for the typed path (see pushTargetForMessaging).
  pushChannel: { kind: 'rewake', holdsInputBox: false },
  // Measured against the running CLI: text written to its PTY during a turn is
  // queued by Claude itself and picked up at the next boundary — the same path
  // a person typing mid-turn uses, and it lands the same way. Holding messages
  // back until the pane fell idle was what made a reply from a busy pane take
  // 78s where the other direction took 2s; the queue this lifts into is the
  // CLI's own, so nothing is racing the turn in flight.
  acceptsMidTurnInput: true,
  // Claude has a Notification hook, and it stays the authoritative signal —
  // but it cannot cover every box that parks the pane on the user, so the
  // screen is read as well and whichever fires first wins:
  //
  //  • A permission prompt does fire the hook, yet the hook is a single event
  //    that can be lost outright (a settings.json rewritten by something else,
  //    an unreachable backend); the screen keeps asserting for as long as the
  //    box is painted.
  //  • AskUserQuestion has no notification type of its own, and its record
  //    only reaches the conversation log once the ANSWER is written — measured
  //    at 5m16s after the box appeared, in the same batch as the event that
  //    clears it. The log route is structurally too late; only the screen is
  //    on time.
  //
  // Several anchors, any one of which is enough. The first is the permission box's
  // last option, identical across its edit / command / MCP variants. The
  // second is the option-picker footer, which AskUserQuestion and the
  // permission box both draw and neither leaves behind: answering repaints it
  // away, and the watcher re-checks every poll, so a stale match cannot hold.
  // The gap is bounded because `matchAwaitingInput` collapses whitespace to
  // single spaces before testing, and the footer's own separators vary.
  // The two-option box (`Do you want to proceed?` / `1. Yes` / `2. No`) has
  // neither, so a third anchor is its `Esc to cancel · Tab to amend` footer.
  // While background agents run (a subagent's box, 2.1.339) that footer is
  // reordered to `Tab to amend · ctrl+x ctrl+k twice to stop background agents
  // · Esc to cancel`, so the reversed order is an anchor too.
  // A live box REPLACES Claude's input box, so after an anchor only a bounded
  // tail may follow, and it must not draw the idle input prompt: a `❯` or `>`
  // right after a frame character (`────` then `❯`, or the framed `│ >` older
  // builds draw). A statusLine, a hint row and blank rows fit the tail, and so
  // do border rows, which the 300-character bound does not count because one
  // spans the pane width and the #416 guard reads the screen with them kept.
  // The same words quoted in conversation sit above the idle input box, so the
  // prompt row after them rules the match out — matching those parked an idle
  // pane on AWAITING. The mirror case is a draft typed into the idle box that
  // ends on an anchor phrase: the prompt row sits BEFORE the anchor, with no
  // frame run between them, so the lookbehind rules it out. Only a run of 16 or
  // more frame characters (a rule or border row, which spans the pane) ends the
  // input box; a lone `│` side border or the corners of a pasted table do not.
  // A numbered cursor row (`❯ 1. Yes`)
  // is a live dialog's own option, not a prompt. Bash mode draws `!` for the
  // prompt, so it counts as one in both directions.
  //
  // Two more anchors are the dialogs Claude Code 2.1.304 can raise when a
  // pane is resumed (`--resume <id>` with no prompt, which is how boot restore
  // starts it): "Resume this conversation?" (cold cache, "Resuming it will use
  // about N% of your 5-hour usage limit", options Resume / Start a new
  // conversation) and the stale-session one (Resume from summary / Resume full
  // session as-is / Don't ask me again). Neither fires the Notification hook
  // and neither uses the footers above, so without these a resumed pane parked
  // on one read as idle and a delivered message's Enter picked an option
  // (/compact or /clear) for the user. Anchored on the option rows, taken from
  // the strings in the 2.1.304 binary; not yet seen on a live pane.
  // 2.1.339 draws the stale-session one with two options only ("Resume from
  // summary (instant, recommended)" / "Resume full session as-is", no "Don't
  // ask me again"), so it has an anchor of its own on the two numbered rows.
  // Seen live on Windows (qa-bloomtap, 12-12): the pane read idle and busy.
  //
  // The last anchor is AskUserQuestion's review step: a box of several
  // questions ends on "Review your answers … Ready to submit your answers?"
  // with a Submit answers / Cancel menu and none of the footers, so without it
  // a pane answered from the chat question by question would read as idle on
  // the last step. From the 2.1.304 binary as well; not yet seen on a live pane.
  //
  // And the "Adding a new directory" dialog 2.1.32x raises at launch for an
  // --add-dir folder with no trust record (No, exit / Yes, add it, unnumbered,
  // "Enter to confirm · Esc to cancel"; seen live on 2.1.329). Without it a
  // pane stopped there did not read as awaiting, so a kickoff or a message
  // could be typed into it (lib/startupPrompts.ts).
  //
  // And "This session belongs to another account" with its "Copy this
  // session to …?" confirmation (2.1.339, seen live after an account switch):
  // their footers end in "Esc to exit" and a Go Back row, so none of the
  // anchors above holds them, and Enter there picks Exit Claude Code
  // (lib/accountMismatch.ts). Windows draws those two footers lower-case
  // ("enter to confirm · esc to exit", Twin Spark Lab 12-10).
  awaitingInput: {
    pattern:
      /(?:No, and tell Claude what to do differently(?: \(esc\))?|Enter to select ·.{0,80}?Esc to cancel|Esc to cancel ·.{0,20}?Tab to amend|Tab to amend ·.{0,120}?Esc to cancel|Resume this conversation\?.{0,600}?Start a new conversation|Resume full session as-is.{0,40}?Don't ask me again|\d\. Resume from summary(?: \([^)]{0,40}\))?.{0,300}?\d\. Resume full session as-is|Ready to submit your answers\?.{0,80}?Submit answers.{0,40}?Cancel|Yes, add it Enter to confirm · Esc to cancel|and continue [Ee]nter to confirm · [Ee]sc to exit|Go Back [Ee]nter to confirm · [Ee]sc to cancel)(?<![─-╿] ?(?:[❯>](?! ?\d+[.)])|!(?= ))(?:[^─-╿]|[─-╿](?![─-╿]{15}))*)(?!.*[─-╿] ?(?:[❯>]|!(?= )))(?:[─-╿]*[^─-╿]){0,300}[─-╿]*$/,
    // Additive to the hook, never authoritative over it: an MCP elicitation
    // draws no option box, so a non-match here says nothing about a wait the
    // hook raised. See the field's own doc comment.
    clearsOnMiss: false,
  },
  hint: 'planner + reviewer',
  // Quota failover (lib/quotaFailover.ts). Windows from the backend's
  // normalize_claude: five_hour → session, seven_day → weekly; per-model
  // seven_day_* / weekly_scoped → weekly-model, which is never a veto (a spent
  // promotional bucket does not block the account). A verified Ultra account
  // has no session window; the reader then says so in `absentWindows`.
  quotaSemantics: { hard: ['session', 'weekly'], required: ['session', 'weekly'], scoped: ['weekly-model'] },
  // Claude Code's own limit banner, with the reset clock that names WHICH
  // window ran out (loopPrompt.SESSION_LIMIT_RE parses it; the weekly banner
  // prefixes a date: "resets Nov 28 at 9pm (TZ)"). The clockless
  // "hit your limit" alone is prose until the account's reading agrees.
  // An API key account that reached its monthly spend cap gets a 429 whose
  // body names the code `enforced_spend_limit_reached` (message "You have
  // reached your specified API usage limits"); it keeps failing until the cap
  // lifts, so it is the key's quota running out, not a short rate limit. Only
  // the CLI's own error line counts: "API Error: 429 {" (the CLI's own matcher
  // for this line, `^API Error: (?:\d{3} )?\{"type":"error"…`, allows the
  // status to be left out) and, within that body, the code or the message as
  // a quoted JSON value, so the words in prose or code an agent prints are not
  // a quota hit. Claude Code 2.1.339 itself prints the 429 as "API Error:
  // Request rejected (429) · <the API's message>" (in -p text and in the
  // json result alike), so that exact line is the last alternative. Both
  // spend-cap alternatives count only at the start of a line, bare or after
  // the TUI's own "⎿" marker: the same words quoted, listed, indented or
  // after other text are an agent talking about the error, not the CLI
  // reporting it. The body may wrap onto the next line (the TUI wraps a long
  // one), so it can cross a line break. The
  // CLI's friendly "You've hit your monthly spend limit …" lines belong to a
  // subscription's usage credits, not to an API key.
  quotaExhausted: {
    pattern: /hit your .{0,40}limit.{0,80}?resets\s+(?:[a-z]{3,9}\.?\s+\d{1,2}(?:,?\s+\d{4})?\s+(?:at\s+)?)?\d{1,2}(?::\d{2})?\s*(?:am|pm)\s*\([^)]+\)|(?:^|\n)(?:[ \t]*⎿[ \t]*)?API Error:\s*(?:429\s*)?\{[\s\S]{0,800}?(?:\\?"(?:type|error_code)\\?"\s*:\s*\\?"enforced_spend_limit_reached\\?"|\\?"message\\?"\s*:\s*\\?"You\s+have\s+reached\s+your\s+(?:specified\s+)?API\s+usage\s+limits)|(?:^|\n)(?:[ \t]*⎿[ \t]*)?API Error:\s*Request\s+rejected\s+\(429\)\s*·\s*You\s+have\s+reached\s+your\s+(?:specified\s+)?API\s+usage\s+limits/i,
  },
} as const satisfies AgentSpec
